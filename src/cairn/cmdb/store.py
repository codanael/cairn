"""SQL access of the CMDB module: one statement per operation, rows come back as JSON documents.

All logic lives in the database (`cmdb` schema, migrations 0002 and 0003). This file opens a connection,
runs one statement inside the change set of the request, and maps database errors to HTTP statuses.
"""

import logging
import time
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass

import psycopg
from fastapi import HTTPException, Request, status
from opentelemetry.trace import Status, StatusCode
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from cairn.telemetry import LOGGER_NAME, Telemetry

log = logging.getLogger(f"{LOGGER_NAME}.db")

_RULE_VIOLATION = "CMD01"  # raised by the cmdb triggers: attribute, class pair or lifecycle rule broken


def json_param(value: Mapping[str, object]) -> Jsonb:
    """A JSON object as a query parameter."""
    return Jsonb(value)


@dataclass(frozen=True)
class Change:
    """Who changes what and why: becomes the change set of every version written by the request."""

    actor: str
    reason: str | None = None
    ticket: str | None = None


class Session:
    """One transaction. `fetch` runs a statement and returns the first column of the first row, or None."""

    def __init__(self, conn: psycopg.AsyncConnection, request: Request) -> None:
        self._conn = conn
        telemetry: Telemetry = request.app.state.telemetry
        self._tracer = telemetry.tracer_provider.get_tracer("cairn.db")
        self._duration = telemetry.meter_provider.get_meter("cairn.db").create_histogram(
            "db.client.operation.duration", unit="s", description="Duration of PostgreSQL statements"
        )

    async def fetch(self, name: str, sql: str, params: Mapping[str, object] | None = None) -> object | None:
        """Run `sql` (named placeholders). `name` labels the span, metric and log: never SQL text or values."""
        start = time.perf_counter()
        with self._tracer.start_as_current_span(f"postgresql {name}") as span:
            span.set_attribute("db.system.name", "postgresql")
            span.set_attribute("db.operation.name", name)
            try:
                cur = await self._conn.execute(sql.encode(), params)
                row = await cur.fetchone()
            except psycopg.Error as exc:
                span.set_status(Status(StatusCode.ERROR))
                span.set_attribute("error.type", type(exc).__name__)
                raise
            finally:
                elapsed = time.perf_counter() - start
                self._duration.record(elapsed, {"db.system.name": "postgresql", "db.operation.name": name})
                log.info("sql executed", extra={"db_operation": name, "duration_s": elapsed})
        return None if row is None else row[0]


@asynccontextmanager
async def session(request: Request, change: Change | None = None) -> AsyncIterator[Session]:
    """A transaction on a pooled connection; with `change`, its change set is opened first.

    Database rule violations become 422, duplicates 409, an unreachable database 503.
    """
    pool: AsyncConnectionPool = request.app.state.pool
    try:
        async with pool.connection(timeout=5) as conn, conn.transaction():
            s = Session(conn, request)
            if change is not None:
                await s.fetch(
                    "begin_change",
                    "select cmdb.begin_change(%(actor)s, %(reason)s, %(request)s, %(ticket)s)",
                    {"actor": change.actor, "reason": change.reason, "request": uuid.uuid4(), "ticket": change.ticket},
                )
            yield s
    except PoolTimeout as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "already exists") from exc
    except psycopg.errors.ForeignKeyViolation as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown reference") from exc
    except psycopg.Error as exc:
        if exc.sqlstate == _RULE_VIOLATION:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, exc.diag.message_primary) from exc
        if isinstance(exc, psycopg.OperationalError):
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
        raise


CI_COLUMNS = """
    jsonb_build_object('id', c.id, 'class', k.code, 'name', c.name, 'lifecycle', c.lifecycle, 'attrs', c.attrs,
                       'row_version', c.row_version, 'created_at', c.created_at, 'updated_at', c.updated_at,
                       'deleted_at', c.deleted_at)
"""

CREATE_CI = f"""
with new as (
    insert into cmdb.ci (class_id, name, lifecycle, attrs)
    select k.id, %(name)s, coalesce(%(lifecycle)s, 'planned'), %(attrs)s
    from cmdb.ci_class k where k.code = %(class)s
    returning *)
select {CI_COLUMNS} from new c join cmdb.ci_class k on k.id = c.class_id
"""  # noqa: S608 (constant fragments only, no values)

GET_CI = f"""
select {CI_COLUMNS} from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id where c.id = %(id)s
"""  # noqa: S608

# `attrs` is a merge patch: a key set to null is removed.
UPDATE_CI = f"""
with upd as (
    update cmdb.ci set
        name = coalesce(%(name)s, name),
        lifecycle = coalesce(%(lifecycle)s, lifecycle),
        attrs = case when %(attrs)s::jsonb is null then attrs
                     else (attrs || %(attrs)s::jsonb)
                          - array(select e.key from jsonb_each(%(attrs)s::jsonb) e where e.value = 'null'::jsonb)
                end
    where id = %(id)s and deleted_at is null
    returning *)
select {CI_COLUMNS} from upd c join cmdb.ci_class k on k.id = c.class_id
"""  # noqa: S608

DELETE_CI = "update cmdb.ci set deleted_at = now() where id = %(id)s and deleted_at is null returning id"

REL_COLUMNS = """
    jsonb_build_object('id', r.id, 'rel_type', t.code, 'source_id', r.source_ci_id, 'target_id', r.target_ci_id,
                       'attrs', r.attrs, 'row_version', r.row_version, 'created_at', r.created_at,
                       'deleted_at', r.deleted_at)
"""

CREATE_REL = f"""
with new as (
    insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id, attrs)
    select t.id, %(source)s, %(target)s, %(attrs)s from cmdb.rel_type t where t.code = %(rel_type)s
    returning *)
select {REL_COLUMNS} from new r join cmdb.rel_type t on t.id = r.rel_type_id
"""  # noqa: S608

GET_REL = f"""
select {REL_COLUMNS} from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id where r.id = %(id)s
"""  # noqa: S608

DELETE_REL = "update cmdb.ci_rel set deleted_at = now() where id = %(id)s and deleted_at is null returning id"

# The whole impact computation is cmdb.impacted_by_set(): one recursive statement. Here it is only joined to names.
# `id` is the failing CI, or a list of CIs failing at the same time (the first one is reported as `ci_id`).
# `outcome` and `reason` come from cmdb.ha_eval() and only exist for applications, application and database
# instances and business services; one of those without a stored HA explanation is `unknown`, never safe.
IMPACT = """
with failing as (select array[]::uuid[] || %(id)s as ids),
ha as materialized (select h.ci_id, h.outcome, h.reason from cmdb.ha_eval((select ids from failing)) h)
select case when (select count(*) from cmdb.ci, failing where id = any(failing.ids) and deleted_at is null)
                 = (select cardinality(failing.ids) from failing) then
    (select jsonb_build_object(
        'ci_id', (select ids[1] from failing), 'max_depth', %(max_depth)s::int,
        'impacted', coalesce(jsonb_agg(jsonb_build_object(
            'id', i.ci_id, 'name', c.name, 'class', k.code, 'depth', i.depth, 'severity', i.severity,
            'path', i.path, 'via', i.via,
            'outcome', case when k.code in ('application', 'application_instance', 'database_instance',
                                            'business_service')
                            then coalesce(h.outcome, 'unknown') end,
            'reason', case when k.code in ('application', 'application_instance', 'database_instance',
                                           'business_service')
                           then coalesce(h.reason, 'no stored HA data explains this impact') end)
            order by i.depth, c.name, i.ci_id), '[]'::jsonb))
     from cmdb.impacted_by_set((select ids from failing), %(max_depth)s) i
     join cmdb.ci c on c.id = i.ci_id
     join cmdb.ci_class k on k.id = c.class_id
     left join ha h on h.ci_id = i.ci_id)
end
"""

# Applications and business services that stop, or may stop (unknown), when one host, node or datacenter fails.
SPOF = """
select coalesce(jsonb_agg(jsonb_build_object(
    'ci', jsonb_build_object('id', c.id, 'name', c.name, 'class', k.code),
    'single_point_of_failure', case when s.spof_id is not null then
        jsonb_build_object('id', s.spof_id, 'name', f.name, 'class', fk.code) end,
    'outcome', s.outcome, 'reason', s.reason,
    'path', (select jsonb_agg(jsonb_build_object('id', pc.id, 'name', pc.name, 'class', pk.code) order by u.n)
             from unnest(s.path) with ordinality as u(id, n)
             join cmdb.ci pc on pc.id = u.id join cmdb.ci_class pk on pk.id = pc.class_id))
    order by c.name, c.id, f.name, s.spof_id), '[]'::jsonb)
from cmdb.single_points_of_failure() s
join cmdb.ci c on c.id = s.ci_id join cmdb.ci_class k on k.id = c.class_id
left join cmdb.ci f on f.id = s.spof_id left join cmdb.ci_class fk on fk.id = f.class_id
"""

# Versions of the CI and of the relationships touching it, oldest first.
HISTORY = """
select case when exists (select 1 from cmdb.ci where id = %(id)s) then
    (select coalesce(jsonb_agg(v.item order by v.at, v.version), '[]'::jsonb) from (
        select h.valid_from as at, h.row_version as version, jsonb_build_object(
            'kind', 'ci', 'entity_id', h.ci_id, 'version', h.row_version, 'op', h.op, 'at', h.valid_from,
            'rel_type', null, 'diff', h.diff,
            'change_set', jsonb_build_object('id', cs.id, 'actor', cs.actor, 'reason', cs.reason,
                                             'ticket_ref', cs.ticket_ref, 'request_id', cs.request_id)) as item
        from cmdb.ci_history h join cmdb.change_set cs on cs.id = h.change_set_id
        where h.ci_id = %(id)s
        union all
        select h.valid_from, h.row_version, jsonb_build_object(
            'kind', 'relationship', 'entity_id', h.rel_id, 'version', h.row_version, 'op', h.op, 'at', h.valid_from,
            'rel_type', (select t.code from cmdb.rel_type t where t.id = (h.snapshot ->> 'rel_type_id')::smallint),
            'diff', h.diff,
            'change_set', jsonb_build_object('id', cs.id, 'actor', cs.actor, 'reason', cs.reason,
                                             'ticket_ref', cs.ticket_ref, 'request_id', cs.request_id))
        from cmdb.ci_rel_history h join cmdb.change_set cs on cs.id = h.change_set_id
        where h.snapshot ->> 'source_ci_id' = %(id)s::text or h.snapshot ->> 'target_ci_id' = %(id)s::text
    ) v)
end
"""

# --- Applications (migration 0006): every statement is one call to a SQL function -------------------------------

DECLARE_APPLICATION = "select cmdb.declare_application(%(name)s, %(owner)s, %(criticality)s, %(envs)s)"

APPLICATION_DETAIL = "select cmdb.application_detail(%(id)s)"

# The application of a live instance, or null.
INSTANCE_APPLICATION = "select cmdb.instance_application(%(id)s)"

ATTACH_SERVERS = "select cmdb.attach_servers(%(instance)s, %(servers)s)"

APPLY_SBOM = "select cmdb.apply_sbom(%(instance)s, %(bom)s)"
