"""Roadmap 0.2: background jobs. A queue and schedules in PostgreSQL, a worker, the API, the cron parser."""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import psycopg
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from psycopg import sql
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

import test_cmdb
from cairn.config import Settings
from cairn.db import http_error
from cairn.jobs import builtin, store, worker
from cairn.jobs.api import REGISTRY
from cairn.jobs.cron import Cron, CronError, next_run
from cairn.jobs.registry import JobContext, Payload, Registry, Result
from cairn.telemetry import Telemetry
from http_client import Reply
from test_cmdb import as_dict, scalar, with_app

database = test_cmdb.database  # the fixture: a fresh database with every migration

ROOT = Path(__file__).resolve().parent.parent
Api = Callable[..., Awaitable[Reply]]
UTC_NOW = datetime(2026, 12, 8, 10, 17, 30, tzinfo=UTC)  # a Tuesday


# --- Cron parser (no database) --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("* * * * *", datetime(2026, 12, 8, 10, 18, tzinfo=UTC)),
        ("0 3 * * *", datetime(2026, 12, 9, 3, 0, tzinfo=UTC)),
        ("*/15 * * * *", datetime(2026, 12, 8, 10, 30, tzinfo=UTC)),
        ("5/20 * * * *", datetime(2026, 12, 8, 10, 25, tzinfo=UTC)),
        ("0 9 * * mon-fri", datetime(2026, 12, 9, 9, 0, tzinfo=UTC)),
        ("0 12 * * 7", datetime(2026, 12, 13, 12, 0, tzinfo=UTC)),  # 7 is Sunday, as 0
        ("0 0 1 jan *", datetime(2027, 1, 1, 0, 0, tzinfo=UTC)),
        ("0 0 13 * 5", datetime(2026, 12, 11, 0, 0, tzinfo=UTC)),  # both day fields set: either one matches
        ("0 0 * * 5", datetime(2026, 12, 11, 0, 0, tzinfo=UTC)),
        ("30 2 29 2 *", datetime(2028, 2, 29, 2, 30, tzinfo=UTC)),
        ("0,30 8-10/2 * * *", datetime(2026, 12, 8, 10, 30, tzinfo=UTC)),
    ],
)
def test_cron_next_after(expression: str, expected: datetime) -> None:
    assert Cron.parse(expression).next_after(UTC_NOW) == expected


def test_cron_next_after_is_strictly_later_and_matches() -> None:
    at = datetime(2026, 12, 8, 3, 0, tzinfo=UTC)
    cron = Cron.parse("0 3 * * *")
    assert cron.matches(at)
    assert cron.next_after(at) == at + timedelta(days=1)
    assert not cron.matches(at + timedelta(minutes=1))


@pytest.mark.parametrize(
    "expression",
    ["", "* * * *", "* * * * * *", "60 * * * *", "* 24 * * *", "* * 0 * *", "* * * 13 *", "* * * * 8",
     "*/0 * * * *", "5-1 * * * *", "a * * * *", "1,,2 * * * *", "* * * foo *"],
)  # fmt: skip
def test_cron_refuses_bad_expressions(expression: str) -> None:
    with pytest.raises(CronError):
        Cron.parse(expression)


def test_cron_refuses_an_expression_that_never_matches() -> None:
    with pytest.raises(CronError, match="no time"):
        Cron.parse("0 0 30 2 *").next_after(UTC_NOW)


def test_interval_schedules_keep_their_rhythm_and_skip_missed_slots() -> None:
    slot = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
    assert next_run(None, 600, UTC_NOW, slot) == datetime(2026, 12, 8, 10, 20, tzinfo=UTC)
    assert next_run(None, 600, UTC_NOW, None) == UTC_NOW + timedelta(minutes=10)
    assert next_run("0 3 * * *", None, UTC_NOW, slot) == datetime(2026, 12, 9, 3, 0, tzinfo=UTC)
    with pytest.raises(CronError):
        next_run(None, None, UTC_NOW, None)


# --- Helpers --------------------------------------------------------------------------------------------------------


def execute(url: str, statement: str, *params: object) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(statement.encode(), params)


def value(url: str, statement: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(statement.encode(), params).fetchone()
        assert row is not None
        return row[0]


def enqueue(url: str, kind: str, **columns: object) -> int:
    names = ["kind", "created_by", *columns]
    values = [kind, "test", *columns.values()]
    query = sql.SQL("insert into jobs.job ({}) values ({}) returning id").format(
        sql.SQL(", ").join(map(sql.Identifier, names)), sql.SQL(", ").join(sql.Placeholder() * len(names))
    )
    with psycopg.connect(url) as conn:
        row = conn.execute(query, values).fetchone()
        assert row is not None
        return int(row[0])


def job_row(url: str, job_id: int) -> dict[str, object]:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select to_jsonb(j) from jobs.job j where id = %s", (job_id,)).fetchone()
        assert row is not None
        return as_dict(row[0])


def make_registry() -> Registry:
    registry = Registry()

    @registry.register("test.ok")
    async def ok(ctx: JobContext, payload: Payload) -> Result:
        return {"echo": payload}

    @registry.register("test.boom")
    async def boom(ctx: JobContext, payload: Payload) -> Result:
        raise ValueError("boom: the source did not answer")

    return registry


FAST = worker.WorkerSettings(
    poll_seconds=0.05, tick_seconds=0.05, heartbeat_seconds=0.05, backoff_seconds=30, error_seconds=0.05
)


def with_worker[T](
    url: str,
    scenario: Callable[[worker.Worker], Awaitable[T]],
    registry: Registry | None = None,
    telemetry: Telemetry | None = None,
    name: str = "test-worker",
    settings: worker.WorkerSettings = FAST,
) -> T:
    """Run `scenario(worker)` with a worker on its own pool."""
    owned = telemetry is None
    tel = telemetry or Telemetry.create(Settings(database_url=url))

    async def go() -> T:
        async with AsyncConnectionPool(url, min_size=1, max_size=4, open=False) as pool:
            return await scenario(worker.Worker(pool, tel, registry or make_registry(), name, settings))

    try:
        return asyncio.run(go())
    finally:
        if owned:
            tel.shutdown()


def claim(conn: psycopg.Connection, worker_name: str, kinds: list[str]) -> dict[str, object] | None:
    row = conn.execute(store.CLAIM_JOB.encode(), {"kinds": kinds, "worker": worker_name}).fetchone()
    return None if row is None else as_dict(row[0])


# --- Schema ---------------------------------------------------------------------------------------------------------


def test_migration_creates_the_jobs_schema_and_the_cleanup_schedule(database: str) -> None:
    tables = str(
        scalar(
            database,
            "select string_agg(table_name, ',' order by table_name) from information_schema.tables"
            " where table_schema = 'jobs'",
        )
    )
    assert {"job", "job_schedule", "schedule_event"} <= set(tables.split(","))
    assert scalar(database, "select cron from jobs.job_schedule where name = 'cleanup_old_jobs'") == "0 3 * * *"
    assert scalar(database, "select payload from jobs.job_schedule where name = 'cleanup_old_jobs'") == {"days": 30}


def test_the_database_refuses_bad_schedules_and_bad_jobs(database: str) -> None:
    for statement in (
        "insert into jobs.job_schedule (name, kind, cron) values ('four_fields', 'noop', '* * * *')",
        "insert into jobs.job_schedule (name, kind, cron, interval_s) values ('both', 'noop', '* * * * *', 60)",
        "insert into jobs.job_schedule (name, kind) values ('neither', 'noop')",
        "insert into jobs.job_schedule (name, kind, interval_s) values ('Bad Name', 'noop', 60)",
        "insert into jobs.job (kind, created_by, state) values ('noop', 't', 'lost')",
        "insert into jobs.job (kind, created_by, state) values ('noop', 't', 'running')",  # running needs a worker
        "insert into jobs.job (kind, created_by, payload) values ('noop', 't', '[]')",
    ):
        with pytest.raises(psycopg.errors.CheckViolation):
            execute(database, statement)


# --- Claim: two workers never get the same job ----------------------------------------------------------------------


def test_two_connections_claim_different_jobs_and_skip_locked_ones(database: str) -> None:
    first, second = enqueue(database, "noop"), enqueue(database, "noop")
    with psycopg.connect(database) as a, psycopg.connect(database) as b, psycopg.connect(database) as c:
        got_a = claim(a, "worker-a", ["noop"])  # a's transaction stays open: the row stays locked
        got_b = claim(b, "worker-b", ["noop"])
        assert got_a is not None and got_b is not None
        assert {got_a["id"], got_b["id"]} == {first, second}
        assert claim(c, "worker-c", ["noop"]) is None  # both are taken: c does not wait, it gets nothing
        a.rollback()  # worker a died before its claim was committed: the job is free again
        again = claim(c, "worker-c", ["noop"])
        assert again is not None and again["id"] == got_a["id"]
        assert again["attempts"] == 1
        b.commit()
        c.commit()
    row = job_row(database, int(str(got_b["id"])))
    assert row["state"] == "running" and row["locked_by"] == "worker-b" and row["heartbeat_at"] is not None


def test_a_worker_claims_only_due_jobs_of_kinds_it_knows(database: str) -> None:
    enqueue(database, "other.kind")
    later = enqueue(database, "noop", run_after=datetime.now(UTC) + timedelta(hours=1))
    with psycopg.connect(database) as conn:
        assert claim(conn, "w", ["noop"]) is None
    assert job_row(database, later)["state"] == "queued"


# --- Running, retries and reclaim -----------------------------------------------------------------------------------


def test_a_worker_runs_a_job_and_stores_its_result(database: str) -> None:
    job_id = enqueue(database, "test.ok", payload=Jsonb({"x": 1}))

    async def scenario(w: worker.Worker) -> list[bool]:
        return [await w.run_once(), await w.run_once()]

    assert with_worker(database, scenario) == [True, False]
    row = job_row(database, job_id)
    assert row["state"] == "done"
    assert row["result"] == {"echo": {"x": 1}}
    assert row["attempts"] == 1 and row["locked_by"] is None and row["finished_at"] is not None


def test_a_failing_job_is_retried_with_a_growing_delay_then_failed(database: str) -> None:
    job_id = enqueue(database, "test.boom")

    async def scenario(w: worker.Worker) -> None:
        assert await w.run_once()

    with_worker(database, scenario)
    row = job_row(database, job_id)
    assert row["state"] == "queued" and row["attempts"] == 1
    assert "ValueError: boom: the source did not answer" in str(row["error"])
    first_delay = value(database, "select extract(epoch from run_after - now()) from jobs.job where id = %s", job_id)
    assert 20 < float(str(first_delay)) <= 30

    execute(database, "update jobs.job set run_after = now() where id = %s", job_id)
    with_worker(database, scenario)
    second_delay = value(database, "select extract(epoch from run_after - now()) from jobs.job where id = %s", job_id)
    assert 50 < float(str(second_delay)) <= 60  # doubled

    execute(database, "update jobs.job set run_after = now() where id = %s", job_id)
    with_worker(database, scenario)
    row = job_row(database, job_id)
    assert row["state"] == "failed" and row["attempts"] == 3 and row["finished_at"] is not None
    assert "boom" in str(row["error"])

    async def nothing_left(w: worker.Worker) -> bool:
        return await w.run_once()

    assert with_worker(database, nothing_left) is False


def test_a_job_whose_heartbeat_stopped_is_taken_back_or_failed_after_its_last_attempt(database: str) -> None:
    old = datetime.now(UTC) - timedelta(minutes=10)
    stale = enqueue(database, "noop", state="running", attempts=1, locked_by="dead", started_at=old, heartbeat_at=old)
    last = enqueue(database, "noop", state="running", attempts=3, locked_by="dead", started_at=old, heartbeat_at=old)
    alive = enqueue(
        database, "noop", state="running", attempts=1, locked_by="alive", started_at=old, heartbeat_at=datetime.now(UTC)
    )

    async def scenario(w: worker.Worker) -> int:
        return await w.reclaim()

    assert with_worker(database, scenario) == 2
    row = job_row(database, stale)
    assert row["state"] == "queued" and row["locked_by"] is None
    assert "stopped without an answer" in str(row["error"])
    assert job_row(database, last)["state"] == "failed"
    assert job_row(database, alive)["state"] == "running"

    # The dead worker comes back and reports: its result is dropped, the job is no longer its own.
    with psycopg.connect(database) as conn:
        params = {"id": stale, "worker": "dead", "result": Jsonb({})}
        assert conn.execute(store.FINISH_JOB.encode(), params).fetchone() is None
    assert job_row(database, stale)["state"] == "queued"


def test_a_running_job_sends_heartbeats(database: str) -> None:
    registry = Registry()
    beat = "select to_jsonb(heartbeat_at) #>> '{}' from jobs.job where id = %(id)s"

    @registry.register("test.slow")
    async def slow(ctx: JobContext, payload: Payload) -> Result:
        first = await ctx.fetch("read heartbeat", beat, {"id": ctx.job_id})
        # Wait for the next heartbeat, not for a fixed time: on a loaded machine it can take longer than 0.5 s.
        later = first
        for _ in range(400):
            await asyncio.sleep(0.05)
            later = await ctx.fetch("read heartbeat", beat, {"id": ctx.job_id})
            if later != first:
                break
        return {"first": first, "later": later}

    job_id = enqueue(database, "test.slow")

    async def scenario(w: worker.Worker) -> None:
        assert await w.run_once()

    with_worker(database, scenario, registry=registry)
    row = job_row(database, job_id)
    assert row["state"] == "done"
    result = as_dict(row["result"])
    assert datetime.fromisoformat(str(result["later"])) > datetime.fromisoformat(str(result["first"]))


def test_the_worker_loop_runs_queued_jobs_and_stops_when_asked(database: str) -> None:
    ids = [enqueue(database, "test.ok") for _ in range(3)]

    async def scenario(w: worker.Worker) -> None:
        stop = asyncio.Event()
        task = asyncio.create_task(w.run(stop))
        for _ in range(100):
            await asyncio.sleep(0.05)
            if scalar(database, "select count(*) from jobs.job where state = 'done'") == 3:
                break
        stop.set()
        await asyncio.wait_for(task, 5)

    with_worker(database, scenario)
    assert {job_row(database, i)["state"] for i in ids} == {"done"}


def test_a_result_that_is_not_json_fails_the_job_and_the_worker_goes_on(database: str) -> None:
    registry = make_registry()

    @registry.register("test.datetime")
    async def returns_a_datetime(ctx: JobContext, payload: Payload) -> Result:
        return {"at": datetime.now(UTC)}

    @registry.register("test.list")
    async def returns_a_list(ctx: JobContext, payload: Payload) -> Result:
        return cast(Result, [1, 2])

    @registry.register("test.nan")
    async def returns_nan(ctx: JobContext, payload: Payload) -> Result:
        return {"ratio": float("nan")}

    bad_time = enqueue(database, "test.datetime", max_attempts=2)
    bad_list = enqueue(database, "test.list", max_attempts=1)
    bad_nan = enqueue(database, "test.nan", max_attempts=1)
    good = enqueue(database, "test.ok")

    async def scenario(w: worker.Worker) -> bool:
        stop = asyncio.Event()
        task = asyncio.create_task(w.run(stop))
        for _ in range(100):
            await asyncio.sleep(0.05)
            if job_row(database, good)["state"] == "done":
                break
        alive = not task.done()
        stop.set()
        await asyncio.wait_for(task, 5)
        return alive

    assert with_worker(database, scenario, registry=registry) is True
    row = job_row(database, bad_time)
    assert row["state"] == "queued" and row["attempts"] == 1 and row["locked_by"] is None  # retried later
    assert "TypeError: the job result is not a JSON object: bad value at `at`" in str(row["error"])
    row = job_row(database, bad_list)
    assert row["state"] == "failed" and "must return a mapping or None, not list" in str(row["error"])
    row = job_row(database, bad_nan)
    assert row["state"] == "failed" and "not a JSON object" in str(row["error"])
    assert job_row(database, good)["state"] == "done"


def test_the_worker_loop_goes_on_after_an_unexpected_error(database: str) -> None:
    job_id = enqueue(database, "test.ok")

    async def scenario(w: worker.Worker) -> int:
        calls = 0
        reclaim = w.reclaim

        async def broken_once() -> int:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("a bug, with data in its message")
            return await reclaim()

        w.reclaim = broken_once  # type: ignore[method-assign]
        stop = asyncio.Event()
        task = asyncio.create_task(w.run(stop))
        for _ in range(100):
            await asyncio.sleep(0.05)
            if job_row(database, job_id)["state"] == "done":
                break
        stop.set()
        await asyncio.wait_for(task, 5)
        return calls

    assert with_worker(database, scenario) >= 2
    assert job_row(database, job_id)["state"] == "done"


def test_cleanup_old_jobs_deletes_only_old_finished_jobs(database: str) -> None:
    old = datetime.now(UTC) - timedelta(days=40)
    old_done = enqueue(database, "noop", state="done", finished_at=old)
    old_failed = enqueue(database, "noop", state="failed", finished_at=old)
    new_done = enqueue(database, "noop", state="done", finished_at=datetime.now(UTC) - timedelta(days=2))
    cleanup = enqueue(database, "cleanup_old_jobs", payload=Jsonb({"days": 30}))
    assert builtin.cleanup_old_jobs is not None  # importing builtin registers the kind

    async def scenario(w: worker.Worker) -> None:
        assert await w.run_once()

    with_worker(database, scenario, registry=REGISTRY)
    count = value(database, "select count(*) from jobs.job where id = any(%s)", [old_done, old_failed, new_done])
    assert count == 2
    assert value(database, "select count(*) from jobs.job where id = %s", old_done) == 0
    assert job_row(database, cleanup)["result"] == {"deleted": 1}


def test_a_bad_payload_fails_the_job_with_a_clear_error(database: str) -> None:
    job_id = enqueue(database, "cleanup_old_jobs", payload=Jsonb({"days": "all"}), max_attempts=1)

    async def scenario(w: worker.Worker) -> None:
        assert await w.run_once()

    with_worker(database, scenario, registry=REGISTRY)
    row = job_row(database, job_id)
    assert row["state"] == "failed"
    assert "`days` must be a whole number" in str(row["error"])


# --- Schedules: a slot fires at most once ---------------------------------------------------------------------------


def add_schedule(
    url: str, name: str, *, cron: str | None = None, interval: int | None = None, due: bool = True
) -> None:
    execute(
        url,
        "insert into jobs.job_schedule (name, kind, cron, interval_s, next_run_at)"
        " values (%s, 'test.ok', %s, %s, case when %s then date_trunc('minute', now()) - interval '1 minute' end)",
        name,
        cron,
        interval,
        due,
    )


def test_two_workers_ticking_together_fire_a_slot_once(database: str) -> None:
    add_schedule(database, "every_minute", cron="* * * * *")
    slot = scalar(database, "select next_run_at from jobs.job_schedule where name = 'every_minute'")

    async def scenario(w: worker.Worker) -> list[int]:
        # Three ticks at once, each on its own pooled connection, as three workers would.
        return list(await asyncio.gather(w.tick(), w.tick(), w.tick()))

    fired = with_worker(database, scenario)
    assert sum(fired) == 1
    assert scalar(database, "select count(*) from jobs.job where schedule_name = 'every_minute'") == 1
    assert scalar(database, "select slot from jobs.job where schedule_name = 'every_minute'") == slot
    assert scalar(database, "select created_by from jobs.job where schedule_name = 'every_minute'") == "scheduler"
    assert scalar(database, "select next_run_at > now() from jobs.job_schedule where name = 'every_minute'") is True
    assert scalar(database, "select last_run_at from jobs.job_schedule where name = 'every_minute'") == slot


def test_the_database_refuses_a_second_job_for_the_same_slot(database: str) -> None:
    add_schedule(database, "every_minute", cron="* * * * *")
    insert = "insert into jobs.job (kind, created_by, schedule_name, slot) values ('noop', 't', 'every_minute', %s)"
    slot = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
    execute(database, insert, slot)
    with pytest.raises(psycopg.errors.UniqueViolation):
        execute(database, insert, slot)
    execute(database, "insert into jobs.job (kind, created_by, schedule_name) values ('noop', 't', 'every_minute')")
    execute(database, "insert into jobs.job (kind, created_by, schedule_name) values ('noop', 't', 'every_minute')")


def test_firing_the_same_plan_twice_adds_no_second_job(database: str) -> None:
    """A worker that read the schedules before another one fired them (an old snapshot) fires nothing."""
    add_schedule(database, "every_minute", cron="* * * * *")
    slot = scalar(database, "select to_jsonb(next_run_at) #>> '{}' from jobs.job_schedule where name = 'every_minute'")
    nxt = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
    plan = Jsonb([{"name": "every_minute", "slot": slot, "next_run_at": nxt}])
    with psycopg.connect(database) as conn:
        assert conn.execute(store.FIRE_SCHEDULES.encode(), {"plan": plan}).fetchone() == (1,)
    with psycopg.connect(database) as conn:
        assert conn.execute(store.FIRE_SCHEDULES.encode(), {"plan": plan}).fetchone() == (0,)
    execute(database, "update jobs.job_schedule set next_run_at = %s::timestamptz where name = 'every_minute'", slot)
    with psycopg.connect(database) as conn:  # even with the schedule moved back, the slot has its job already
        assert conn.execute(store.FIRE_SCHEDULES.encode(), {"plan": plan}).fetchone() == (0,)
    assert scalar(database, "select count(*) from jobs.job where schedule_name = 'every_minute'") == 1


def test_a_tick_does_nothing_while_another_worker_holds_the_scheduler_lock(database: str) -> None:
    add_schedule(database, "every_minute", cron="* * * * *")
    with psycopg.connect(database) as holder:
        holder.execute(b"select pg_advisory_xact_lock(%s)", (worker.SCHEDULER_LOCK,))

        async def scenario(w: worker.Worker) -> int:
            return await w.tick()

        assert with_worker(database, scenario) == 0
        assert scalar(database, "select count(*) from jobs.job") == 0
        holder.rollback()


def test_new_disabled_interval_and_broken_schedules(database: str) -> None:
    add_schedule(database, "brand_new", cron="0 3 * * *", due=False)
    add_schedule(database, "turned_off", cron="* * * * *")
    execute(database, "update jobs.job_schedule set enabled = false where name = 'turned_off'")
    add_schedule(database, "every_ten_minutes", interval=600)
    add_schedule(database, "never", cron="0 0 30 2 *")  # the right shape, but no such day

    async def scenario(w: worker.Worker) -> int:
        return await w.tick()

    assert with_worker(database, scenario) == 1  # only the interval schedule; the broken one does not block it
    fired = scalar(database, "select string_agg(schedule_name, ',') from jobs.job")
    assert fired == "every_ten_minutes"
    # A new schedule gets its next time from now, and does not run at once.
    assert scalar(database, "select next_run_at > now() from jobs.job_schedule where name = 'brand_new'") is True
    rhythm = scalar(
        database,
        "select extract(epoch from s.next_run_at - j.slot) from jobs.job_schedule s"
        " join jobs.job j on j.schedule_name = s.name where s.name = 'every_ten_minutes'",
    )
    assert float(str(rhythm)) == 600


def test_deleting_a_schedule_keeps_its_jobs_and_its_history(database: str) -> None:
    add_schedule(database, "every_minute", cron="* * * * *")

    async def fire(w: worker.Worker) -> int:
        return await w.tick()

    assert with_worker(database, fire) == 1
    slot = scalar(database, "select slot from jobs.job where schedule_name = 'every_minute'")
    assert slot is not None
    execute(database, "insert into jobs.job (kind, created_by, schedule_name) values ('noop', 't', 'every_minute')")
    execute(
        database,
        "insert into jobs.schedule_event (schedule_name, action, actor) values ('every_minute', 'disabled', 'ana')",
    )
    execute(database, "delete from jobs.job_schedule where name = 'every_minute'")
    assert scalar(database, "select count(*) from jobs.job where schedule_name is null") == 2
    assert scalar(database, "select slot from jobs.job where slot is not null") == slot  # kept as history
    assert scalar(database, "select count(*) from jobs.schedule_event where schedule_name = 'every_minute'") == 1


def test_the_worker_emits_a_span_metric_and_logs_per_job(database: str, capsys: pytest.CaptureFixture[str]) -> None:
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

    enqueue(database, "test.ok")
    spans, reader = InMemorySpanExporter(), InMemoryMetricReader()
    telemetry = Telemetry.create(Settings(database_url=database), metric_readers=[reader])
    telemetry.tracer_provider.add_span_processor(SimpleSpanProcessor(spans))

    async def scenario(w: worker.Worker) -> None:
        assert await w.run_once()

    try:
        with_worker(database, scenario, telemetry=telemetry)
        metrics = reader.get_metrics_data()
    finally:
        telemetry.shutdown()
    job_span = next(s for s in spans.get_finished_spans() if s.name == "job test.ok")
    assert job_span.attributes is not None
    assert job_span.attributes["cairn.job.kind"] == "test.ok"
    assert job_span.attributes["cairn.job.outcome"] == "done"
    assert any(s.name == "postgresql finish job" for s in spans.get_finished_spans())
    names = {
        m.name for r in (metrics.resource_metrics if metrics else []) for sm in r.scope_metrics for m in sm.metrics
    }
    assert "cairn.job.duration" in names
    lines = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.startswith("{")]
    done = [line for line in lines if line["message"] == "job done"]
    assert done and done[0]["job_kind"] == "test.ok"
    assert done[0]["trace_id"] == format(job_span.context.trace_id if job_span.context else 0, "032x")


def test_the_worker_command_needs_the_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CAIRN_DATABASE_URL", raising=False)
    assert worker.main() == 2
    assert "noop" in REGISTRY.kinds() and "cleanup_old_jobs" in REGISTRY.kinds()


# --- API ------------------------------------------------------------------------------------------------------------


def as_list(reply: Reply) -> list[dict[str, object]]:
    assert reply.status == 200, reply.body
    assert isinstance(reply.body, list)
    return [as_dict(x) for x in reply.body]


def test_api_lists_schedules_with_their_last_job(database: str) -> None:
    async def scenario(api: Api) -> None:
        schedules = {s["name"]: s for s in as_list(await api("GET", "/jobs/schedules"))}
        cleanup = schedules["cleanup_old_jobs"]
        assert cleanup["kind"] == "cleanup_old_jobs"
        assert cleanup["cron"] == "0 3 * * *" and cleanup["interval_seconds"] is None
        assert cleanup["enabled"] is True
        assert cleanup["description"] == "Delete finished jobs older than 30 days"
        assert {"next_run_at", "last_run_at", "updated_by", "updated_at", "payload"} <= cleanup.keys()
        assert cleanup["last_job"] is None
        ran = await api("POST", "/jobs/schedules/cleanup_old_jobs/run")
        assert ran.status == 201, ran.body
        schedules = {s["name"]: s for s in as_list(await api("GET", "/jobs/schedules"))}
        last = as_dict(schedules["cleanup_old_jobs"]["last_job"])
        assert last["id"] == as_dict(ran.body)["id"] and last["state"] == "queued"

    with_app(database, scenario)


def test_api_runs_a_schedule_now_as_the_declared_actor(database: str) -> None:
    async def scenario(api: Api) -> None:
        reply = await api("POST", "/jobs/schedules/cleanup_old_jobs/run", headers={"X-Actor": "%C5%81ukasz"})
        assert reply.status == 201, reply.body
        job = as_dict(reply.body)
        assert job["kind"] == "cleanup_old_jobs" and job["state"] == "queued"
        assert job["schedule"] == "cleanup_old_jobs" and job["created_by"] == "Łukasz"
        assert job["payload"] == {"days": 30} and job["attempts"] == 0
        anonymous = as_dict((await api("POST", "/jobs/schedules/cleanup_old_jobs/run")).body)
        assert anonymous["created_by"] == "anonymous"
        assert (await api("POST", "/jobs/schedules/no_such_schedule/run")).status == 404

    with_app(database, scenario)
    assert scalar(database, "select count(*) from jobs.job where slot is null") == 2


def test_api_turns_a_schedule_off_and_on(database: str) -> None:
    execute(
        database, "update jobs.job_schedule set next_run_at = now() - interval '1 day' where name = 'cleanup_old_jobs'"
    )

    async def scenario(api: Api) -> None:
        off = await api("PATCH", "/jobs/schedules/cleanup_old_jobs", {"enabled": False}, headers={"X-Actor": "ana"})
        assert off.status == 200, off.body
        body = as_dict(off.body)
        assert body["enabled"] is False and body["next_run_at"] is None and body["updated_by"] == "ana"
        on = as_dict((await api("PATCH", "/jobs/schedules/cleanup_old_jobs", {"enabled": True})).body)
        assert on["enabled"] is True and on["next_run_at"] is None  # the next tick computes it from now
        assert (await api("PATCH", "/jobs/schedules/no_such_schedule", {"enabled": True})).status == 404
        assert (await api("PATCH", "/jobs/schedules/cleanup_old_jobs", {"enabled": True, "cron": "x"})).status == 422
        assert (await api("PATCH", "/jobs/schedules/cleanup_old_jobs", {})).status == 422

    with_app(database, scenario)
    assert scalar(database, "select enabled from jobs.job_schedule where name = 'cleanup_old_jobs'") is True


def test_api_lists_recent_jobs_newest_first_with_filters(database: str) -> None:
    done = enqueue(database, "noop", state="done", finished_at=datetime.now(UTC), result=Jsonb({}))
    failed = enqueue(database, "test.boom", state="failed", attempts=3, error="ValueError: boom")
    queued = enqueue(database, "noop")

    async def scenario(api: Api) -> None:
        jobs = as_list(await api("GET", "/jobs"))
        assert [j["id"] for j in jobs][:3] == [queued, failed, done]
        keys = {"id", "kind", "state", "attempts", "max_attempts", "run_after", "created_at", "finished_at", "error"}
        assert keys <= jobs[0].keys()
        only_failed = as_list(await api("GET", "/jobs", query="state=failed"))
        assert [j["id"] for j in only_failed] == [failed]
        assert only_failed[0]["error"] == "ValueError: boom"
        assert [j["id"] for j in as_list(await api("GET", "/jobs", query="kind=noop"))] == [queued, done]
        assert [j["id"] for j in as_list(await api("GET", "/jobs", query="kind=noop&state=done"))] == [done]
        assert len(as_list(await api("GET", "/jobs", query="limit=1"))) == 1
        assert (await api("GET", "/jobs", query="state=lost")).status == 422
        assert (await api("GET", "/jobs", query="limit=0")).status == 422

    with_app(database, scenario)


def test_api_keeps_the_history_of_schedule_changes(database: str) -> None:
    async def scenario(api: Api) -> None:
        url = "/jobs/schedules/cleanup_old_jobs"
        assert as_list(await api("GET", f"{url}/events")) == []
        assert (await api("PATCH", url, {"enabled": False}, headers={"X-Actor": "ana"})).status == 200
        assert (await api("PATCH", url, {"enabled": True}, headers={"X-Actor": "%C5%81ukasz"})).status == 200
        ran = as_dict((await api("POST", f"{url}/run", headers={"X-Actor": "bo"})).body)
        events = as_list(await api("GET", f"{url}/events"))
        assert [(e["action"], e["actor"], e["job_id"]) for e in events] == [
            ("run_now", "bo", ran["id"]),
            ("enabled", "Łukasz", None),
            ("disabled", "ana", None),
        ]
        assert all(e["schedule"] == "cleanup_old_jobs" and e["at"] for e in events)
        assert len(as_list(await api("GET", f"{url}/events", query="limit=1"))) == 1
        assert (await api("GET", f"{url}/events", query="limit=0")).status == 422
        assert (await api("GET", "/jobs/schedules/no_such_schedule/events")).status == 404
        # A refused change leaves no event.
        assert (await api("PATCH", "/jobs/schedules/no_such_schedule", {"enabled": False})).status == 404
        assert (await api("POST", "/jobs/schedules/no_such_schedule/run")).status == 404

    with_app(database, scenario)
    assert scalar(database, "select count(*) from jobs.schedule_event") == 3
    # The history stays when the job is cleaned up, and when the schedule is deleted.
    execute(database, "delete from jobs.job")
    execute(database, "delete from jobs.job_schedule where name = 'cleanup_old_jobs'")
    assert scalar(database, "select count(*) from jobs.schedule_event where job_id is null") == 3

    async def after(api: Api) -> None:
        events = as_list(await api("GET", "/jobs/schedules/cleanup_old_jobs/events"))
        assert [e["action"] for e in events] == ["run_now", "enabled", "disabled"]

    with_app(database, after)


def test_database_errors_become_the_same_http_answers_as_in_the_cmdb_module() -> None:
    from psycopg_pool import PoolTimeout

    def answer(exc: BaseException, rules: tuple[str, ...] = ()) -> int | None:
        mapped = http_error(exc, rules)
        return None if mapped is None else mapped.status_code

    assert answer(psycopg.errors.UniqueViolation()) == 409
    assert answer(psycopg.errors.ForeignKeyViolation()) == 422
    assert answer(psycopg.OperationalError()) == 503
    assert answer(PoolTimeout()) == 503
    assert answer(psycopg.errors.CheckViolation()) is None  # a bug: 500
    assert answer(psycopg.errors.RaiseException()) is None
    assert answer(ValueError()) is None


@pytest.mark.parametrize(("errcode", "expected"), [("unique_violation", 409), ("foreign_key_violation", 422)])
def test_the_jobs_api_maps_database_errors_like_the_cmdb_module(database: str, errcode: str, expected: int) -> None:
    execute(
        database,
        "create function jobs.test_refuse() returns trigger language plpgsql as $$ begin"
        f" raise exception 'refused by the test' using errcode = '{errcode}'; end $$",
    )
    execute(
        database,
        "create trigger test_refuse before insert on jobs.schedule_event"
        " for each row execute function jobs.test_refuse()",
    )

    async def scenario(api: Api) -> None:
        reply = await api("POST", "/jobs/schedules/cleanup_old_jobs/run")
        assert reply.status == expected, reply.body

    with_app(database, scenario)
    assert scalar(database, "select count(*) from jobs.job") == 0  # the job and its event are one statement


def test_openapi_describes_the_jobs_endpoints() -> None:
    doc = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    paths = doc["paths"]
    assert "get" in paths["/jobs"] and "get" in paths["/jobs/schedules"]
    assert "post" in paths["/jobs/schedules/{name}/run"] and "patch" in paths["/jobs/schedules/{name}"]
    assert "get" in paths["/jobs/schedules/{name}/events"]


# --- Deployment -----------------------------------------------------------------------------------------------------


def test_helm_chart_runs_one_worker_with_the_worker_command_outside_the_api_service() -> None:
    chart = ROOT / "deploy" / "helm" / "cairn"
    values = (chart / "values.yaml").read_text(encoding="utf-8")
    assert "worker:" in values and "replicas: 1" in values.split("worker:")[1]
    template = (chart / "templates" / "worker-deployment.yaml").read_text(encoding="utf-8")
    assert "cairn.jobs.worker" in template
    assert "app.kubernetes.io/name: cairn-worker" in template
    assert 'include "cairn.selector"' not in template  # the API Service must not send requests to workers
    assert "OTEL_SERVICE_NAME" in template and "cairn-worker" in template
