"""SQL access of the jobs module (schema `jobs`, migration 0009): named statements and a small runner.

The runner works with a connection pool and a `Telemetry`, not with an HTTP request, because the worker uses it
too. Every statement gets a span, a duration metric and a log line labelled with its name (never SQL or values).
"""

import logging
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

import psycopg
from opentelemetry.trace import Status, StatusCode
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from cairn.telemetry import LOGGER_NAME, Telemetry

log = logging.getLogger(f"{LOGGER_NAME}.db")


def json_param(value: object) -> Jsonb:
    """A JSON value as a query parameter."""
    return Jsonb(value)


class Tx:
    """One open transaction. `fetch` runs a statement and returns the first column of the first row, or None."""

    def __init__(self, conn: psycopg.AsyncConnection, db: Db) -> None:
        self._conn = conn
        self._db = db

    async def fetch(
        self, name: str, sql: str, params: Mapping[str, object] | None = None, *, quiet: bool = False
    ) -> object | None:
        return await self._db.run(self._conn, name, sql, params, quiet=quiet)


class Db:
    """Runs named statements on a pool. `quiet` logs at debug level, for the statements a worker repeats while idle."""

    def __init__(self, pool: AsyncConnectionPool, telemetry: Telemetry) -> None:
        self.pool = pool
        self.telemetry = telemetry
        self._tracer = telemetry.tracer_provider.get_tracer("cairn.db")
        self._duration = telemetry.meter_provider.get_meter("cairn.db").create_histogram(
            "db.client.operation.duration", unit="s", description="Duration of PostgreSQL statements"
        )

    async def run(
        self,
        conn: psycopg.AsyncConnection,
        name: str,
        sql: str,
        params: Mapping[str, object] | None = None,
        *,
        quiet: bool = False,
    ) -> object | None:
        start = time.perf_counter()
        with self._tracer.start_as_current_span(f"postgresql {name}") as span:
            span.set_attribute("db.system.name", "postgresql")
            span.set_attribute("db.operation.name", name)
            try:
                cur = await conn.execute(sql.encode(), params)
                row = await cur.fetchone()
            except psycopg.Error as exc:
                span.set_status(Status(StatusCode.ERROR))
                span.set_attribute("error.type", type(exc).__name__)
                raise
            finally:
                elapsed = time.perf_counter() - start
                self._duration.record(elapsed, {"db.system.name": "postgresql", "db.operation.name": name})
                log.log(
                    logging.DEBUG if quiet else logging.INFO,
                    "sql executed",
                    extra={"db_operation": name, "duration_s": elapsed},
                )
        return None if row is None else row[0]

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[Tx]:
        """A transaction on a pooled connection: committed at the end of the block, rolled back on an error."""
        async with self.pool.connection(timeout=5) as conn, conn.transaction():
            yield Tx(conn, self)

    async def fetch(
        self, name: str, sql: str, params: Mapping[str, object] | None = None, *, quiet: bool = False
    ) -> object | None:
        """One statement in its own transaction."""
        async with self.transaction() as tx:
            return await tx.fetch(name, sql, params, quiet=quiet)


# Table statistics after a large change (migration 0089): nothing is done below 10,000 rows.
# True when a table was analyzed.
ANALYZE_AFTER = "select jobs.analyze_after(%(rows)s::bigint, %(tables)s::text[])"

# A late job: waiting 10 minutes past its start time (no worker takes it), or running with no heartbeat for 2 minutes
# (its worker may be gone; the worker takes such a job back after `stale_seconds`, 120 s by default).
LATE = """(
    (j.state = 'queued' and j.run_after < now() - interval '10 minutes')
    or (j.state = 'running' and coalesce(j.heartbeat_at, j.started_at) < now() - interval '2 minutes'))"""

JOB_COLUMNS = f"""
    jsonb_build_object('id', j.id, 'kind', j.kind, 'payload', j.payload, 'state', j.state, 'attempts', j.attempts,
                       'max_attempts', j.max_attempts, 'run_after', j.run_after, 'locked_by', j.locked_by,
                       'started_at', j.started_at, 'heartbeat_at', j.heartbeat_at, 'finished_at', j.finished_at,
                       'result', j.result, 'error', j.error, 'schedule', j.schedule_name, 'created_by', j.created_by,
                       'created_at', j.created_at, 'late', {LATE})
"""

SCHEDULE_COLUMNS = """
    jsonb_build_object('name', s.name, 'kind', s.kind, 'description', s.description, 'payload', s.payload,
                       'cron', s.cron, 'interval_seconds', s.interval_s, 'enabled', s.enabled,
                       'next_run_at', s.next_run_at, 'last_run_at', s.last_run_at, 'updated_by', s.updated_by,
                       'updated_at', s.updated_at,
                       'last_job', (select jsonb_build_object('id', j.id, 'state', j.state, 'created_at', j.created_at,
                                                              'finished_at', j.finished_at, 'error', j.error)
                                    from jobs.job j where j.schedule_name = s.name
                                    order by j.created_at desc, j.id desc limit 1))
"""

# --- API ------------------------------------------------------------------------------------------------------------

# The most recent jobs, newest first, optionally of one state and one kind.
LIST_JOBS = f"""
select coalesce(jsonb_agg(x.doc order by x.created_at desc, x.id desc), '[]'::jsonb) from (
    select j.id, j.created_at, {JOB_COLUMNS} as doc
    from jobs.job j
    where (%(state)s::text is null or j.state = %(state)s::text)
      and (%(kind)s::text is null or j.kind = %(kind)s::text)
    order by j.created_at desc, j.id desc
    limit %(limit)s) x
"""  # noqa: S608 (constant fragments only, no values)

# The jobs that failed or are late, newest first, optionally of one kind (the default of the Jobs page for an
# administrator). A failed job is shown only while it still needs a look: it ended in the last 7 days
# (ATTENTION_FAILED_DAYS; `cleanup_old_jobs` deletes only done jobs, so old failures stay in the table), and no later
# job of the same schedule ended done (that run fixed it). The done jobs, nearly all of them, are not scanned: the
# index job_attention_idx of migration 0076 has the same condition on the state; for a failed job of a schedule, only
# the newer jobs of that schedule are looked at (index job_schedule_created_idx of migration 0009).
ATTENTION_FAILED_DAYS = 7
LIST_ATTENTION_JOBS = f"""
select coalesce(jsonb_agg(x.doc order by x.created_at desc, x.id desc), '[]'::jsonb) from (
    select j.id, j.created_at, {JOB_COLUMNS} as doc
    from jobs.job j
    where j.state in ('queued', 'running', 'failed')
      and ({LATE}
           or (j.state = 'failed'
               and coalesce(j.finished_at, j.created_at) >= now() - interval '{ATTENTION_FAILED_DAYS} days'
               and not exists (
                   select 1 from jobs.job d
                   where d.schedule_name = j.schedule_name and d.created_at > j.created_at and d.state = 'done')))
      and (%(kind)s::text is null or j.kind = %(kind)s::text)
    order by j.created_at desc, j.id desc
    limit %(limit)s) x
"""  # noqa: S608 (constant fragments only, no values)

# Every schedule, by name, each with its last job.
LIST_SCHEDULES = f"""
select coalesce(jsonb_agg({SCHEDULE_COLUMNS} order by s.name), '[]'::jsonb) from jobs.job_schedule s
"""  # noqa: S608

# A job of the schedule, to run now (also when the schedule is off), and its `run_now` event. Null when the schedule
# does not exist.
RUN_SCHEDULE = f"""
with new as (
    insert into jobs.job (kind, payload, schedule_name, created_by)
    select s.kind, s.payload, s.name, %(actor)s from jobs.job_schedule s where s.name = %(name)s
    returning *),
event as (
    insert into jobs.schedule_event (schedule_name, action, actor, job_id)
    select j.schedule_name, 'run_now', %(actor)s, j.id from new j)
select {JOB_COLUMNS} from new j
"""  # noqa: S608

# Turn a schedule on or off, and add its `enabled` or `disabled` event. Its next slot is kept only while it stays on:
# turned on again, it starts from now and never fires a slot it missed while off. Null when the schedule does not
# exist.
SET_SCHEDULE_ENABLED = f"""
with s as (
    update jobs.job_schedule set
        enabled = %(enabled)s,
        next_run_at = case when %(enabled)s and enabled then next_run_at end,
        updated_by = %(actor)s,
        updated_at = now()
    where name = %(name)s
    returning *),
event as (
    insert into jobs.schedule_event (schedule_name, action, actor)
    select s.name, case when s.enabled then 'enabled' else 'disabled' end, %(actor)s from s)
select {SCHEDULE_COLUMNS} from s
"""  # noqa: S608

# The history of one schedule, newest first. Null when the schedule does not exist and has no history.
LIST_SCHEDULE_EVENTS = """
select case when exists (select 1 from jobs.job_schedule where name = %(name)s)
                 or exists (select 1 from jobs.schedule_event where schedule_name = %(name)s) then
    coalesce((select jsonb_agg(x.doc order by x.at desc, x.id desc) from (
        select e.id, e.at, jsonb_build_object('id', e.id, 'schedule', e.schedule_name, 'action', e.action,
                                              'actor', e.actor, 'at', e.at, 'job_id', e.job_id) as doc
        from jobs.schedule_event e
        where e.schedule_name = %(name)s
        order by e.at desc, e.id desc
        limit %(limit)s) x), '[]'::jsonb)
end
"""

# --- Worker ---------------------------------------------------------------------------------------------------------

# Take the next due job of a kind this worker knows. `skip locked`: a job another worker is taking is skipped, never
# waited for, so two workers never get the same job. Null when nothing is due.
CLAIM_JOB = """
with due_job as (
    select id from jobs.job
    where state = 'queued' and run_after <= now() and kind = any(%(kinds)s::text[])
    order by run_after, id
    limit 1
    for update skip locked)
update jobs.job j set state = 'running', attempts = j.attempts + 1, locked_by = %(worker)s, started_at = now(),
                      heartbeat_at = now(), finished_at = null
from due_job where j.id = due_job.id
returning jsonb_build_object('id', j.id, 'kind', j.kind, 'payload', j.payload, 'attempts', j.attempts,
                             'max_attempts', j.max_attempts)
"""

# The worker still runs this job. Null when the job is no longer its own (it was taken back as stale).
HEARTBEAT = """
update jobs.job set heartbeat_at = now()
where id = %(id)s and state = 'running' and locked_by = %(worker)s
returning id
"""

# The job ended well. Null when the job is no longer this worker's: its result is then dropped.
FINISH_JOB = """
update jobs.job set state = 'done', result = %(result)s, error = null, finished_at = now(), locked_by = null,
                    heartbeat_at = null
where id = %(id)s and state = 'running' and locked_by = %(worker)s
returning state
"""

# The job raised an error: queue it again after a delay that doubles at each attempt (at most one hour), or mark it
# failed after its last attempt. Returns the new state; null when the job is no longer this worker's.
FAIL_JOB = """
update jobs.job set
    state = case when attempts >= max_attempts then 'failed' else 'queued' end,
    run_after = case when attempts >= max_attempts then run_after
                     else now() + make_interval(secs => least(%(backoff_s)s::float8 * 2 ^ (attempts - 1), 3600)) end,
    finished_at = case when attempts >= max_attempts then now() end,
    error = %(error)s,
    locked_by = null,
    heartbeat_at = null
where id = %(id)s and state = 'running' and locked_by = %(worker)s
returning state
"""

# Running jobs whose heartbeat stopped (their worker died or lost the database): queue them again at once, or mark
# them failed after their last attempt. Returns how many were taken back.
RECLAIM_STALE = """
with stale as (
    select id from jobs.job
    where state = 'running' and coalesce(heartbeat_at, started_at) < now() - make_interval(secs => %(stale_s)s::float8)
    for update skip locked),
moved as (
    update jobs.job j set
        state = case when j.attempts >= j.max_attempts then 'failed' else 'queued' end,
        run_after = now(),
        finished_at = case when j.attempts >= j.max_attempts then now() end,
        error = 'The job stopped without an answer: its worker ended or lost the database.',
        locked_by = null,
        heartbeat_at = null
    from stale where j.id = stale.id
    returning j.id)
select count(*)::int from moved
"""

# The scheduler lock and the schedules that are due (or have no next slot yet). Null when another worker holds the
# lock: it is ticking right now. The lock is held until the end of the transaction.
DUE_SCHEDULES = """
select case when pg_try_advisory_xact_lock(%(key)s::bigint) then
    jsonb_build_object('now', now(), 'due', (
        select coalesce(jsonb_agg(jsonb_build_object(
            'name', s.name, 'cron', s.cron, 'interval_seconds', s.interval_s, 'slot', s.next_run_at)
            order by s.name), '[]'::jsonb)
        from jobs.job_schedule s
        where s.enabled and (s.next_run_at is null or s.next_run_at <= now())))
end
"""

# Fire the planned slots: move each schedule to its next slot and add one job per fired slot. A schedule moves only
# if its slot is still the one planned, and the unique key (schedule_name, slot) refuses a second job for one slot,
# so a slot never runs twice. A plan entry without a slot only sets the first next slot. Returns the jobs added.
FIRE_SCHEDULES = """
with plan as (
    select p.name, p.slot, p.next_run_at
    from jsonb_to_recordset(%(plan)s::jsonb) as p(name text, slot timestamptz, next_run_at timestamptz)),
moved as (
    update jobs.job_schedule s set next_run_at = p.next_run_at, last_run_at = coalesce(p.slot, s.last_run_at)
    from plan p
    where s.name = p.name and s.enabled and s.next_run_at is not distinct from p.slot
    returning s.name, s.kind, s.payload, p.slot),
fired as (
    insert into jobs.job (kind, payload, schedule_name, slot, created_by)
    select m.kind, m.payload, m.name, m.slot, 'scheduler' from moved m where m.slot is not null
    on conflict (schedule_name, slot) do nothing
    returning id)
select count(*)::int from fired
"""

# --- Built-in job kinds ---------------------------------------------------------------------------------------------

# Delete finished (done) jobs older than the given number of days. Failed jobs stay, to be looked at.
CLEANUP_OLD_JOBS = """
with gone as (
    delete from jobs.job where state = 'done' and finished_at < now() - make_interval(days => %(days)s::int)
    returning 1)
select jsonb_build_object('deleted', count(*)) from gone
"""
