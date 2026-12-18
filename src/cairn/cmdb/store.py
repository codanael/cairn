"""SQL access of the CMDB module: one statement per operation, rows come back as JSON documents.

All logic lives in the database (`cmdb` schema, migrations 0002 and 0003). This file opens a connection,
runs one statement inside the change set of the request, and maps database errors to HTTP statuses.
"""

import logging
import time
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import cache

import psycopg
from fastapi import HTTPException, Request, status
from opentelemetry.trace import Status, StatusCode
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from cairn.auth.api import identity
from cairn.db import http_error
from cairn.telemetry import LOGGER_NAME, Telemetry

log = logging.getLogger(f"{LOGGER_NAME}.db")

_RULE_VIOLATION = "CMD01"  # raised by the cmdb triggers: attribute, class pair or lifecycle rule broken
_RIGHT_REFUSED = "CMD03"  # raised by the rights checks (migration 0011): the caller's roles do not allow the write
_RIGHTS_STALE = "CMD04"  # raised by rights.set_rights (migration 0011): the rights changed since the caller read them
_DUPLICATE = "CMD05"  # raised by the uniqueness rules (migration 0022): a value another item holds already
_NO_PRIVILEGE = "42501"  # insufficient_privilege: also a row that row level security refuses (migration 0016)


def json_param(value: Mapping[str, object]) -> Jsonb:
    """A JSON object as a query parameter."""
    return Jsonb(value)


def json_array_param(value: Sequence[Mapping[str, object]]) -> Jsonb:
    """A JSON array of objects as a query parameter."""
    return Jsonb(list(value))


@dataclass(frozen=True)
class Change:
    """Who changes what and why: becomes the change set of every version written by the request."""

    actor: str
    reason: str | None = None
    ticket: str | None = None
    origin: str = "api"  # ui, api, csv, sync or job (checked by the database)
    actor_subject: str | None = None  # Keycloak subject of the actor; None when sign-in is off
    roles: tuple[str, ...] | None = None  # the caller's roles, checked by the database; None when sign-in is off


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

    async def fetch_row(
        self, name: str, sql: str, params: Mapping[str, object] | None = None
    ) -> tuple[object, ...] | None:
        """Run `sql` like `fetch`, and return its whole first row, read in the binary format: a `bytea` column comes
        back as its bytes, not as hex text twice their size (the content of a file, migration 0080)."""
        start = time.perf_counter()
        with self._tracer.start_as_current_span(f"postgresql {name}") as span:
            span.set_attribute("db.system.name", "postgresql")
            span.set_attribute("db.operation.name", name)
            try:
                cur = await self._conn.execute(sql.encode(), params, binary=True)
                row = await cur.fetchone()
            except psycopg.Error as exc:
                span.set_status(Status(StatusCode.ERROR))
                span.set_attribute("error.type", type(exc).__name__)
                raise
            finally:
                elapsed = time.perf_counter() - start
                self._duration.record(elapsed, {"db.system.name": "postgresql", "db.operation.name": name})
                log.info("sql executed", extra={"db_operation": name, "duration_s": elapsed})
        return None if row is None else tuple(row)

    async def stream(
        self, name: str, sql: str, params: Mapping[str, object] | None = None, *, size: int = 1_000
    ) -> AsyncGenerator[list[object]]:
        """Run `sql` through a server-side cursor and give the first column of its rows in blocks of `size` (an
        export, ADR 0054): the result is never held whole in the process. Same span, metric and log as `fetch`; the
        span ends when the last block is read or the reader stops. Close the iterator (`aclose`) when you stop early.
        """
        start = time.perf_counter()
        # Not the current span: the blocks are read while the response is written, possibly in another context.
        span = self._tracer.start_span(
            f"postgresql {name}", attributes={"db.system.name": "postgresql", "db.operation.name": name}
        )
        rows = 0
        try:
            async with self._conn.cursor(name="cairn_stream") as cur:
                await cur.execute(sql.encode(), params)
                while block := await cur.fetchmany(size):
                    rows += len(block)
                    yield [r[0] for r in block]
        except psycopg.Error as exc:
            span.set_status(Status(StatusCode.ERROR))
            span.set_attribute("error.type", type(exc).__name__)
            raise
        finally:
            elapsed = time.perf_counter() - start
            span.set_attribute("db.response.returned_rows", rows)
            span.end()
            self._duration.record(elapsed, {"db.system.name": "postgresql", "db.operation.name": name})
            log.info("sql streamed", extra={"db_operation": name, "duration_s": elapsed, "db_rows": rows})


BEGIN_CHANGE = """
select cmdb.begin_change(%(actor)s, %(reason)s, %(request)s, %(ticket)s, %(origin)s, %(subject)s, %(roles)s::text[])
"""
# The roles and the write scope of the caller (migration 0015), for a statement that checks rights but writes nothing.
SET_CALLER = "select rights.set_caller(%(roles)s::text[], %(subject)s)"
# The same, with a time limit for the statements of the transaction (a search, ADR 0052); and the time limit alone,
# with sign-in off.
SET_CALLER_TIMED = (
    "select rights.set_caller(%(roles)s::text[], %(subject)s), set_config('statement_timeout', %(timeout)s, true)"
)
SET_TIMEOUT = "select set_config('statement_timeout', %(timeout)s, true)"


@dataclass(frozen=True)
class TimeLimit:
    """A time limit for the statements of a read-only session, and the answer (503) when a statement passes it."""

    milliseconds: int
    message: str

    @property
    def setting(self) -> str:
        return f"{self.milliseconds}ms"


@asynccontextmanager
async def session(
    request: Request,
    change: Change | None = None,
    *,
    roles: tuple[str, ...] | None = None,
    subject: str | None = None,
    time_limit: TimeLimit | None = None,
) -> AsyncIterator[Session]:
    """A transaction on a pooled connection; with `change`, its change set is opened first.

    The change set also tells the database the caller's roles (`change.roles`) and subject, so its triggers check the
    rights and the write scope of every write. Without a change, `roles` and `subject` do the same for a statement
    that checks rights but writes nothing (a CSV check). With neither, and sign-in on, the roles and subject of the
    signed-in caller are used: every request of a signed-in caller resolves their scope, so read isolation (migration
    0016, ADR 0017) applies to reads too. This first statement is the session's set-up: the request still runs one
    statement of its own.

    With `time_limit` (a session without a change only), the set-up statement also sets a local `statement_timeout`;
    a statement that runs longer is cancelled and answered 503 with the message of the limit.

    Refused rights become 403, database rule violations 422, duplicates (also a value a uniqueness rule refuses) and
    stale rights 409, an unreachable database 503.
    """
    if change is not None and time_limit is not None:
        raise ValueError("a time limit is only for a session that writes nothing")
    pool: AsyncConnectionPool = request.app.state.pool
    change_set: object | None = None
    try:
        async with pool.connection(timeout=5) as conn, conn.transaction():
            s = Session(conn, request)
            if change is not None:
                change_set = await s.fetch(
                    "begin_change",
                    BEGIN_CHANGE,
                    {
                        "actor": change.actor,
                        "reason": change.reason,
                        # The id the log of API calls gives the request (ADR 0014), so both can be matched.
                        "request": getattr(request.state, "request_id", None) or uuid.uuid4(),
                        "ticket": change.ticket,
                        "origin": change.origin,
                        "subject": change.actor_subject,
                        "roles": None if change.roles is None else list(change.roles),
                    },
                )
            else:
                if roles is None:
                    who = identity(request)
                    if who.mode != "open":
                        roles, subject = tuple(sorted(who.roles)), who.subject
                if roles is not None and time_limit is not None:
                    params = {"roles": list(roles), "subject": subject, "timeout": time_limit.setting}
                    await s.fetch("set_caller", SET_CALLER_TIMED, params)
                elif roles is not None:
                    await s.fetch("set_caller", SET_CALLER, {"roles": list(roles), "subject": subject})
                elif time_limit is not None:
                    await s.fetch("set_timeout", SET_TIMEOUT, {"timeout": time_limit.setting})
            yield s
        # Committed: the log of API calls records the change set of the call.
        if isinstance(change_set, int):
            request.state.change_set_id = change_set
    except (PoolTimeout, psycopg.Error) as exc:
        if time_limit is not None and isinstance(exc, psycopg.errors.QueryCanceled):
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, time_limit.message) from exc
        if isinstance(exc, psycopg.Error) and exc.sqlstate == _RIGHT_REFUSED:
            raise HTTPException(status.HTTP_403_FORBIDDEN, exc.diag.message_primary) from exc
        if isinstance(exc, psycopg.Error) and exc.sqlstate == _NO_PRIVILEGE and "row-level security" in str(exc):
            # A row outside the caller's scope: the checks before it should have refused it with a clearer message.
            raise HTTPException(status.HTTP_403_FORBIDDEN, "you have no access to this item") from exc
        if isinstance(exc, psycopg.Error) and exc.sqlstate in (_RIGHTS_STALE, _DUPLICATE):
            raise HTTPException(status.HTTP_409_CONFLICT, exc.diag.message_primary) from exc
        answer = http_error(exc, (_RULE_VIOLATION,))
        if answer is None:
            raise
        raise answer from exc


# The places a CI is in (migration 0018, ADR 0019), from the outermost (a site) to the one it is located in directly:
# a walk up the live `located_in` relationships of the CI `c`. It runs as the caller: a relationship to a place the
# caller may not read is hidden (migration 0016), so the path stops below that place. A CI is in one place at most
# (rule max_targets 1); the walk stops at a cycle and after 20 levels.
_LOCATION_PATH = """
    (with recursive up(id, n, seen) as (
         select r.target_ci_id, 1, array[c.id, r.target_ci_id]
         from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id and t.code = 'located_in'
         where r.source_ci_id = c.id and r.deleted_at is null
         union all
         select r.target_ci_id, u.n + 1, u.seen || r.target_ci_id
         from up u
         join cmdb.ci_rel r on r.source_ci_id = u.id and r.deleted_at is null
         join cmdb.rel_type t on t.id = r.rel_type_id and t.code = 'located_in'
         where r.target_ci_id <> all (u.seen) and u.n < 20)
     select coalesce(jsonb_agg(jsonb_build_object('id', l.id, 'name', l.name, 'class', lk.code) order by u.n desc),
                     '[]'::jsonb)
     from up u join cmdb.ci l on l.id = u.id and l.deleted_at is null join cmdb.ci_class lk on lk.id = l.class_id)
"""

# The name of the owner organization comes from `party.organization_name()`, which the party module publishes
# (ADR 0003); it also sees a default organization that the insert of this statement has just created.
CI_COLUMNS = f"""
    jsonb_build_object('id', c.id, 'class', k.code, 'name', c.name, 'lifecycle', c.lifecycle, 'attrs', c.attrs,
                       'row_version', c.row_version, 'created_at', c.created_at, 'updated_at', c.updated_at,
                       'deleted_at', c.deleted_at, 'organization_id', c.org_id,
                       'organization_name', party.organization_name(c.org_id), 'criticality', c.criticality,
                       'location_path', {_LOCATION_PATH},
                       'product_model', cmdb.product_model_ref(c.product_model_id),
                       'os_model', cmdb.product_model_ref(c.os_model_id),
                       'end_of_support', cmdb.ci_end_of_support(c.product_model_id, c.os_model_id),
                       'eol_status', cmdb.eol_status(cmdb.ci_end_of_support(c.product_model_id, c.os_model_id)))
"""

# Without an organization, the database gives the CI the default organization (migration 0014). `identifiers`, when not
# null, are added in the same statement (cmdb.set_ci_identifiers sees the new CI: it is a VOLATILE function). Its answer
# gives `identifiers` and the `row_version` of the CI now: a change of identifiers may raise it (migration 0022).
CREATE_CI = f"""
with new as (
    insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id, criticality, product_model_id, os_model_id)
    select k.id, %(name)s, coalesce(%(lifecycle)s, 'planned'), %(attrs)s, %(organization)s::uuid, %(criticality)s::text,
           %(product_model)s::uuid, %(os_model)s::uuid
    from cmdb.ci_class k where k.code = %(class)s
    returning *)
select {CI_COLUMNS} || cmdb.set_ci_identifiers(c.id, %(identifiers)s::jsonb)
from new c join cmdb.ci_class k on k.id = c.class_id
"""  # noqa: S608 (constant fragments only, no values)

GET_CI = f"""
select {CI_COLUMNS} || jsonb_build_object('identifiers', cmdb.ci_identifier_list(c.id))
from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id where c.id = %(id)s
"""  # noqa: S608

# `identifiers` (ADR 0024), when not null, becomes the list of identifiers of the CI, in the same statement
# (cmdb.set_ci_identifiers, migration 0022); the answer gives the identifiers either way, and the row_version of the
# CI after them: a change of identifiers raises it when the CI itself did not change (lost update, ADR 0024).
# `attrs` is a merge patch: a key set to null is removed. `criticality` changes only when `criticality_set` (null
# removes it), and so do `product_model_id` with `product_model_set` and `os_model_id` with `os_model_set` (ADR 0021).
# With `row_version`, the CI changes only if it is still at
# that version. Null when the CI does not exist or is deleted; `{"conflict": true}` when its version moved on.
UPDATE_CI = f"""
with upd as (
    update cmdb.ci set
        name = coalesce(%(name)s, name),
        lifecycle = coalesce(%(lifecycle)s, lifecycle),
        org_id = coalesce(%(organization)s::uuid, org_id),
        criticality = case when %(criticality_set)s::boolean then %(criticality)s::text else criticality end,
        product_model_id = case when %(product_model_set)s::boolean then %(product_model)s::uuid
                                else product_model_id end,
        os_model_id = case when %(os_model_set)s::boolean then %(os_model)s::uuid else os_model_id end,
        attrs = case when %(attrs)s::jsonb is null then attrs
                     else (attrs || %(attrs)s::jsonb)
                          - array(select e.key from jsonb_each(%(attrs)s::jsonb) e where e.value = 'null'::jsonb)
                end
    where id = %(id)s and deleted_at is null
      and (%(row_version)s::int is null or row_version = %(row_version)s::int)
    returning *)
select coalesce(
    (select {CI_COLUMNS} || cmdb.set_ci_identifiers(c.id, %(identifiers)s::jsonb)
     from upd c join cmdb.ci_class k on k.id = c.class_id),
    case when exists (select 1 from cmdb.ci where id = %(id)s and deleted_at is null)
         then jsonb_build_object('conflict', true) end)
"""  # noqa: S608

DELETE_CI = "update cmdb.ci set deleted_at = now() where id = %(id)s and deleted_at is null returning id"
# What deleting a CI will do (migration 0068, ADR 0060), as the caller; null (404) when the CI does not exist, is
# deleted or is hidden.
DELETE_PREVIEW = """
select case when exists (select 1 from cmdb.ci where id = %(id)s and deleted_at is null)
            then cmdb.delete_preview(array[%(id)s::uuid], null) end
"""
# What deleting a set of CIs (a list of ids or a query of the filter engine) will do, and the delete itself: one
# statement, all or nothing, in the change set of the request (migration 0068, ADR 0060).
BULK_DELETE_PREVIEW = "select cmdb.delete_preview(%(ids)s::uuid[], %(query)s::jsonb)"
BULK_DELETE = (
    "select cmdb.bulk_delete(%(ids)s::uuid[], %(query)s::jsonb, %(expected_count)s::int, %(expected_token)s::text)"
)
# What changing a set of CIs will do, and the change itself: one statement, all or nothing, in the change set of the
# request (migration 0069, ADR 0060).
BULK_UPDATE_PREVIEW = "select cmdb.update_preview(%(ids)s::uuid[], %(query)s::jsonb, %(changes)s::jsonb)"
BULK_UPDATE = (
    "select cmdb.bulk_update(%(ids)s::uuid[], %(query)s::jsonb, %(changes)s::jsonb, %(expected_count)s::int, "
    "%(expected_token)s::text)"
)

# A copy of an item (migration 0070): what is copied and what is not is the rule of cmdb.copy_ci. Null when the item
# does not exist or the caller may not read it.
COPY_CI = """
select cmdb.copy_ci(%(id)s, %(name)s, %(organization)s::uuid, %(rel_types)s::text[], %(contacts)s, %(attrs)s)
"""

# Templates of items (migration 0071, ADR 0063): one function each, as the caller. Row level security hides the
# templates of organizations a scoped caller may not read; the triggers check the rights and the values of every
# write.
LIST_TEMPLATES = "select catalog.templates_json(%(class)s::text, %(limit)s::int, %(offset)s::int)"
GET_TEMPLATE = "select catalog.template_get(%(code)s::text)"
CREATE_TEMPLATE = """
select catalog.save_template(%(name)s::text, %(description)s::text, %(class)s::text, %(organization)s::uuid,
                             %(values)s::jsonb)
"""
UPDATE_TEMPLATE = "select catalog.update_template(%(code)s::text, %(changes)s::jsonb, %(row_version)s::int)"
DELETE_TEMPLATE = "select catalog.delete_template(%(code)s::text)"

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

# A merge patch of the attributes of a live relationship (ADR 0025): a key set to null is removed. The triggers check
# the rights, the write scope and the values, and write a version. `{"conflict": true}` when `row_version` is not
# the current one; null (404) when the relationship does not exist, is deleted or is hidden (read isolation).
UPDATE_REL = f"""
with upd as (
    update cmdb.ci_rel
    set attrs = (attrs || %(attrs)s::jsonb)
                - array(select e.key from jsonb_each(%(attrs)s::jsonb) e where e.value = 'null'::jsonb)
    where id = %(id)s and deleted_at is null
      and (%(row_version)s::int is null or row_version = %(row_version)s::int)
    returning *)
select coalesce(
    (select {REL_COLUMNS} from upd r join cmdb.rel_type t on t.id = r.rel_type_id),
    case when exists (select 1 from cmdb.ci_rel where id = %(id)s and deleted_at is null)
         then jsonb_build_object('conflict', true) end)
"""  # noqa: S608

DELETE_REL = "update cmdb.ci_rel set deleted_at = now() where id = %(id)s and deleted_at is null returning id"

# The owners of the impacted or needed CIs the caller may read (`shown`; a hidden CI is only counted), for UX plan U13
# ("Export the owners of the impacted items"): the people and teams with the role `owner`, by name. Read through
# party.ci_contact_info, the published view of the party module, as the caller: the policies of party apply, so an
# owner the caller may not read is left out. Computed once for all the shown CIs, as one object by CI id
# (`owners.by_ci`), not with a subquery or a join per CI: those make the plan of the statement dearer, and
# PostgreSQL then spends more time to compile it (JIT) than to run it (test_cmdb::test_ac4_impact_on_10000_cis...).
_OWNERS = """owners as (
    select coalesce(jsonb_object_agg(g.ci_id, g.owners), '{}'::jsonb) as by_ci
    from (select o.ci_id, jsonb_agg(jsonb_build_object('id', o.party_id, 'kind', o.party_kind, 'name', o.party_name)
                                    order by lower(o.party_name), o.party_id) as owners
          from party.ci_contact_info o
          where o.role = 'owner' and o.ci_id in (select s.ci_id from shown s)
          group by o.ci_id) g)"""
_OWNERS_OF = "coalesce((select w.by_ci from owners w) -> i.ci_id::text, '[]'::jsonb)"

# The whole impact computation is cmdb.impacted_by_set(): one recursive statement. Here it is only joined to names.
# `id` is the failing CI, or a list of CIs failing at the same time (the first one is reported as `ci_id`).
# `outcome` and `reason` come from cmdb.ha_eval() and only exist for applications, application and database
# instances and business services; one of those without a stored HA explanation is `unknown`, never safe.
# They are read from one object by CI id (`ha.by_ci`, one row by CI: the CIs fail together), as the owners, not with a
# join: a join on the result of a function makes the planner expect many rows, and so a plan dear enough to be
# compiled (JIT), which then takes more time than the statement itself.
# Read isolation (migration 0016, ADR 0017): the walk runs on the full graph (`*_full`, as the owner), and this
# statement, as the caller, keeps what the caller may see: impacted CIs of other organizations are only counted
# (`hidden`), and their ids in a path are null. Null (404) when a failing CI does not exist or is hidden.
IMPACT = f"""
with failing as (select array[]::uuid[] || %(id)s as ids),
walk as materialized (select i.* from cmdb.impacted_by_set_full((select ids from failing), %(max_depth)s) i),
ha as (select coalesce(jsonb_object_agg(h.ci_id, jsonb_build_array(h.outcome, h.reason)), '{{}}'::jsonb) as by_ci
       from cmdb.ha_eval_full((select ids from failing)) h),
shown as (
    select i.ci_id, i.depth, i.severity, i.path, i.via, c.name, k.code, c.criticality
    from walk i join cmdb.ci c on c.id = i.ci_id join cmdb.ci_class k on k.id = c.class_id),
{_OWNERS}
select case when (select count(*) from cmdb.ci, failing where id = any(failing.ids) and deleted_at is null)
                 = (select cardinality(failing.ids) from failing) then
    (select jsonb_build_object(
        'ci_id', (select ids[1] from failing), 'max_depth', %(max_depth)s::int,
        'hidden', (select count(*) from walk) - (select count(*) from shown),
        'impacted', coalesce(jsonb_agg(jsonb_build_object(
            'id', i.ci_id, 'name', i.name, 'class', i.code, 'depth', i.depth, 'severity', i.severity,
            'criticality', i.criticality, 'owners', {_OWNERS_OF},
            'path', (select jsonb_agg(case when exists (select 1 from cmdb.ci v where v.id = u.id) then to_jsonb(u.id)
                                           else 'null'::jsonb end order by u.n)
                     from unnest(i.path) with ordinality as u(id, n)),
            'via', i.via,
            'outcome', case when i.code in ('application', 'application_instance', 'database_instance',
                                            'business_service')
                            then coalesce((select h.by_ci from ha h) -> i.ci_id::text ->> 0, 'unknown') end,
            'reason', case when i.code in ('application', 'application_instance', 'database_instance',
                                           'business_service')
                           then coalesce((select h.by_ci from ha h) -> i.ci_id::text ->> 1,
                                         'no stored HA data explains this impact') end)
            order by i.depth, i.name, i.ci_id), '[]'::jsonb))
     from shown i)
end
"""  # noqa: S608 (constant fragments only, no values)

# The same walk as IMPACT, for the sentence of the item page ("2 business services, 5 items in all"): no list, only
# `counts` (the impacted CIs you may read, by class code) and `hidden`. It skips the owners, the paths and the high
# availability evaluation, which are most of the time and of the 1.4 MB of the full answer for a datacenter.
IMPACT_COUNTS = """
with failing as (select array[]::uuid[] || %(id)s as ids),
walk as materialized (select i.ci_id from cmdb.impacted_by_set_full((select ids from failing), %(max_depth)s) i),
shown as (select k.code from walk i join cmdb.ci c on c.id = i.ci_id join cmdb.ci_class k on k.id = c.class_id)
select case when (select count(*) from cmdb.ci, failing where id = any(failing.ids) and deleted_at is null)
                 = (select cardinality(failing.ids) from failing) then
    jsonb_build_object(
        'ci_id', (select ids[1] from failing), 'max_depth', %(max_depth)s::int,
        'hidden', (select count(*) from walk) - (select count(*) from shown), 'impacted', '[]'::jsonb,
        'counts', (select coalesce(jsonb_object_agg(q.code, q.n), '{}'::jsonb)
                   from (select code, count(*) as n from shown group by code) q))
end
"""

# Every CI this one depends on, transitively, once each, with depth, path and the relationship types crossed: the CIs
# whose failure impacts it (cmdb.depends_on_set, migration 0021, the reverse of the impact walk). As for IMPACT, the
# walk runs on the full graph (`cmdb.depends_on_set_full`, as the owner), and this
# statement, as the caller, keeps what the caller may see: CIs of other organizations are only counted (`hidden`), and
# their ids in a path are null. Null (404) when the CI does not exist, is deleted or is hidden.
DEPENDENCIES = f"""
with walk as materialized (
    select i.ci_id, i.depth, i.path, i.via
    from cmdb.depends_on_set_full(array[%(id)s::uuid], %(max_depth)s) i),
shown as (
    select i.ci_id, i.depth, i.path, i.via, c.name, k.code, c.criticality
    from walk i join cmdb.ci c on c.id = i.ci_id join cmdb.ci_class k on k.id = c.class_id),
{_OWNERS}
select case when exists (select 1 from cmdb.ci where id = %(id)s and deleted_at is null) then
    (select jsonb_build_object(
        'ci_id', %(id)s::uuid, 'max_depth', %(max_depth)s::int,
        'hidden', (select count(*) from walk) - (select count(*) from shown),
        'dependencies', coalesce(jsonb_agg(jsonb_build_object(
            'id', i.ci_id, 'name', i.name, 'class', i.code, 'depth', i.depth,
            'criticality', i.criticality, 'owners', {_OWNERS_OF},
            'path', (select jsonb_agg(case when exists (select 1 from cmdb.ci v where v.id = u.id) then to_jsonb(u.id)
                                           else 'null'::jsonb end order by u.n)
                     from unnest(i.path) with ordinality as u(id, n)),
            'via', i.via)
            order by i.depth, i.name, i.ci_id), '[]'::jsonb))
     from shown i)
end
"""  # noqa: S608 (constant fragments only, no values)

# The impact and the dependencies of a CI as a graph to draw: nodes and edges, at most `max_nodes` nodes (the CI
# itself included). `direction` is `impact`, `dependencies` or `both`. The walks are those of IMPACT and DEPENDENCIES
# (full graph, as the owner); the rest runs as the caller:
# - `reached`: every CI of the walks once, with its depth on each side (null when not reached on that side).
# - `kept`: the nearest CIs first, the CIs the caller may read before the others at the same depth, then by name. A CI
#   of another organization is a node only when it lies on the path of a kept CI the caller may read (it keeps that
#   CI in the right place); it has no id, name or class, and its key (`hidden-1`, ...) is numbered by depth, then by
#   the readable CI behind it, never by its id: the key is only valid within this answer (ADR 0017: shown as "an item
#   of another organization", never opened). Every other hidden CI is only counted in `hidden`.
# - Edges say "impact flows from `from` to `to`" (`to` depends on `from`), between kept nodes. Between two CIs the
#   caller may read: every live relationship along which impact flows (`cmdb.rel_flow`; not one whose `criticality`
#   is `optional`, ADR 0051), read as the caller, with its attributes (ADR 0025) when it has some. With a hidden end:
#   only the step of the walk that reached the CI (its path), without the relationship and its attributes.
# - `total` and `hidden` count every CI of the walks, kept or not; `truncated` says that `max_nodes` left out a CI the
#   caller may read, or a hidden CI on its path.
# Null (404) when the CI does not exist, is deleted or is hidden.
GRAPH = """
with
walk as materialized (
    select 'impact'::text as side, i.ci_id, i.depth, i.path, i.via
    from cmdb.impacted_by_set_full(array[%(id)s::uuid], %(max_depth)s) i
    where %(direction)s::text in ('impact', 'both')
    union all
    select 'dependencies'::text, d.ci_id, d.depth, d.path, d.via
    from cmdb.depends_on_set_full(array[%(id)s::uuid], %(max_depth)s) d
    where %(direction)s::text in ('dependencies', 'both')),
root as (
    select c.id, c.name, k.code as class
    from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id
    where c.id = %(id)s and c.deleted_at is null),
reached as (
    select w.ci_id,
           min(w.depth) filter (where w.side = 'impact') as impact_depth,
           min(w.depth) filter (where w.side = 'dependencies') as dependency_depth,
           min(w.depth) as depth
    from walk w
    where w.ci_id <> %(id)s
    group by w.ci_id),
seen as (
    select r.ci_id, r.impact_depth, r.dependency_depth, r.depth, c.id is not null as visible, c.name, k.code as class
    from reached r
    left join cmdb.ci c on c.id = r.ci_id
    left join cmdb.ci_class k on k.id = c.class_id),
-- the CIs the caller may read, nearest first, then by name
vis as (
    select s.ci_id, row_number() over (order by s.depth, lower(s.name), s.ci_id) as vn from seen s where s.visible),
-- each hidden CI on the path of a CI the caller may read, with the first such readable CI (by vis), the side and the
-- place on that path: a hidden CI with nothing readable behind it is never a node, only counted in `hidden`
behind as (
    select distinct on (u.id) u.id as ci_id, v.vn, w.side, u.pos
    from walk w
    join vis v on v.ci_id = w.ci_id
    cross join lateral unnest(w.path) with ordinality as u(id, pos)
    join seen h on h.ci_id = u.id and not h.visible
    order by u.id, v.vn, w.side, u.pos),
candidates as (
    select s.*, b.vn, b.side, b.pos
    from seen s left join behind b on b.ci_id = s.ci_id
    where s.visible or b.ci_id is not null),
-- nearest first; at the same depth the readable CIs by name, then the hidden ones by the readable CI behind them (no
-- order by the id of a hidden CI: the keys tell nothing about it)
ranked as (
    select c.*, row_number() over (order by c.depth, c.visible desc, lower(c.name),
                                            case when c.visible then c.ci_id end, c.vn, c.side, c.pos) as n
    from candidates c),
cut as (select r.* from ranked r where r.n < %(max_nodes)s),
-- a hidden CI stays only on the path of a readable CI that stays
on_kept_path as (
    select distinct u.id
    from walk w
    join cut v on v.ci_id = w.ci_id and v.visible
    cross join lateral unnest(w.path) as u(id)),
kept as (
    select c.*, case when c.visible then c.ci_id::text
                     else 'hidden-' || row_number() over (partition by c.visible order by c.n) end as key
    from cut c
    where c.visible or c.ci_id in (select p.id from on_kept_path p)),
-- the nodes the caller may read, the CI itself included, by id
readable as (
    select k.ci_id as id, k.key from kept k where k.visible
    union all
    select r.id, r.id::text from root r),
everyone as (
    select k.ci_id as id, k.key from kept k
    union all
    select r.id, r.id::text from root r),
rel_edges as (
    select case when f.impact_flows = 'to_source' then b.key else a.key end as from_key,
           case when f.impact_flows = 'to_source' then a.key else b.key end as to_key,
           t.code as rel_type, nullif(r.attrs, '{}'::jsonb) as attrs
    from cmdb.ci_rel r
    join readable a on a.id = r.source_ci_id
    join readable b on b.id = r.target_ci_id
    join cmdb.ci s on s.id = r.source_ci_id
    join cmdb.ci g on g.id = r.target_ci_id
    join cmdb.rel_flow f on f.rel_type_id = r.rel_type_id and f.source_class_id = s.class_id
                        and f.target_class_id = g.class_id and f.impact_flows <> 'none'
    join cmdb.rel_type t on t.id = r.rel_type_id
    where r.deleted_at is null and (r.attrs ->> 'criticality') is distinct from 'optional'),
-- the step of the walk that reached each CI: from the one before it on its path
steps as (
    select w.side, w.path[cardinality(w.path) - 1] as before, w.ci_id, w.via[cardinality(w.via)] as rel_type
    from walk w),
hidden_edges as (
    select case when s.side = 'impact' then p.key else c.key end as from_key,
           case when s.side = 'impact' then c.key else p.key end as to_key,
           s.rel_type, null::jsonb as attrs
    from steps s
    join everyone p on p.id = s.before
    join everyone c on c.id = s.ci_id
    where not exists (select 1 from readable x where x.id = s.before)
       or not exists (select 1 from readable x where x.id = s.ci_id)),
edges as (
    select from_key, to_key, rel_type, attrs from rel_edges
    union
    select from_key, to_key, rel_type, attrs from hidden_edges)
select case when exists (select 1 from root) then jsonb_build_object(
    'ci_id', %(id)s::uuid, 'direction', %(direction)s::text, 'max_depth', %(max_depth)s::int,
    'max_nodes', %(max_nodes)s::int,
    'total', (select count(*) from reached),
    'hidden', (select count(*) from seen where not visible),
    'truncated', (select count(*) from candidates) > (select count(*) from cut),
    'nodes', (select jsonb_build_array(jsonb_build_object(
                  'key', r.id::text, 'id', r.id, 'name', r.name, 'class', r.class, 'hidden', false,
                  'impact_depth', case when %(direction)s::text in ('impact', 'both') then 0 end,
                  'dependency_depth', case when %(direction)s::text in ('dependencies', 'both') then 0 end))
              from root r)
             || coalesce((select jsonb_agg(jsonb_build_object(
                  'key', k.key, 'id', case when k.visible then k.ci_id end, 'name', k.name, 'class', k.class,
                  'hidden', not k.visible, 'impact_depth', k.impact_depth, 'dependency_depth', k.dependency_depth)
                  order by k.n) from kept k), '[]'::jsonb),
    'edges', (select coalesce(jsonb_agg(jsonb_build_object('from', e.from_key, 'to', e.to_key, 'rel_type', e.rel_type)
                                        || case when e.attrs is not null then jsonb_build_object('attrs', e.attrs)
                                                else '{}'::jsonb end
                                        order by e.from_key, e.to_key, e.rel_type), '[]'::jsonb)
              from edges e))
end
"""

# Applications and business services that stop, or may stop (unknown), when one host, node or datacenter fails.
# Read isolation (migration 0016): the report runs on the full graph (`*_full`) and keeps the items the caller may
# see. A single point of failure of another organization is not named (`single_point_of_failure_hidden`), and the
# CIs of other organizations on a path are only counted (`hidden_in_path`).
SPOF = """
with s as materialized (select * from cmdb.single_points_of_failure_full())
select coalesce(jsonb_agg(jsonb_build_object(
    'ci', jsonb_build_object('id', c.id, 'name', c.name, 'class', k.code),
    'single_point_of_failure', case when f.id is not null then
        jsonb_build_object('id', f.id, 'name', f.name, 'class', fk.code) end,
    'single_point_of_failure_hidden', s.spof_id is not null and f.id is null,
    'outcome', s.outcome, 'reason', s.reason,
    'path', (select coalesce(jsonb_agg(jsonb_build_object('id', pc.id, 'name', pc.name, 'class', pk.code)
                                       order by u.n), '[]'::jsonb)
             from unnest(s.path) with ordinality as u(id, n)
             join cmdb.ci pc on pc.id = u.id join cmdb.ci_class pk on pk.id = pc.class_id),
    'hidden_in_path', (select count(*) from unnest(s.path) as u(id)
                       where not exists (select 1 from cmdb.ci v where v.id = u.id)))
    order by c.name, c.id, f.name, s.spof_id), '[]'::jsonb)
from s
join cmdb.ci c on c.id = s.ci_id join cmdb.ci_class k on k.id = c.class_id
left join cmdb.ci f on f.id = s.spof_id left join cmdb.ci_class fk on fk.id = f.class_id
"""

# Versions of the CI, of the relationships touching it and of its identifiers (ADR 0024; `refs` names the kind), oldest
# first. Read isolation (migration 0016): the policies keep the versions the caller may see (a CI version by its owner
# when written, a relationship version by its two ends, an identifier version by the owner of the CI). The version
# that moved the CI in from an organization the caller cannot see shows no old values. `refs` names the organizations
# and the product models (ADR 0021) whose ids are in the diff. A CI version with an empty diff only raised the
# row_version for a change of its identifiers (cmdb.ci_identifier_touch, migration 0022): left out, the identifier
# versions show the change. The relationship versions are found by the columns of their two ends (migration 0064),
# whose indexes a scoped caller can use.
HISTORY = """
select case when exists (select 1 from cmdb.ci where id = %(id)s) then
    (select coalesce(jsonb_agg(v.item order by v.at, v.item ->> 'kind' = 'identifier', v.version), '[]'::jsonb) from (
        select h.valid_from as at, h.row_version as version, jsonb_build_object(
            'kind', 'ci', 'entity_id', h.ci_id, 'version', h.row_version, 'op', h.op, 'at', h.valid_from,
            'rel_type', null, 'diff', d.diff,
            'refs', (select coalesce(jsonb_object_agg(o.id, o.name), '{}'::jsonb)
                     from party.organization_info o
                     where o.id::text in (select jsonb_array_elements_text(d.diff -> 'org_id')))
                    || (select coalesce(jsonb_object_agg(m.id, concat_ws(' ', f.name, m.name, nullif(m.version, ''))),
                                        '{}'::jsonb)
                        from catalog.product_model m join catalog.manufacturer f on f.id = m.manufacturer_id
                        where m.id::text in (select jsonb_array_elements_text(d.diff -> 'product_model_id')
                                             union all
                                             select jsonb_array_elements_text(d.diff -> 'os_model_id'))),
            'change_set', jsonb_build_object('id', cs.id, 'actor', cs.actor, 'actor_subject', cs.actor_subject,
                                             'origin', cs.origin, 'reason', cs.reason,
                                             'ticket_ref', cs.ticket_ref, 'request_id', cs.request_id)) as item
        from cmdb.ci_history h join cmdb.change_set cs on cs.id = h.change_set_id
        cross join lateral (
            select case when h.diff -> 'org_id' ->> 0 is not null
                             and not exists (select 1 from party.organization_info o
                                             where o.id::text = h.diff -> 'org_id' ->> 0)
                        then (select jsonb_object_agg(e.key, jsonb_build_array(null, e.value -> 1))
                              from jsonb_each(h.diff) e)
                        else h.diff end as diff) d
        where h.ci_id = %(id)s and not (h.op = 'U' and h.diff = '{}'::jsonb)
        union all
        select h.valid_from, h.row_version, jsonb_build_object(
            'kind', 'relationship', 'entity_id', h.rel_id, 'version', h.row_version, 'op', h.op, 'at', h.valid_from,
            'rel_type', (select t.code from cmdb.rel_type t where t.id = (h.snapshot ->> 'rel_type_id')::smallint),
            'diff', h.diff, 'refs', '{}'::jsonb,
            'change_set', jsonb_build_object('id', cs.id, 'actor', cs.actor, 'actor_subject', cs.actor_subject,
                                             'origin', cs.origin, 'reason', cs.reason,
                                             'ticket_ref', cs.ticket_ref, 'request_id', cs.request_id))
        from cmdb.ci_rel_history h join cmdb.change_set cs on cs.id = h.change_set_id
        where h.source_ci_id = %(id)s or h.target_ci_id = %(id)s
        union all
        -- Shown after the version of the CI written by the same change, which its trigger writes at the end of the
        -- statement: a new item shows "Created" first, then its identifiers.
        select t.at, h.row_version, jsonb_build_object(
            'kind', 'identifier', 'entity_id', h.identifier_id, 'version', h.row_version, 'op', h.op, 'at', t.at,
            'rel_type', null, 'diff', h.diff,
            'refs', (select jsonb_build_object(k.code, k.label) from cmdb.identifier_kind k
                     where k.code = h.snapshot ->> 'kind'),
            'change_set', jsonb_build_object('id', cs.id, 'actor', cs.actor, 'actor_subject', cs.actor_subject,
                                             'origin', cs.origin, 'reason', cs.reason,
                                             'ticket_ref', cs.ticket_ref, 'request_id', cs.request_id))
        from cmdb.ci_identifier_history h join cmdb.change_set cs on cs.id = h.change_set_id
        cross join lateral (
            select greatest(h.at, (select max(c.valid_from) from cmdb.ci_history c
                                   where c.ci_id = h.ci_id and c.change_set_id = h.change_set_id)) as at) t
        where h.ci_id = %(id)s
    ) v)
end
"""

# The item as it was at a time (ADR 0057): its version of that time, its relationships and identifiers then, read
# from history as the caller (the policies of the history tables decide). Null when the caller reads no version of
# the item valid at that time. Without a time: now, by the clock of the database.
CI_STATE_AT = "select cmdb.ci_state_at(%(id)s, coalesce(%(at)s::timestamptz, clock_timestamp()))"

# One page of live CIs, sorted by name, and the total count, each with its owner organization and its end of support
# (ADR 0021). `q` is a case-insensitive part of the name (served by ci_name_trgm_idx); `class` is a class code and takes
# its subclasses too. Null when that class does not exist. Optional filters, each a constant fragment chosen by
# `list_cis_sql`:
# - `organization`: the CIs of one organization (`organization`), and with `subtree` those of its sub-organizations too
#   (served by ci_org_class); `{"unknown": "organization"}` when that organization does not exist. The organizations
#   are read through what the party module publishes (ADR 0003).
# - `scope`: the organization scope of the top bar (UX plan step U18): the CIs of these organizations and of the
#   organizations under them, and of the shared organizations (`party.organization_filter`, migration 0077). With
#   `organization` too, both hold.
# - `criticality`: a list of levels; the CIs with one of them (ADR 0018).
# - `product_model`: the CIs whose product model or operating system is this model (served by ci_product_model and
#   ci_os_model).
# - `eol`: a list of end-of-support statuses (`cmdb.eol_status`).
# - `words` (1 to 5): `q` searched everywhere (design section 2.6, migration 0058), as the key `text` of a search: each
#   word `w1`... is a part of the search text of the CI (name and attribute values, cmdb.ci_search_text, served by
#   ci_search_text_trgm) or of the value of one of its identifiers (served by ci_identifier_value_trgm). Then `q` is
#   null. One constant fragment per word.
# Without `include_obsolete`, the CIs in an obsolete lifecycle state (Retired, Disposed: `lifecycle_state.is_obsolete`,
# ADR 0027) are left out.
_LIST_CIS = """
with cls as (select path from cmdb.ci_class where code = %(class)s::text),{orgs}{scope}
hit as (
    select c.id, c.name, c.lifecycle, c.created_at, c.updated_at, c.class_id, c.org_id, c.criticality,
           c.product_model_id, c.os_model_id
    from cmdb.ci c
    where c.deleted_at is null{obsolete}{level}{model}{eol}{words}
      and (%(q)s::text is null
           or lower(c.name) like '%%' || replace(replace(replace(lower(%(q)s::text), '\\', '\\\\'), '%%', '\\%%'),
                                                  '_', '\\_') || '%%')
      and (%(class)s::text is null or c.class_id in (
               select k.id from cmdb.ci_class k, cls where k.path <@ cls.path)){filter}{scope_filter}),
page as (
    select h.*, k.code as class_code, o.name as org_name,
           cmdb.ci_end_of_support(h.product_model_id, h.os_model_id) as end_of_support
    from hit h join cmdb.ci_class k on k.id = h.class_id
    left join party.organization_info o on o.id = h.org_id
    order by lower(h.name), h.name, h.id limit %(limit)s offset %(offset)s)
select case
    when %(class)s::text is not null and not exists (select 1 from cls) then null{unknown}
    else jsonb_build_object(
        'total', (select count(*) from hit), 'limit', %(limit)s::int, 'offset', %(offset)s::int,
        'items', (select coalesce(jsonb_agg(jsonb_build_object(
            'id', p.id, 'class', p.class_code, 'name', p.name, 'lifecycle', p.lifecycle,
            'created_at', p.created_at, 'updated_at', p.updated_at,
            'organization_id', p.org_id, 'organization_name', p.org_name, 'criticality', p.criticality,
            'end_of_support', p.end_of_support, 'eol_status', cmdb.eol_status(p.end_of_support))
            order by lower(p.name), p.name, p.id), '[]'::jsonb) from page p))
end
"""
_ORGS = """
orgs as (
    select case when %(subtree)s::boolean then array(select party.organization_subtree(%(organization)s::uuid))
                else array(select o.id from party.organization_info o where o.id = %(organization)s::uuid)
           end as ids),"""
_ORG_FILTER = """
      and c.org_id = any ((select ids from orgs)::uuid[])"""
_ORG_UNKNOWN = """
    when cardinality((select ids from orgs)) = 0 then jsonb_build_object('unknown', 'organization')"""
_SCOPE = """
scope as (select party.organization_filter(null::uuid, false, %(scope)s::uuid[]) as ids),"""
_SCOPE_FILTER = """
      and c.org_id = any ((select ids from scope)::uuid[])"""
_LEVEL = """
      and c.criticality = any (%(criticality)s::text[])"""
_MODEL = """
      and (c.product_model_id = %(product_model)s::uuid or c.os_model_id = %(product_model)s::uuid)"""
_EOL = """
      and cmdb.eol_status(cmdb.ci_end_of_support(c.product_model_id, c.os_model_id)) = any (%(eol)s::text[])"""
# A word of `q` searched everywhere; `{n}` is the number of the word (1 to 5), the word itself is a parameter. The words
# are intersected (`_WORDS`), so each one is computed once.
_WORD = """(select x.id from cmdb.ci x where x.deleted_at is null
              and cmdb.ci_search_text(x.name, x.attrs) like '%%' || cmdb.filter_like_text(lower(%(w{n})s::text)) || '%%'
            union all
            select i.ci_id from cmdb.ci_identifier i
            where lower(i.value) like '%%' || cmdb.filter_like_text(lower(%(w{n})s::text)) || '%%')"""
# `is true` keeps the set a hashed subplan, built once, not a semi-join that may compare each item with each item of the
# set under row level security (see cmdb.filter_where, migration 0058).
_WORDS = """
      and (c.id in ({words})) is true"""
# The CIs in an obsolete lifecycle state (migration 0031, ADR 0027) are left out: a constant fragment, no parameter.
_NOT_OBSOLETE = """
      and c.lifecycle not in (select s.code from cmdb.lifecycle_state s where s.is_obsolete)"""


@cache
def list_cis_sql(
    *,
    organization: bool = False,
    scope: bool = False,
    criticality: bool = False,
    model: bool = False,
    eol: bool = False,
    include_obsolete: bool = False,
    words: int = 0,
) -> str:
    """The list of CIs with the filters asked for: constant fragments only, values stay parameters."""
    return _LIST_CIS.format(
        words=_WORDS.format(words="\n        intersect\n        ".join(_WORD.format(n=n) for n in range(1, words + 1)))
        if words
        else "",
        obsolete="" if include_obsolete else _NOT_OBSOLETE,
        orgs=_ORGS if organization else "",
        filter=_ORG_FILTER if organization else "",
        unknown=_ORG_UNKNOWN if organization else "",
        scope=_SCOPE if scope else "",
        scope_filter=_SCOPE_FILTER if scope else "",
        level=_LEVEL if criticality else "",
        model=_MODEL if model else "",
        eol=_EOL if eol else "",
    )


LIST_CIS = list_cis_sql()
LIST_CIS_OF_ORGANIZATION = list_cis_sql(organization=True)
LIST_CIS_BY_CRITICALITY = list_cis_sql(criticality=True)
LIST_CIS_OF_ORGANIZATION_BY_CRITICALITY = list_cis_sql(organization=True, criticality=True)

# The business criticality of a CI and its effective criticality (ADR 0018): the highest among the CI and the CIs its
# failure impacts, from cmdb.effective_criticality (migration 0017), which walks the full graph and counts only the CIs
# the caller may read. `source` is the CI that gives the effective value, when it is another one. `hidden_impacted`
# counts the impacted CIs the caller may not read (not counted, as the `hidden` of the impact). Null (404) when the
# CI does not exist or the caller may not read it.
CI_CRITICALITY = """
select jsonb_build_object(
    'ci_id', c.id, 'criticality', c.criticality, 'effective_criticality', e.criticality,
    'source', case when s.id is not null then jsonb_build_object('id', s.id, 'name', s.name, 'class', k.code) end,
    'hidden_impacted', coalesce(e.hidden_impacted, 0))
from cmdb.ci c
left join lateral cmdb.effective_criticality(c.id) e on true
left join cmdb.ci s on s.id = e.source_id
left join cmdb.ci_class k on k.id = s.class_id
where c.id = %(id)s
"""

# Both directions of a CI's live relationships, with the other CI and the attributes of the relationship (ADR 0025).
# `label` reads from this CI's side.
# Null when the CI does not exist.
CI_RELATIONSHIPS = """
select case when exists (select 1 from cmdb.ci where id = %(id)s) then
    (select coalesce(jsonb_agg(jsonb_build_object(
        'id', x.id, 'rel_type', x.code, 'direction', x.direction, 'label', x.label,
        'ci', jsonb_build_object('id', o.id, 'class', k.code, 'name', o.name),
        'attrs', x.attrs, 'row_version', x.row_version)
        order by x.code, x.direction, lower(o.name), o.id), '[]'::jsonb)
     from (
        select r.id, t.code, 'outgoing' as direction, t.forward_label as label, r.target_ci_id as other, r.attrs,
               r.row_version
        from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id
        where r.source_ci_id = %(id)s and r.deleted_at is null
        union all
        select r.id, t.code, 'incoming', t.reverse_label, r.source_ci_id, r.attrs, r.row_version
        from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id
        where r.target_ci_id = %(id)s and r.deleted_at is null) x
     join cmdb.ci o on o.id = x.other and o.deleted_at is null
     join cmdb.ci_class k on k.id = o.class_id)
end
"""

# The IP addresses recorded in a subnet (class pack "network", migration 0026, ADR 0026): the live items of class
# `ip_address` (or below) that are `in_subnet` this CI, by address, each with the item it is `assigned_to`. `size`
# is the number of addresses of an IPv4 network (null for IPv6 and for a CI that is not a subnet). As the caller:
# the addresses and the items the caller may not read are left out, and not counted. Null when the CI does not exist.
SUBNET_ADDRESSES = """
select jsonb_build_object(
    'ci_id', c.id,
    'network', case when sn then c.attrs ->> 'network' end,
    'size', case when sn and family((c.attrs ->> 'network')::cidr) = 4
                 then 1::bigint << (32 - masklen((c.attrs ->> 'network')::cidr)) end,
    'used', coalesce(jsonb_array_length(a.list), 0),
    'addresses', coalesce(a.list, '[]'::jsonb))
from cmdb.ci c
cross join lateral (select cmdb.class_under(c.class_id, 'subnet') as sn) k
left join lateral (
    select jsonb_agg(jsonb_build_object(
        'id', ip.id, 'name', ip.name, 'lifecycle', ip.lifecycle, 'address', ip.attrs ->> 'address',
        'dns_name', ip.attrs ->> 'dns_name',
        'allocation', (select v.label from catalog.lookup_value v
                       join catalog.lookup_list l on l.id = v.list_id and l.code = 'ip_allocation'
                       where v.code = ip.attrs ->> 'allocation'),
        'assigned_to', (select jsonb_build_object('id', h.id, 'name', h.name, 'class', hk.code)
                        from cmdb.ci_rel x
                        join cmdb.rel_type xt on xt.id = x.rel_type_id and xt.code = 'assigned_to'
                        join cmdb.ci h on h.id = x.target_ci_id and h.deleted_at is null
                        join cmdb.ci_class hk on hk.id = h.class_id
                        where x.source_ci_id = ip.id and x.deleted_at is null
                        order by h.name limit 1))
        order by (ip.attrs ->> 'address')::inet, ip.id) as list
    from cmdb.ci_rel r
    join cmdb.rel_type t on t.id = r.rel_type_id and t.code = 'in_subnet'
    join cmdb.ci ip on ip.id = r.source_ci_id and ip.deleted_at is null
    where r.target_ci_id = c.id and r.deleted_at is null and cmdb.class_under(ip.class_id, 'ip_address')
) a on true
where c.id = %(id)s
"""

# The components of an application (roadmap 8.1, migration 0053, ADR 0049): the live items of class `component` (or
# below) that the item `contains`, by name, each with its kind, language and build tool (the labels of their lists),
# its identifiers, and its live instances (application instances and OpenShift workloads that are `instance_of` it).
# `other_instances`: the live instances the item contains that are an instance of none of these components. As the
# caller: the items, relationships and identifiers of organizations the caller may not read are left out (a unit sees
# only its own instances of a shared component). Empty lists for an item that is not an application. Null when the CI
# does not exist.
_LOOKUP_LABEL = """coalesce((select v.label from catalog.lookup_value v
                       join catalog.lookup_list l on l.id = v.list_id and l.code = '{list}'
                       where v.code = c.attrs ->> '{attr}'), c.attrs ->> '{attr}')"""
APP_COMPONENTS = f"""
select jsonb_build_object(
    'ci_id', a.id,
    'components', coalesce(cs.list, '[]'::jsonb),
    'other_instances', coalesce(o.list, '[]'::jsonb))
from cmdb.ci a
left join lateral (
    select jsonb_agg(jsonb_build_object(
        'id', c.id, 'name', c.name, 'class', k.code, 'lifecycle', c.lifecycle,
        'organization_id', c.org_id, 'organization_name', party.organization_name(c.org_id),
        'kind', {_LOOKUP_LABEL.format(list="component_kind", attr="component_kind")},
        'language', {_LOOKUP_LABEL.format(list="programming_language", attr="language")},
        'build_tool', {_LOOKUP_LABEL.format(list="build_tool", attr="build_tool")},
        'repository_path', c.attrs ->> 'repository_path',
        'identifiers', (select coalesce(jsonb_agg(jsonb_build_object('kind', i.kind, 'kind_label', ik.label,
                                                                     'value', i.value)
                                                  order by ik.sort_order, ik.code, i.normalized), '[]'::jsonb)
                        from cmdb.ci_identifier i join cmdb.identifier_kind ik on ik.code = i.kind
                        where i.ci_id = c.id),
        'instances', (select coalesce(jsonb_agg(jsonb_build_object(
                                'id', n.id, 'name', n.name, 'class', nk.code, 'lifecycle', n.lifecycle,
                                'environment', n.attrs ->> 'environment', 'organization_id', n.org_id,
                                'organization_name', party.organization_name(n.org_id))
                             order by n.name, n.id), '[]'::jsonb)
                      from cmdb.ci_rel x
                      join cmdb.rel_type xt on xt.id = x.rel_type_id and xt.code = 'instance_of'
                      join cmdb.ci n on n.id = x.source_ci_id and n.deleted_at is null
                      join cmdb.ci_class nk on nk.id = n.class_id
                      where x.target_ci_id = c.id and x.deleted_at is null))
        order by c.name, c.id) as list
    from cmdb.ci_rel r
    join cmdb.rel_type t on t.id = r.rel_type_id and t.code = 'contains'
    join cmdb.ci c on c.id = r.target_ci_id and c.deleted_at is null
    join cmdb.ci_class k on k.id = c.class_id
    where r.source_ci_id = a.id and r.deleted_at is null and cmdb.class_under(c.class_id, 'component')
) cs on true
left join lateral (
    select jsonb_agg(jsonb_build_object(
        'id', n.id, 'name', n.name, 'class', nk.code, 'lifecycle', n.lifecycle,
        'environment', n.attrs ->> 'environment', 'organization_id', n.org_id,
        'organization_name', party.organization_name(n.org_id))
        order by n.name, n.id) as list
    from cmdb.ci_rel r
    join cmdb.rel_type t on t.id = r.rel_type_id and t.code = 'contains'
    join cmdb.ci n on n.id = r.target_ci_id and n.deleted_at is null
    join cmdb.ci_class nk on nk.id = n.class_id
    where r.source_ci_id = a.id and r.deleted_at is null and cmdb.class_under(n.class_id, 'application_instance')
      and not exists (
          select 1 from cmdb.ci_rel x
          join cmdb.rel_type xt on xt.id = x.rel_type_id and xt.code = 'instance_of'
          join cmdb.ci_rel y on y.target_ci_id = x.target_ci_id and y.source_ci_id = a.id and y.deleted_at is null
                            and y.rel_type_id = t.id
          join cmdb.ci m on m.id = x.target_ci_id and m.deleted_at is null
          where x.source_ci_id = n.id and x.deleted_at is null)
) o on true
where a.id = %(id)s
"""  # noqa: S608 (constant fragments only, no values)

# The APIs of an item (roadmap 8.10, migration 0055, ADR 0051). For a component: the APIs it `provides` and those it
# `consumes`; for an API: the components that provide it and those that consume it, and its other major versions (the
# live items of class `api` that share one of its `api_id` identifiers), by major version then name. A consumer link
# has its attributes: the criticality (code and label), the labels of the protocol and of the authentication, the
# version of the consumer and the notes. Each list by name. As the caller: the items and relationships of organizations
# the caller may not read are left out. Empty lists for an item that is neither. Null when the CI does not exist.
# For an application: in `provides` and `consumes`, after its own links, the links of the components it `contains`,
# each with the component (`via_id`, `via_name`). For an API: `runs_at`, where it runs: the live instances of each
# provider (the items that are an `instance_of` a component; the application instances an application `contains`), by
# provider, environment and name, each with what it `runs_on`.
_REL_LABEL = """coalesce((select v.label from catalog.lookup_value v
                       join catalog.lookup_list l on l.id = v.list_id and l.code = '{list}'
                       where v.code = r.attrs ->> '{attr}'), r.attrs ->> '{attr}')"""
_VERSION_MAJOR = "case when jsonb_typeof(o.attrs -> 'version_major') = 'number' then o.attrs -> 'version_major' end"
_API_LINKS = """(select coalesce(jsonb_agg(jsonb_build_object(
        'relationship_id', r.id, 'id', o.id, 'name', o.name, 'class', ok.code, 'lifecycle', o.lifecycle,
        'organization_id', o.org_id, 'organization_name', party.organization_name(o.org_id),
        'version_major', {version_major},
        'criticality', r.attrs ->> 'criticality',
        'criticality_label', {criticality},
        'protocol', {protocol},
        'auth', {auth},
        'since_version', r.attrs ->> 'since_version',
        'notes', r.attrs ->> 'notes',
        'via_id', null, 'via_name', null)
        order by o.name, o.id), '[]'::jsonb)
    from cmdb.ci_rel r
    join cmdb.rel_type t on t.id = r.rel_type_id and t.code = '{rel}'
    join cmdb.ci o on o.id = r.{other}_ci_id and o.deleted_at is null
    join cmdb.ci_class ok on ok.id = o.class_id
    where r.{own}_ci_id = a.id and r.deleted_at is null)"""
# The same, for an application: the APIs that the components it `contains` provide or consume, with the component.
_APP_API_LINKS = """(select coalesce(jsonb_agg(jsonb_build_object(
        'relationship_id', r.id, 'id', o.id, 'name', o.name, 'class', ok.code, 'lifecycle', o.lifecycle,
        'organization_id', o.org_id, 'organization_name', party.organization_name(o.org_id),
        'version_major', {version_major},
        'criticality', r.attrs ->> 'criticality',
        'criticality_label', {criticality},
        'protocol', {protocol},
        'auth', {auth},
        'since_version', r.attrs ->> 'since_version',
        'notes', r.attrs ->> 'notes',
        'via_id', m.id, 'via_name', m.name)
        order by o.name, m.name, o.id, m.id), '[]'::jsonb)
    from cmdb.ci_rel cr
    join cmdb.rel_type ct on ct.id = cr.rel_type_id and ct.code = 'contains'
    join cmdb.ci m on m.id = cr.target_ci_id and m.deleted_at is null and cmdb.class_under(m.class_id, 'component')
    join cmdb.ci_rel r on r.source_ci_id = m.id and r.deleted_at is null
    join cmdb.rel_type t on t.id = r.rel_type_id and t.code = '{rel}'
    join cmdb.ci o on o.id = r.target_ci_id and o.deleted_at is null
    join cmdb.ci_class ok on ok.id = o.class_id
    where cr.source_ci_id = a.id and cr.deleted_at is null and cmdb.class_under(a.class_id, 'application'))"""
# Where an API runs: the live instances of its providers (components or applications), each with what it runs on.
_RUNS_AT = """(select coalesce(jsonb_agg(jsonb_build_object(
        'id', i.id, 'name', i.name, 'class', ik.code, 'lifecycle', i.lifecycle,
        'environment', i.attrs ->> 'environment',
        'organization_id', i.org_id, 'organization_name', party.organization_name(i.org_id),
        'provider_id', p.id, 'provider_name', p.name,
        'runs_on', (
            select coalesce(jsonb_agg(jsonb_build_object('id', h.id, 'name', h.name, 'class', hk.code)
                                      order by h.name, h.id), '[]'::jsonb)
            from cmdb.ci_rel hr
            join cmdb.rel_type ht on ht.id = hr.rel_type_id and ht.code = 'runs_on'
            join cmdb.ci h on h.id = hr.target_ci_id and h.deleted_at is null
            join cmdb.ci_class hk on hk.id = h.class_id
            where hr.source_ci_id = i.id and hr.deleted_at is null))
        order by p.name, p.id, i.attrs ->> 'environment' nulls last, i.name, i.id), '[]'::jsonb)
    from cmdb.ci_rel pr
    join cmdb.rel_type pt on pt.id = pr.rel_type_id and pt.code = 'provides'
    join cmdb.ci p on p.id = pr.source_ci_id and p.deleted_at is null
    cross join lateral (
        -- a component: the items that are an instance of it
        select ir.source_ci_id as id
        from cmdb.ci_rel ir
        join cmdb.rel_type it on it.id = ir.rel_type_id and it.code = 'instance_of'
        where ir.target_ci_id = p.id and ir.deleted_at is null
        union
        -- an application (migration 0072): the application instances it contains
        select ar.target_ci_id
        from cmdb.ci_rel ar
        join cmdb.rel_type art on art.id = ar.rel_type_id and art.code = 'contains'
        join cmdb.ci ai on ai.id = ar.target_ci_id and cmdb.class_under(ai.class_id, 'application_instance')
        where ar.source_ci_id = p.id and ar.deleted_at is null and cmdb.class_under(p.class_id, 'application')
    ) ins
    join cmdb.ci i on i.id = ins.id and i.deleted_at is null
    join cmdb.ci_class ik on ik.id = i.class_id
    where pr.target_ci_id = a.id and pr.deleted_at is null and cmdb.class_under(a.class_id, 'api'))"""


def _api_links(rel: str, own: str, other: str, template: str = _API_LINKS) -> str:
    return template.format(
        rel=rel,
        own=own,
        other=other,
        version_major=_VERSION_MAJOR,
        criticality=_REL_LABEL.format(list="consumer_criticality", attr="criticality"),
        protocol=_REL_LABEL.format(list="protocol", attr="protocol"),
        auth=_REL_LABEL.format(list="api_auth", attr="auth"),
    )


API_LINKS = f"""
select jsonb_build_object(
    'ci_id', a.id,
    'provides', {_api_links("provides", "source", "target")}
                || {_api_links("provides", "source", "target", _APP_API_LINKS)},
    'consumes', {_api_links("consumes", "source", "target")}
                || {_api_links("consumes", "source", "target", _APP_API_LINKS)},
    'runs_at', {_RUNS_AT},
    'providers', {_api_links("provides", "target", "source")},
    'consumers', {_api_links("consumes", "target", "source")},
    'versions', (
        select coalesce(jsonb_agg(jsonb_build_object(
            'id', o.id, 'name', o.name, 'lifecycle', o.lifecycle, 'version_major', {_VERSION_MAJOR},
            'organization_id', o.org_id, 'organization_name', party.organization_name(o.org_id))
            order by (o.attrs ->> 'version_major') ~ '^[0-9]+$' desc,
                     case when (o.attrs ->> 'version_major') ~ '^[0-9]+$' then (o.attrs ->> 'version_major')::numeric
                     end, o.name, o.id), '[]'::jsonb)
        from cmdb.ci o
        where o.id <> a.id and o.deleted_at is null and cmdb.class_under(o.class_id, 'api')
          and o.id in (select y.ci_id
                       from cmdb.ci_identifier x
                       join cmdb.ci_identifier y on y.kind = x.kind and y.normalized = x.normalized
                       where x.ci_id = a.id and x.kind = 'api_id')
          and cmdb.class_under(a.class_id, 'api')))
from cmdb.ci a
where a.id = %(id)s
"""  # noqa: S608 (constant fragments only, no values)

# The API map of an item (roadmap 8.10, ADR 0051): the graph of `provides` and `consumes` around an application, a
# component or an API, to draw. A breadth-first walk, a CI visited once, up to `max_depth` steps: from a component to
# the APIs it provides and consumes, from an API to its providers and consumers; from an application, the first step
# goes to the components it `contains`. `layer` places each node in a column, so that the drawing reads from left to
# right as a call goes: a provider one column left of its API, a consumer one column right; the item asked about is
# in column 0 (an application, its components in column 1). The nearest `max_nodes` nodes (the item included) are
# kept, by depth then name; `truncated` says some were left out. Edges between kept nodes: `from` provides or is
# called by `to` (provides: component to API; consumes: API to consumer, with the attributes of the link; contains:
# the application to its components). Unlike GRAPH, the walk runs as the caller: the items and relationships of
# organizations the caller may not read are not in the map and not counted (the impact view counts them). Null (404)
# when the CI does not exist, is deleted or is hidden.
API_MAP = """
with recursive
types as materialized (select t.id, t.code from cmdb.rel_type t where t.code in ('provides', 'consumes', 'contains')),
root as (
    select c.id, c.name, k.code as class, cmdb.class_under(c.class_id, 'application') as is_app
    from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id
    where c.id = %(id)s and c.deleted_at is null),
bfs(depth, ids, layers, seen) as (
    select 0, array[r.id], array[0], array[r.id] from root r
    union all
    select b.depth + 1, n.ids, n.layers, b.seen || n.ids
    from bfs b
    cross join lateral (
        select coalesce(array_agg(x.id order by x.id), '{}') as ids,
               coalesce(array_agg(x.layer order by x.id), '{}') as layers
        from (
            select distinct on (e.id) e.id, e.layer
            from (
                -- the item is the component: the API it provides one column right, the API it calls one left
                select r.target_ci_id as id, f.layer + case t.code when 'provides' then 1 else -1 end as layer
                from unnest(b.ids, b.layers) as f(id, layer)
                join cmdb.ci_rel r on r.source_ci_id = f.id and r.deleted_at is null
                join types t on t.id = r.rel_type_id and t.code in ('provides', 'consumes')
                union all
                -- the item is the API: its providers one column left, its consumers one right
                select r.source_ci_id, f.layer + case t.code when 'provides' then -1 else 1 end
                from unnest(b.ids, b.layers) as f(id, layer)
                join cmdb.ci_rel r on r.target_ci_id = f.id and r.deleted_at is null
                join types t on t.id = r.rel_type_id and t.code in ('provides', 'consumes')
                union all
                -- from an application, the first step: the components it contains
                select r.target_ci_id, 1
                from root a
                join cmdb.ci_rel r on r.source_ci_id = a.id and r.deleted_at is null
                join types t on t.id = r.rel_type_id and t.code = 'contains'
                join cmdb.ci m on m.id = r.target_ci_id and cmdb.class_under(m.class_id, 'component')
                where b.depth = 0 and a.is_app
            ) e
            join cmdb.ci c on c.id = e.id and c.deleted_at is null
            where not e.id = any (b.seen)
            order by e.id, e.layer
        ) x
    ) n
    where b.depth < %(max_depth)s and cardinality(b.ids) > 0),
reached as (
    select u.id, u.layer, b.depth, c.name, k.code as class
    from bfs b
    cross join lateral unnest(b.ids, b.layers) as u(id, layer)
    join cmdb.ci c on c.id = u.id
    join cmdb.ci_class k on k.id = c.class_id
    where b.depth > 0),
ranked as (select r.*, row_number() over (order by r.depth, lower(r.name), r.id) as n from reached r),
kept as (
    select r.id, r.name, r.class, 0 as layer, 0 as depth, 0::bigint as n from root r
    union all
    select k.id, k.name, k.class, k.layer, k.depth, k.n from ranked k where k.n < %(max_nodes)s),
edges as (
    select case when t.code = 'consumes' then r.target_ci_id else r.source_ci_id end as from_id,
           case when t.code = 'consumes' then r.source_ci_id else r.target_ci_id end as to_id,
           t.code as rel_type, nullif(r.attrs, '{}'::jsonb) as attrs
    from kept a
    join cmdb.ci_rel r on r.source_ci_id = a.id and r.deleted_at is null
    join types t on t.id = r.rel_type_id
    join kept g on g.id = r.target_ci_id
    where t.code <> 'contains' or a.n = 0)
select case when exists (select 1 from root) then jsonb_build_object(
    'ci_id', %(id)s::uuid, 'max_depth', %(max_depth)s::int, 'max_nodes', %(max_nodes)s::int,
    'total', (select count(*) from reached),
    'truncated', (select count(*) from reached) >= %(max_nodes)s,
    'nodes', (select jsonb_agg(jsonb_build_object('id', k.id, 'name', k.name, 'class', k.class, 'layer', k.layer,
                                                  'depth', k.depth) order by k.n) from kept k),
    'edges', (select coalesce(jsonb_agg(jsonb_build_object('from', e.from_id, 'to', e.to_id, 'rel_type', e.rel_type)
                                        || case when e.attrs is not null then jsonb_build_object('attrs', e.attrs)
                                                else '{}'::jsonb end
                                        order by e.from_id, e.to_id, e.rel_type), '[]'::jsonb)
              from edges e))
end
"""

# Every place (a CI of a class under `location`, migration 0018) as a tree, depth first, places by name under the place
# they are located in (`located_in`). As the caller: the places, relationships and items the caller may not read are
# left out (migration 0016), so a place whose parent is hidden is a root. `items` counts the CIs that are not places
# and are located directly in the place; `children` the places directly in it.
LOCATION_TREE = """
with recursive
loc as materialized (
    select c.id, c.name, c.lifecycle, k.code as class
    from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id
    where c.deleted_at is null and k.path <@ (select path from cmdb.ci_class where code = 'location')),
located as materialized (
    select r.source_ci_id as id, r.target_ci_id as parent_id
    from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id and t.code = 'located_in'
    where r.deleted_at is null),
parent as materialized (
    select l.id, l.parent_id from located l
    where l.id in (select id from loc) and l.parent_id in (select id from loc)),
tree as (
    select l.id, l.name, l.lifecycle, l.class, null::uuid as parent_id, 0 as depth,
           array[lower(l.name), l.id::text] as sort_key, array[l.id] as seen
    from loc l where not exists (select 1 from parent p where p.id = l.id)
    union all
    select l.id, l.name, l.lifecycle, l.class, p.parent_id, t.depth + 1,
           t.sort_key || array[lower(l.name), l.id::text], t.seen || l.id
    from tree t join parent p on p.parent_id = t.id join loc l on l.id = p.id
    where l.id <> all (t.seen)),
children as (select parent_id, count(*) as n from tree where parent_id is not null group by parent_id),
items as (
    select l.parent_id, count(*) as n
    from located l join cmdb.ci s on s.id = l.id and s.deleted_at is null
    where l.parent_id in (select id from loc) and l.id not in (select id from loc)
    group by l.parent_id)
select coalesce(jsonb_agg(jsonb_build_object(
    'id', t.id, 'name', t.name, 'class', t.class, 'lifecycle', t.lifecycle, 'parent_id', t.parent_id,
    'depth', t.depth, 'children', coalesce(c.n, 0), 'items', coalesce(i.n, 0))
    order by t.sort_key), '[]'::jsonb)
from tree t
left join children c on c.parent_id = t.id
left join items i on i.parent_id = t.id
"""

# The classes of the metamodel, parents before children. `deprecated`: the class or a class above it is deprecated
# (ADR 0020), so it takes no new items.
LIST_CLASSES = """
select coalesce(jsonb_agg(jsonb_build_object(
    'code', k.code, 'label', k.label, 'parent', p.code, 'is_abstract', k.is_abstract,
    'deprecated', exists (select 1 from cmdb.ci_class d where d.path @> k.path and d.deprecated)) order by k.path),
    '[]'::jsonb)
from cmdb.ci_class k left join cmdb.ci_class p on p.id = k.parent_id
"""

# The attributes a CI of this class may have: its own and those of its ancestors, root first. When a class and an
# ancestor define the same code, the deepest definition wins. A lookup attribute (ADR 0021) gives its list and the
# values of the list, inactive ones too (a CI may still have one). Null when the class does not exist.
CLASS_ATTRIBUTES = """
with cls as (select id from cmdb.ci_class where code = %(class)s::text),
attr as (
    select distinct on (e.code) e.code, e.label, e.data_type, e.enum_values, e.ref_class_id, e.is_required,
           ad.help_text, e.lookup_list_id, nlevel(d.path) as depth
    from cmdb.class_attr_effective e
    join cls on cls.id = e.class_id
    join cmdb.ci_class d on d.id = e.defined_on
    join cmdb.attr_def ad on ad.class_id = e.defined_on and ad.code = e.code
    order by e.code, nlevel(d.path) desc)
select case when exists (select 1 from cls) then
    (select coalesce(jsonb_agg(jsonb_build_object(
        'code', a.code, 'label', a.label, 'data_type', a.data_type, 'enum_values', to_jsonb(a.enum_values),
        'ref_class', rc.code, 'is_required', a.is_required, 'help_text', a.help_text, 'lookup_list', l.code,
        'lookup_values', case when l.id is not null then
            (select coalesce(jsonb_agg(jsonb_build_object('code', v.code, 'label', v.label, 'active', v.active)
                                       order by v.sort_order, v.label, v.code), '[]'::jsonb)
             from catalog.lookup_value v where v.list_id = l.id) end)
        order by a.depth, a.code), '[]'::jsonb)
     from attr a
     left join cmdb.ci_class rc on rc.id = a.ref_class_id
     left join catalog.lookup_list l on l.id = a.lookup_list_id)
end
"""

# The lifecycle states, in their natural order. `is_obsolete` (migration 0031): left out of lists unless asked for.
LIFECYCLE_STATES = """
select coalesce(jsonb_agg(jsonb_build_object(
    'code', s.code, 'label', s.label, 'is_operational', s.is_operational, 'is_obsolete', s.is_obsolete)
    order by s.sort_order), '[]'::jsonb)
from cmdb.lifecycle_state s
"""

# The relationships a CI of this class may have, read from its side: each rule whose source (outgoing) or target
# (incoming) class is this class or an ancestor. A symmetric type between one class and itself is listed once. Each
# rule gives the attributes of its type (ADR 0025), for the form that adds a relationship. Null when the class does
# not exist.
CLASS_RELATIONSHIP_RULES = """
with cls as (select id, path from cmdb.ci_class where code = %(class)s::text),
allowed as (
    select r.rel_type_id, 'outgoing' as direction, r.target_class_id as other_class_id, r.max_targets
    from cmdb.rel_rule r join cmdb.ci_class s on s.id = r.source_class_id, cls
    where s.path @> cls.path
    union all
    select r.rel_type_id, 'incoming', r.source_class_id, null::int
    from cmdb.rel_rule r join cmdb.ci_class g on g.id = r.target_class_id
                         join cmdb.rel_type t on t.id = r.rel_type_id, cls
    where g.path @> cls.path and not (t.is_symmetric and r.source_class_id = r.target_class_id))
select case when exists (select 1 from cls) then
    (select coalesce(jsonb_agg(jsonb_build_object(
        'rel_type', t.code, 'direction', a.direction,
        'label', case a.direction when 'outgoing' then t.forward_label else t.reverse_label end,
        'other_class', o.code, 'other_class_label', o.label, 'max_targets', a.max_targets,
        'attributes', cmdb.rel_attributes(t.id))
        order by t.code, a.direction desc, o.label), '[]'::jsonb)
     from allowed a
     join cmdb.rel_type t on t.id = a.rel_type_id
     join cmdb.ci_class o on o.id = a.other_class_id)
end
"""

# CSV import (migration 0008): the functions check every row set-based and write only when `apply` and no row has an
# error. They return the outcome of each row.
IMPORT_CIS = "select cmdb.import_cis(%(rows)s, %(apply)s, %(decimal_comma)s)"
IMPORT_RELATIONSHIPS = "select cmdb.import_relationships(%(rows)s, %(apply)s, %(decimal_comma)s)"

# Rights (migration 0011): the matrix, a change of it (admin only, checked in the database; refused when the rights
# changed since `version`), its history, and the actions a caller's roles allow per class (null roles: sign-in off,
# everything).
RIGHTS = "select rights.rights_matrix()"
SET_RIGHTS = "select rights.set_rights(%(rules)s, %(version)s)"
RIGHTS_HISTORY = "select rights.rights_history(%(limit)s)"
RIGHTS_OF = "select rights.rights_of(%(roles)s::text[])"

# --- Access by organization (migration 0015, ADR 0017) ----------------------------------------------------------------

# A grant with the names of its grantee and organization, read through what the party module publishes (ADR 0003).
# `g` is the grant row, `p` the grantee (party.grantee_info, left join) and `o` the organization (left join).
_GRANT_COLUMNS = """
    jsonb_build_object(
        'id', g.id, 'level', g.level, 'row_version', g.row_version, 'created_at', g.created_at,
        'updated_at', g.updated_at, 'subject', g.subject,
        'grantee', jsonb_build_object(
            'kind', case when g.subject is not null then 'machine' else coalesce(p.kind, 'person') end,
            'id', g.party_id, 'name', coalesce(p.name, g.subject, 'unknown'),
            'active', coalesce(p.active, g.subject is not null)),
        'organization', jsonb_build_object('id', g.org_id, 'name', coalesce(o.name, 'unknown organization'),
                                           'active', coalesce(o.active, false)))
"""
_GRANT_JOINS = """
    left join party.grantee_info p on p.id = g.party_id
    left join party.organization_info o on o.id = g.org_id
"""

# Every grant, by grantee then organization; `party` and `organization` keep the grants of one of them.
LIST_GRANTS = f"""
select coalesce(jsonb_agg({_GRANT_COLUMNS}
                order by lower(coalesce(p.name, g.subject)), g.party_id, g.subject, lower(o.name), g.org_id),
                '[]'::jsonb)
from rights.org_grant g {_GRANT_JOINS}
where (%(party)s::uuid is null or g.party_id = %(party)s::uuid)
  and (%(organization)s::uuid is null or g.org_id = %(organization)s::uuid)
"""  # noqa: S608 (constant fragments only, no values)

# A new grant. The triggers check the administrator, the grantee and the organization; a second grant of one grantee
# on one organization is a duplicate (409).
CREATE_GRANT = f"""
with g as (
    insert into rights.org_grant (party_id, subject, org_id, level)
    values (%(party)s, %(subject)s, %(organization)s, %(level)s)
    returning *)
select {_GRANT_COLUMNS} from g {_GRANT_JOINS}
"""  # noqa: S608

# A new level. Null when no grant has this id; `{"conflict": true}` when it changed since `row_version`.
UPDATE_GRANT = f"""
with g as (
    update rights.org_grant set level = %(level)s
    where id = %(id)s and (%(row_version)s::int is null or row_version = %(row_version)s::int)
    returning *)
select coalesce(
    (select {_GRANT_COLUMNS} from g {_GRANT_JOINS}),
    case when exists (select 1 from rights.org_grant where id = %(id)s) then jsonb_build_object('conflict', true) end)
"""  # noqa: S608

DELETE_GRANT = "delete from rights.org_grant where id = %(id)s returning id"

GRANT_HISTORY = "select rights.access_history(%(limit)s)"
WRITE_SCOPE = "select jsonb_build_object('checked', rights.scope_checked())"
SET_WRITE_SCOPE = "select rights.set_write_scope_checked(%(checked)s)"
# Read isolation (migration 0016): the switch and its change (administrators only, checked in the database).
READ_SCOPE = "select jsonb_build_object('checked', rights.read_scope_checked())"
SET_READ_SCOPE = "select rights.set_read_scope_checked(%(checked)s)"
MY_ORGANIZATIONS = "select rights.my_organizations(%(roles)s::text[], %(subject)s)"


# --- Changing the metamodel (migration 0019, ADR 0020) ----------------------------------------------------------------
# Each statement calls one function of migration 0019. The functions check that the caller is an administrator
# (CMD03), check the input (CMD01) and return the changed item as JSON, or null when the item in the path does not
# exist. Triggers on the metamodel tables keep the items valid and write the history.

METAMODEL = "select cmdb.metamodel()"
METAMODEL_HISTORY = "select cmdb.metamodel_history(%(limit)s)"
CREATE_CLASS = """
select cmdb.metamodel_create_class(%(code)s, %(label)s, %(parent)s, %(description)s, %(is_abstract)s)
"""
UPDATE_CLASS = "select cmdb.metamodel_update_class(%(code)s, %(changes)s)"
DELETE_CLASS = "select cmdb.metamodel_delete_class(%(code)s)"
CREATE_ATTRIBUTE = "select cmdb.metamodel_create_attribute(%(class)s, %(attr)s)"
UPDATE_ATTRIBUTE = "select cmdb.metamodel_update_attribute(%(class)s, %(code)s, %(changes)s)"
CREATE_REL_TYPE = "select cmdb.metamodel_create_rel_type(%(rel_type)s)"
UPDATE_REL_TYPE = "select cmdb.metamodel_update_rel_type(%(code)s, %(changes)s)"
CREATE_REL_ATTRIBUTE = "select cmdb.metamodel_create_rel_attribute(%(rel_type)s, %(attr)s)"
UPDATE_REL_ATTRIBUTE = "select cmdb.metamodel_update_rel_attribute(%(rel_type)s, %(code)s, %(changes)s)"
CREATE_REL_RULE = "select cmdb.metamodel_create_rel_rule(%(rule)s)"
UPDATE_REL_RULE = "select cmdb.metamodel_update_rel_rule(%(rel_type)s, %(source)s, %(target)s, %(changes)s)"
DELETE_REL_RULE = "select cmdb.metamodel_delete_rel_rule(%(rel_type)s, %(source)s, %(target)s)"


# --- Lookup lists, product models and end of life (migration 0020, ADR 0021) -----------------------------------------
# Lists, values, manufacturers, product models and rules are data of no organization: every role reads them. Triggers
# check who changes them (CMD03: administrators for lists and rules, administrators and importers for manufacturers and
# product models), check the values (CMD01) and write their history.

# A list `l` with its values (by sort order) and the attributes of classes and of relationship types (ADR 0025) that
# take their values from it.
_LOOKUP_LIST = """
    jsonb_build_object(
        'code', l.code, 'label', l.label, 'description', l.description,
        'values', (select coalesce(jsonb_agg(jsonb_build_object('code', v.code, 'label', v.label, 'active', v.active,
                                                                'sort_order', v.sort_order)
                                             order by v.sort_order, v.label, v.code), '[]'::jsonb)
                   from catalog.lookup_value v where v.list_id = l.id),
        'attributes', (select coalesce(jsonb_agg(jsonb_build_object('class', k.code, 'code', a.code, 'label', a.label)
                                                 order by k.code, a.code), '[]'::jsonb)
                       from cmdb.attr_def a join cmdb.ci_class k on k.id = a.class_id where a.lookup_list_id = l.id),
        'rel_attributes', (select coalesce(jsonb_agg(jsonb_build_object('rel_type', t.code, 'code', d.code,
                                                                         'label', d.label)
                                                     order by t.code, d.code), '[]'::jsonb)
                           from cmdb.rel_attr_def d join cmdb.rel_type t on t.id = d.rel_type_id
                           where d.lookup_list_id = l.id))
"""
LOOKUP_LISTS = f"""
select coalesce(jsonb_agg({_LOOKUP_LIST} order by lower(l.label), l.code), '[]'::jsonb) from catalog.lookup_list l
"""  # noqa: S608
CREATE_LOOKUP_LIST = f"""
with l as (
    insert into catalog.lookup_list (code, label, description)
    values (%(code)s, %(label)s, nullif(btrim(%(description)s::text), ''))
    returning *)
select {_LOOKUP_LIST} from l
"""  # noqa: S608
# Only the keys present in `changes` change. Null when the list does not exist.
UPDATE_LOOKUP_LIST = f"""
with l as (
    update catalog.lookup_list set
        label = case when %(changes)s::jsonb ? 'label' then %(changes)s::jsonb ->> 'label' else label end,
        description = case when %(changes)s::jsonb ? 'description'
                           then nullif(btrim(%(changes)s::jsonb ->> 'description'), '') else description end
    where code = %(code)s
    returning *)
select {_LOOKUP_LIST} from l
"""  # noqa: S608
DELETE_LOOKUP_LIST = "delete from catalog.lookup_list where code = %(code)s returning code"
_LOOKUP_VALUE = """
    jsonb_build_object('list', l.code, 'code', v.code, 'label', v.label, 'active', v.active, 'sort_order', v.sort_order)
"""
# Null when the list does not exist.
CREATE_LOOKUP_VALUE = f"""
with v as (
    insert into catalog.lookup_value (list_id, code, label, active, sort_order)
    select l.id, %(value)s, %(label)s, coalesce(%(active)s::boolean, true), coalesce(%(sort_order)s::int, 100)
    from catalog.lookup_list l where l.code = %(code)s
    returning *)
select {_LOOKUP_VALUE} from v join catalog.lookup_list l on l.id = v.list_id
"""  # noqa: S608
# Only the keys present in `changes` change. Null when the list or the value does not exist.
UPDATE_LOOKUP_VALUE = f"""
with v as (
    update catalog.lookup_value v set
        label = case when %(changes)s::jsonb ? 'label' then %(changes)s::jsonb ->> 'label' else v.label end,
        active = coalesce((%(changes)s::jsonb ->> 'active')::boolean, v.active),
        sort_order = coalesce((%(changes)s::jsonb ->> 'sort_order')::int, v.sort_order)
    from catalog.lookup_list l
    where l.id = v.list_id and l.code = %(code)s and v.code = %(value)s
    returning v.*)
select {_LOOKUP_VALUE} from v join catalog.lookup_list l on l.id = v.list_id
"""  # noqa: S608

# A manufacturer `f` with its number of product models.
_MANUFACTURER = """
    jsonb_build_object('id', f.id, 'name', f.name, 'notes', f.notes, 'row_version', f.row_version,
                       'models', (select count(*) from catalog.product_model m where m.manufacturer_id = f.id))
"""
LIST_MANUFACTURERS = f"""
select coalesce(jsonb_agg({_MANUFACTURER} order by lower(f.name), f.id), '[]'::jsonb) from catalog.manufacturer f
"""  # noqa: S608
CREATE_MANUFACTURER = f"""
with f as (
    insert into catalog.manufacturer (name, notes) values (%(name)s, nullif(btrim(%(notes)s::text), '')) returning *)
select {_MANUFACTURER} from f
"""  # noqa: S608
# Null when no manufacturer has this id; `{"conflict": true}` when it changed since `row_version`.
UPDATE_MANUFACTURER = f"""
with f as (
    update catalog.manufacturer set
        name = case when %(changes)s::jsonb ? 'name' then %(changes)s::jsonb ->> 'name' else name end,
        notes = case when %(changes)s::jsonb ? 'notes' then nullif(btrim(%(changes)s::jsonb ->> 'notes'), '')
                     else notes end
    where id = %(id)s and (%(row_version)s::int is null or row_version = %(row_version)s::int)
    returning *)
select coalesce(
    (select {_MANUFACTURER} from f),
    case when exists (select 1 from catalog.manufacturer where id = %(id)s)
         then jsonb_build_object('conflict', true) end)
"""  # noqa: S608
DELETE_MANUFACTURER = "select cmdb.catalog_delete('manufacturer', %(id)s)"

# A product model `m` of manufacturer `f`, with its status and the number of live CIs that use it (as product model or
# operating system) that the caller may read.
_PRODUCT_MODEL = """
    jsonb_build_object(
        'id', m.id, 'manufacturer', jsonb_build_object('id', f.id, 'name', f.name), 'name', m.name,
        'version', m.version, 'kind', m.kind, 'end_of_sale', m.end_of_sale, 'end_of_support', m.end_of_support,
        'end_of_extended_support', m.end_of_extended_support, 'notes', m.notes,
        'eol_status', cmdb.eol_status(m.end_of_support), 'row_version', m.row_version,
        'created_at', m.created_at, 'updated_at', m.updated_at,
        'items', (select count(*) from cmdb.ci c
                  where (c.product_model_id = m.id or c.os_model_id = m.id) and c.deleted_at is null))
"""
# Every product model, by manufacturer, name and version. Optional filters: `q` (part of the manufacturer, the name or
# the version, case ignored), `kind`, `manufacturer` (an id), `ids` (a list of ids), `eol` (a list of statuses).
LIST_PRODUCT_MODELS = f"""
select coalesce(jsonb_agg({_PRODUCT_MODEL} order by lower(f.name), lower(m.name), lower(m.version), m.id), '[]'::jsonb)
from catalog.product_model m join catalog.manufacturer f on f.id = m.manufacturer_id
where (%(q)s::text is null or strpos(lower(concat_ws(' ', f.name, m.name, m.version)), lower(%(q)s::text)) > 0)
  and (%(kind)s::text is null or m.kind = %(kind)s::text)
  and (%(manufacturer)s::uuid is null or m.manufacturer_id = %(manufacturer)s::uuid)
  and (%(ids)s::uuid[] is null or m.id = any (%(ids)s::uuid[]))
  and (%(eol)s::text[] is null or cmdb.eol_status(m.end_of_support) = any (%(eol)s::text[]))
"""  # noqa: S608
# Null when the manufacturer does not exist.
CREATE_PRODUCT_MODEL = f"""
with m as (
    insert into catalog.product_model (manufacturer_id, name, version, kind, end_of_sale, end_of_support,
                                    end_of_extended_support, notes)
    select f.id, %(name)s, coalesce(%(version)s::text, ''), %(kind)s, %(end_of_sale)s::date, %(end_of_support)s::date,
           %(end_of_extended_support)s::date, nullif(btrim(%(notes)s::text), '')
    from catalog.manufacturer f where f.id = %(manufacturer_id)s::uuid
    returning *)
select {_PRODUCT_MODEL} from m join catalog.manufacturer f on f.id = m.manufacturer_id
"""  # noqa: S608
# Only the keys present in `changes` change (null clears a date or the notes). Null when no model has this id;
# `{"conflict": true}` when it changed since `row_version`.
UPDATE_PRODUCT_MODEL = f"""
with m as (
    update catalog.product_model set
        manufacturer_id = case when %(changes)s::jsonb ? 'manufacturer_id'
                               then (%(changes)s::jsonb ->> 'manufacturer_id')::uuid else manufacturer_id end,
        name = case when %(changes)s::jsonb ? 'name' then %(changes)s::jsonb ->> 'name' else name end,
        version = case when %(changes)s::jsonb ? 'version' then coalesce(%(changes)s::jsonb ->> 'version', '')
                       else version end,
        end_of_sale = case when %(changes)s::jsonb ? 'end_of_sale'
                           then (%(changes)s::jsonb ->> 'end_of_sale')::date else end_of_sale end,
        end_of_support = case when %(changes)s::jsonb ? 'end_of_support'
                              then (%(changes)s::jsonb ->> 'end_of_support')::date else end_of_support end,
        end_of_extended_support = case when %(changes)s::jsonb ? 'end_of_extended_support'
                                       then (%(changes)s::jsonb ->> 'end_of_extended_support')::date
                                       else end_of_extended_support end,
        notes = case when %(changes)s::jsonb ? 'notes' then nullif(btrim(%(changes)s::jsonb ->> 'notes'), '')
                     else notes end
    where id = %(id)s and (%(row_version)s::int is null or row_version = %(row_version)s::int)
    returning *)
select coalesce(
    (select {_PRODUCT_MODEL} from m join catalog.manufacturer f on f.id = m.manufacturer_id),
    case when exists (select 1 from catalog.product_model where id = %(id)s)
         then jsonb_build_object('conflict', true) end)
"""  # noqa: S608
DELETE_PRODUCT_MODEL = "select cmdb.catalog_delete('product_model', %(id)s)"

# The rules: which kinds of model the CIs of a class (and of its subclasses) may point to, in each field.
_MODEL_RULE = "jsonb_build_object('class', k.code, 'class_label', k.label, 'field', r.field, 'kind', r.kind)"
LIST_MODEL_RULES = f"""
select coalesce(jsonb_agg({_MODEL_RULE} order by k.path, r.field, r.kind), '[]'::jsonb)
from catalog.class_model_rule r join cmdb.ci_class k on k.id = r.class_id
"""  # noqa: S608
# Null when the class does not exist.
CREATE_MODEL_RULE = f"""
with r as (
    insert into catalog.class_model_rule (class_id, field, kind)
    select k.id, %(field)s, %(kind)s from cmdb.ci_class k where k.code = %(class)s
    returning *)
select {_MODEL_RULE} from r join cmdb.ci_class k on k.id = r.class_id
"""  # noqa: S608
DELETE_MODEL_RULE = """
delete from catalog.class_model_rule r using cmdb.ci_class k
where k.id = r.class_id and k.code = %(class)s and r.field = %(field)s and r.kind = %(kind)s
returning r.kind
"""
# The kinds of model the CIs of a class may point to, in each field (inherited rules included). Null when the class
# does not exist.
CLASS_MODEL_KINDS = """
select jsonb_build_object('product_model', to_jsonb(cmdb.model_kinds(k.id, 'product_model')),
                          'os_model', to_jsonb(cmdb.model_kinds(k.id, 'os_model')))
from cmdb.ci_class k where k.code = %(class)s
"""

CATALOG_HISTORY = "select cmdb.catalog_history_list(%(limit)s)"

# The live CIs whose end of support (the earliest of their product model and operating system) is passed or comes
# within `within_days` days, earliest first, without the obsolete ones (Retired and Disposed: is_obsolete of the
# lifecycle state, migration 0031). One page and the total count. The status of each item uses the window of the
# item page (180 days): `within_days` only chooses the items listed. It starts from the few models with such a date
# (product_model_end_of_support) and reaches their CIs through the indexes ci_product_model and ci_os_model. As the
# caller: row level security keeps the CIs of the caller's read scope.
END_OF_SUPPORT = """
with due as materialized (
    select m.id from catalog.product_model m
    where m.end_of_support < current_date + %(within_days)s::int),
due_ci as (
    select c.id from cmdb.ci c join due d on d.id = c.product_model_id
    union
    select c.id from cmdb.ci c join due d on d.id = c.os_model_id),
hit as materialized (
    select c.id, c.name, c.class_id, c.lifecycle, c.org_id, c.criticality, c.product_model_id, c.os_model_id,
           cmdb.ci_end_of_support(c.product_model_id, c.os_model_id) as end_of_support
    from cmdb.ci c
    where c.id in (select id from due_ci) and c.deleted_at is null
      and c.lifecycle not in (select s.code from cmdb.lifecycle_state s where s.is_obsolete)),
page as (
    select h.*, k.code as class_code, o.name as org_name
    from hit h join cmdb.ci_class k on k.id = h.class_id
    left join party.organization_info o on o.id = h.org_id
    order by h.end_of_support, lower(h.name), h.id limit %(limit)s offset %(offset)s)
select jsonb_build_object(
    'within_days', %(within_days)s::int, 'total', (select count(*) from hit), 'limit', %(limit)s::int,
    'offset', %(offset)s::int,
    'items', (select coalesce(jsonb_agg(jsonb_build_object(
        'ci', jsonb_build_object('id', p.id, 'name', p.name, 'class', p.class_code),
        'lifecycle', p.lifecycle, 'criticality', p.criticality,
        'organization_id', p.org_id, 'organization_name', p.org_name,
        'end_of_support', p.end_of_support, 'eol_status', cmdb.eol_status(p.end_of_support),
        'product_model', cmdb.product_model_ref(p.product_model_id),
        'os_model', cmdb.product_model_ref(p.os_model_id))
        order by p.end_of_support, lower(p.name), p.id), '[]'::jsonb) from page p))
"""


# --- Identifiers, uniqueness rules and duplicates (migration 0022, ADR 0024) ------------------------------------------

IDENTIFIER_KINDS = """
select coalesce(jsonb_agg(jsonb_build_object('code', k.code, 'label', k.label, 'normalize', k.normalize,
                                             'description', k.description) order by k.sort_order, k.code), '[]'::jsonb)
from cmdb.identifier_kind k
"""

# Null when the CI does not exist or the caller may not read it (read isolation): the API answers 404.
CI_IDENTIFIERS = """
select case when exists (select 1 from cmdb.ci where id = %(ci)s) then cmdb.ci_identifier_list(%(ci)s) end
"""

# Null when the CI does not exist or the caller may not read it (cmdb.ci_identifier_add and cmdb.ci_identifier_remove,
# migration 0022: they lock cmdb.ci before cmdb.ci_identifier, as every other writer of identifiers). The triggers
# check the rights, the value and the uniqueness rules.
ADD_IDENTIFIER = "select cmdb.ci_identifier_add(%(ci)s, %(kind)s, %(value)s, %(source)s)"
REMOVE_IDENTIFIER = "select cmdb.ci_identifier_remove(%(ci)s, %(id)s)"

UNIQUENESS_RULES = """
select coalesce(jsonb_agg(cmdb.uniqueness_rule_json(r) order by k.label, r.id), '[]'::jsonb)
from cmdb.uniqueness_rule r join cmdb.ci_class k on k.id = r.class_id
"""
CREATE_UNIQUENESS_RULE = """
select cmdb.uniqueness_rule_create(%(class)s::text, %(identifier_kind)s::text, %(attribute)s::text, %(scope)s::text)
"""
DELETE_UNIQUENESS_RULE = "delete from cmdb.uniqueness_rule where id = %(id)s returning id"
UNIQUENESS_RULE_HISTORY = "select cmdb.uniqueness_rule_history_list(%(limit)s)"

# Pairs of live CIs that may be the same thing, with the reasons, as the caller: row level security keeps the CIs of
# the read scope, so a pair is shown only when both items are readable. Reasons:
# - `identifier`: they share a normalized identifier (index ci_identifier_value). Each CI of a group is paired with the
#   first of the group (the oldest), so a value 100 items share gives 99 pairs, not 4,950.
# An identifier makes a pair only between items of one family (the class just below the root: a server and a virtual
#   machine are both `host`; a container platform and a namespace are not), and a source that gives one value to 3 items
#   or more says nothing about which are the same (simulated hosts, a placeholder serial): those holders are left out.
# - `same_name`: same class, same name once case, spaces and punctuation are left out (`web-01`, `WEB01`). As for an
#   identifier, each CI is paired with the oldest of its group: 2,000 laptops named "Laptop" give 1,999 pairs.
# - `similar_name`: same class, same digits, and a trigram similarity of the names of at least 0.8 (pg_trgm), for
#   typos. The digits must match, so numbered names (`srv-0001`, `srv-0002`) are not pairs.
# The cost of the names stays near linear. A group of names (same class and digits) of at most 50 items compares each
# pair. A larger one (many names without digits, such as "portal") first keeps the candidate pairs with a prefix
# filter: the similarity is (shared trigrams) / (all trigrams of both) (show_trgm), so two names at 0.8 or more share at
# least one of the n - ceil(0.8 n) + 1 rarest trigrams of each (n: its number of trigrams; rarest within the group).
# Only those candidates are compared. The trigram index of migration 0006 does not help here: its operator `%` is not
# leakproof, so row level security keeps it from the index for a scoped caller, and one index lookup per name was
# slower than this. Every step is a hash join or a sort, as the caller (no SECURITY DEFINER).
# In a pair, `a` is the older item (created first; then the lower id), so both reasons of one pair meet in one row.
# `class` (with its subclasses) limits both items; null when that class does not exist. One page, the pairs with a
# shared identifier first, and the total (pairs is computed once). The documents of the items of the page are one
# jsonb object by id: a join there made the planner expect a million rows and compile the query (JIT, 100 ms).
# Items in an obsolete lifecycle state (migration 0031, ADR 0027) are left out, unless asked for (`duplicates_sql`).
_DUPLICATE_PAIRS = """
cls as (select path from cmdb.ci_class where code = %(class)s::text),
live as materialized (
    select c.id, c.class_id, c.name, c.org_id, c.lifecycle, c.created_at, subpath(kc.path, 0, 2) as family
    from cmdb.ci c join cmdb.ci_class kc on kc.id = c.class_id
    where c.deleted_at is null{obsolete}
      and (%(class)s::text is null
           or c.class_id in (select k.id from cmdb.ci_class k, cls where k.path <@ cls.path))),
shared as (
    select h.kind, h.normalized, array_agg(h.ci_id order by h.created_at, h.id) as ids
    from (select i.kind, i.normalized, i.ci_id, l.id, l.created_at, l.family, i.source,
                 count(*) over (partition by i.kind, i.normalized, i.source) as by_source
          from cmdb.ci_identifier i join live l on l.id = i.ci_id) h
    where h.source is null or h.by_source < 3
    group by h.kind, h.normalized, h.family
    having count(*) > 1),
by_identifier as (
    select s.ids[1] as a, b.id as b,
           jsonb_build_object('reason', 'identifier', 'kind', s.kind, 'value', s.normalized) as reason
    from shared s cross join lateral unnest(s.ids[2:]) as b(id)),
named as materialized (
    select n.*, count(*) over (partition by n.class_id, n.digits) as group_size
    from (select l.id, l.class_id, l.created_at, lower(l.name) as lname,
                 lower(regexp_replace(l.name, '[^[:alnum:]]', '', 'g')) as tight,
                 regexp_replace(l.name, '[^0-9]', '', 'g') as digits
          from live l) n),
same_name as (
    select n.id, first_value(n.id) over (partition by n.class_id, n.tight order by n.created_at, n.id) as first
    from named n
    where n.tight <> ''),
grams as materialized (
    select n.id, n.class_id, n.digits, n.created_at, g.gram
    from named n cross join lateral unnest(show_trgm(n.lname)::text[] collate "C") as g(gram)
    where n.group_size > 50),
prefix as (
    select r.id, r.class_id, r.digits, r.created_at, r.gram
    from (select g.*, row_number() over (partition by g.id order by f.n, g.gram) as pos,
                 count(*) over (partition by g.id) as size
          from grams g
          join (select class_id, digits, gram, count(*) as n from grams group by class_id, digits, gram) f
            on f.class_id = g.class_id and f.digits = g.digits and f.gram = g.gram) r
    where r.pos <= r.size - ceil(0.8 * r.size) + 1),
candidates as (
    select a.id as a, b.id as b
    from named a
    join named b on b.class_id = a.class_id and b.digits = a.digits and (b.created_at, b.id) > (a.created_at, a.id)
    where a.group_size <= 50 and b.group_size <= 50
    union
    select x.a, y.b
    from (select array_agg(p.id order by p.created_at, p.id) as ids
          from prefix p group by p.class_id, p.digits, p.gram having count(*) > 1) s
    cross join lateral unnest(s.ids) with ordinality as x(a, i)
    cross join lateral unnest(s.ids) with ordinality as y(b, j)
    where x.i < y.j),
by_name as (
    select s.first as a, s.id as b, jsonb_build_object('reason', 'same_name') as reason
    from same_name s where s.id <> s.first
    union all
    select a.id, b.id, jsonb_build_object('reason', 'similar_name',
                                          'similarity', round(similarity(a.lname, b.lname)::numeric, 2))
    from candidates s
    join named a on a.id = s.a
    join named b on b.id = s.b
    where (b.created_at, b.id) > (a.created_at, a.id) and a.tight <> b.tight
      and similarity(a.lname, b.lname) >= 0.8),
pairs as materialized (
    select p.a, p.b, jsonb_agg(p.reason order by p.reason ->> 'reason', p.reason ->> 'kind') as reasons,
           bool_or(p.reason ->> 'reason' = 'identifier') as by_id
    from (select * from by_identifier union all select * from by_name) p
    group by p.a, p.b)"""
_DUPLICATES = f"""with{_DUPLICATE_PAIRS},
page as (
    select p.a, p.b, p.reasons, p.by_id, a.name as a_name
    from pairs p join live a on a.id = p.a
    order by p.by_id desc, lower(a.name), p.a, p.b
    limit %(limit)s offset %(offset)s),
item as (
    select jsonb_object_agg(l.id, jsonb_build_object(
               'id', l.id, 'name', l.name, 'class', k.code, 'class_label', k.label, 'lifecycle', l.lifecycle,
               'organization_id', l.org_id, 'organization_name', o.name)) as docs
    from (select a as id from page union select b from page) p
    join live l on l.id = p.id
    join cmdb.ci_class k on k.id = l.class_id
    left join party.organization_info o on o.id = l.org_id)
select case when %(class)s::text is null or exists (select 1 from cls) then jsonb_build_object(
    'total', (select count(*) from pairs), 'limit', %(limit)s::int, 'offset', %(offset)s::int,
    'pairs', (select coalesce(jsonb_agg(jsonb_build_object(
                  'a', i.docs -> p.a::text, 'b', i.docs -> p.b::text, 'reasons', p.reasons)
                  order by p.by_id desc, lower(p.a_name), p.a, p.b), '[]'::jsonb)
              from page p, item i)) end
"""  # noqa: S608 (constant fragments only)


@cache
def duplicates_sql(*, include_obsolete: bool = False) -> str:
    """The duplicates report, with or without the obsolete items: a constant fragment, values stay parameters."""
    return _DUPLICATES.replace("{obsolete}", "" if include_obsolete else _NOT_OBSOLETE)


DUPLICATES = duplicates_sql()

# The number of pairs of the duplicates report with its defaults (every class, no obsolete item), as a scalar subquery
# for the statement of another module (the "To do" counts of Home, UX plan step U15): the same pairs, so the same number
# as the page. It needs the parameter `class` (null). Read as the caller, like the report.
DUPLICATE_COUNT = (
    "(with" + _DUPLICATE_PAIRS.replace("{obsolete}", _NOT_OBSOLETE) + "\n select count(*) from pairs)"  # noqa: S608
)


# --- Lifecycle transitions and deleted items (migration 0031, ADR 0027) ----------------------------------------------

LIFECYCLE_TRANSITIONS = "select cmdb.lifecycle_transitions()"
# Null when the class does not exist (404).
CLASS_LIFECYCLE_TRANSITIONS = "select cmdb.lifecycle_transitions_of(%(class)s)"
# Administrators only (CMD03); null when the class does not exist (404).
SET_LIFECYCLE_TRANSITIONS = "select cmdb.lifecycle_transitions_set(%(class)s, %(transitions)s)"

# Null when the CI does not exist or the caller may not read it (404); `{"restored": false}` when it is not deleted.
RESTORE_CI = "select cmdb.restore_ci(%(id)s)"
# Null when the relationship does not exist or the caller may not read both ends (404); `{"restored": false}` when it
# is not deleted; `{"restored": true}` once it is live again (then read it with GET_REL in the same transaction).
RESTORE_REL = "select cmdb.restore_rel(%(id)s)"

# One page of deleted CIs, the latest deleted first (index ci_deleted), and the total count, as the caller: row level
# security keeps the CIs of the read scope. `q` and `class` filter as in the list of CIs; null when that class does not
# exist. Who deleted each one and why come from the version that deleted it (its latest: a deleted CI does not change),
# when the caller may read that version.
DELETED_CIS = """
with cls as (select path from cmdb.ci_class where code = %(class)s::text),
hit as (
    select c.id, c.name, c.class_id, c.lifecycle, c.org_id, c.deleted_at, c.row_version
    from cmdb.ci c
    where c.deleted_at is not null
      and (%(q)s::text is null
           or lower(c.name) like '%%' || replace(replace(replace(lower(%(q)s::text), '\\', '\\\\'), '%%', '\\%%'),
                                                  '_', '\\_') || '%%')
      and (%(class)s::text is null or c.class_id in (
               select k.id from cmdb.ci_class k, cls where k.path <@ cls.path))),
page as (
    select h.*, k.code as class_code, o.name as org_name, cs.actor, cs.reason
    from hit h join cmdb.ci_class k on k.id = h.class_id
    left join party.organization_info o on o.id = h.org_id
    left join cmdb.ci_history v on v.ci_id = h.id and v.row_version = h.row_version
    left join cmdb.change_set cs on cs.id = v.change_set_id
    order by h.deleted_at desc, h.id limit %(limit)s offset %(offset)s)
select case
    when %(class)s::text is not null and not exists (select 1 from cls) then null
    else jsonb_build_object(
        'total', (select count(*) from hit), 'limit', %(limit)s::int, 'offset', %(offset)s::int,
        'items', (select coalesce(jsonb_agg(jsonb_build_object(
            'id', p.id, 'class', p.class_code, 'name', p.name, 'lifecycle', p.lifecycle,
            'organization_id', p.org_id, 'organization_name', p.org_name, 'deleted_at', p.deleted_at,
            'deleted_by', p.actor, 'reason', p.reason)
            order by p.deleted_at desc, p.id), '[]'::jsonb) from page p))
end
"""


# The filter engine (migration 0056, ADR 0052): the database checks the query against the metamodel, builds one
# statement and runs it as the caller. The query is one JSON parameter; no part of it becomes SQL text in Python.
SEARCH_CIS = "select cmdb.search_json(%(query)s, %(limit)s, %(offset)s)"
CHECK_QUERY = "select cmdb.filter_check(%(query)s)"
QUERY_SQL = "select cmdb.filter_sql(%(query)s, 'page')"
# The fields a query on a class may use; null (404) when the class does not exist.
FILTER_FIELDS = "select cmdb.filter_fields(%(class)s)"
# The rows of a query for an export (migration 0059, ADR 0054): the header first, then one JSON array of texts per
# item. Read through a server-side cursor in blocks by `Session.stream`, so the API never holds the whole result.
SEARCH_ROWS = "select r from cmdb.search_rows(%(query)s, %(max)s) r"
