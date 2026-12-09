"""SQL access of the CMDB module: one statement per operation, rows come back as JSON documents.

All logic lives in the database (`cmdb` schema, migrations 0002 and 0003). This file opens a connection,
runs one statement inside the change set of the request, and maps database errors to HTTP statuses.
"""

import logging
import time
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass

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


BEGIN_CHANGE = """
select cmdb.begin_change(%(actor)s, %(reason)s, %(request)s, %(ticket)s, %(origin)s, %(subject)s, %(roles)s::text[])
"""
# The roles and the write scope of the caller (migration 0015), for a statement that checks rights but writes nothing.
SET_CALLER = "select rights.set_caller(%(roles)s::text[], %(subject)s)"


@asynccontextmanager
async def session(
    request: Request,
    change: Change | None = None,
    *,
    roles: tuple[str, ...] | None = None,
    subject: str | None = None,
) -> AsyncIterator[Session]:
    """A transaction on a pooled connection; with `change`, its change set is opened first.

    The change set also tells the database the caller's roles (`change.roles`) and subject, so its triggers check the
    rights and the write scope of every write. Without a change, `roles` and `subject` do the same for a statement
    that checks rights but writes nothing (a CSV check). With neither, and sign-in on, the roles and subject of the
    signed-in caller are used: every request of a signed-in caller resolves their scope, so read isolation (migration
    0016, ADR 0017) applies to reads too. This first statement is the session's set-up: the request still runs one
    statement of its own.

    Refused rights become 403, database rule violations 422, duplicates and stale rights 409, an unreachable database
    503.
    """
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
                if roles is not None:
                    await s.fetch("set_caller", SET_CALLER, {"roles": list(roles), "subject": subject})
            yield s
        # Committed: the log of API calls records the change set of the call.
        if isinstance(change_set, int):
            request.state.change_set_id = change_set
    except (PoolTimeout, psycopg.Error) as exc:
        if isinstance(exc, psycopg.Error) and exc.sqlstate == _RIGHT_REFUSED:
            raise HTTPException(status.HTTP_403_FORBIDDEN, exc.diag.message_primary) from exc
        if isinstance(exc, psycopg.Error) and exc.sqlstate == _NO_PRIVILEGE and "row-level security" in str(exc):
            # A row outside the caller's scope: the checks before it should have refused it with a clearer message.
            raise HTTPException(status.HTTP_403_FORBIDDEN, "you have no access to this item") from exc
        if isinstance(exc, psycopg.Error) and exc.sqlstate == _RIGHTS_STALE:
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
                       'location_path', {_LOCATION_PATH})
"""

# Without an organization, the database gives the CI the default organization (migration 0014).
CREATE_CI = f"""
with new as (
    insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id, criticality)
    select k.id, %(name)s, coalesce(%(lifecycle)s, 'planned'), %(attrs)s, %(organization)s::uuid, %(criticality)s::text
    from cmdb.ci_class k where k.code = %(class)s
    returning *)
select {CI_COLUMNS} from new c join cmdb.ci_class k on k.id = c.class_id
"""  # noqa: S608 (constant fragments only, no values)

GET_CI = f"""
select {CI_COLUMNS} from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id where c.id = %(id)s
"""  # noqa: S608

# `attrs` is a merge patch: a key set to null is removed. `criticality` changes only when `criticality_set` (null
# removes it). With `row_version`, the CI changes only if it is still at
# that version. Null when the CI does not exist or is deleted; `{"conflict": true}` when its version moved on.
UPDATE_CI = f"""
with upd as (
    update cmdb.ci set
        name = coalesce(%(name)s, name),
        lifecycle = coalesce(%(lifecycle)s, lifecycle),
        org_id = coalesce(%(organization)s::uuid, org_id),
        criticality = case when %(criticality_set)s::boolean then %(criticality)s::text else criticality end,
        attrs = case when %(attrs)s::jsonb is null then attrs
                     else (attrs || %(attrs)s::jsonb)
                          - array(select e.key from jsonb_each(%(attrs)s::jsonb) e where e.value = 'null'::jsonb)
                end
    where id = %(id)s and deleted_at is null
      and (%(row_version)s::int is null or row_version = %(row_version)s::int)
    returning *)
select coalesce(
    (select {CI_COLUMNS} from upd c join cmdb.ci_class k on k.id = c.class_id),
    case when exists (select 1 from cmdb.ci where id = %(id)s and deleted_at is null)
         then jsonb_build_object('conflict', true) end)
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
# Read isolation (migration 0016, ADR 0017): the walk runs on the full graph (`*_full`, as the owner), and this
# statement, as the caller, keeps what the caller may see: impacted CIs of other organizations are only counted
# (`hidden`), and their ids in a path are null. Null (404) when a failing CI does not exist or is hidden.
IMPACT = """
with failing as (select array[]::uuid[] || %(id)s as ids),
walk as materialized (select i.* from cmdb.impacted_by_set_full((select ids from failing), %(max_depth)s) i),
ha as materialized (select h.ci_id, h.outcome, h.reason from cmdb.ha_eval_full((select ids from failing)) h),
shown as (
    select i.ci_id, i.depth, i.severity, i.path, i.via, c.name, k.code
    from walk i join cmdb.ci c on c.id = i.ci_id join cmdb.ci_class k on k.id = c.class_id)
select case when (select count(*) from cmdb.ci, failing where id = any(failing.ids) and deleted_at is null)
                 = (select cardinality(failing.ids) from failing) then
    (select jsonb_build_object(
        'ci_id', (select ids[1] from failing), 'max_depth', %(max_depth)s::int,
        'hidden', (select count(*) from walk) - (select count(*) from shown),
        'impacted', coalesce(jsonb_agg(jsonb_build_object(
            'id', i.ci_id, 'name', i.name, 'class', i.code, 'depth', i.depth, 'severity', i.severity,
            'path', (select jsonb_agg(case when exists (select 1 from cmdb.ci v where v.id = u.id) then to_jsonb(u.id)
                                           else 'null'::jsonb end order by u.n)
                     from unnest(i.path) with ordinality as u(id, n)),
            'via', i.via,
            'outcome', case when i.code in ('application', 'application_instance', 'database_instance',
                                            'business_service')
                            then coalesce(h.outcome, 'unknown') end,
            'reason', case when i.code in ('application', 'application_instance', 'database_instance',
                                           'business_service')
                           then coalesce(h.reason, 'no stored HA data explains this impact') end)
            order by i.depth, i.name, i.ci_id), '[]'::jsonb))
     from shown i
     left join ha h on h.ci_id = i.ci_id)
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

# Versions of the CI and of the relationships touching it, oldest first. Read isolation (migration 0016): the policies
# keep the versions the caller may see (a CI version by its owner when written, a relationship version by its two
# ends). The version that moved the CI in from an organization the caller cannot see shows no old values.
HISTORY = """
select case when exists (select 1 from cmdb.ci where id = %(id)s) then
    (select coalesce(jsonb_agg(v.item order by v.at, v.version), '[]'::jsonb) from (
        select h.valid_from as at, h.row_version as version, jsonb_build_object(
            'kind', 'ci', 'entity_id', h.ci_id, 'version', h.row_version, 'op', h.op, 'at', h.valid_from,
            'rel_type', null, 'diff', d.diff,
            'refs', (select coalesce(jsonb_object_agg(o.id, o.name), '{}'::jsonb)
                     from party.organization_info o
                     where o.id::text in (select jsonb_array_elements_text(d.diff -> 'org_id'))),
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
        where h.ci_id = %(id)s
        union all
        select h.valid_from, h.row_version, jsonb_build_object(
            'kind', 'relationship', 'entity_id', h.rel_id, 'version', h.row_version, 'op', h.op, 'at', h.valid_from,
            'rel_type', (select t.code from cmdb.rel_type t where t.id = (h.snapshot ->> 'rel_type_id')::smallint),
            'diff', h.diff, 'refs', '{}'::jsonb,
            'change_set', jsonb_build_object('id', cs.id, 'actor', cs.actor, 'actor_subject', cs.actor_subject,
                                             'origin', cs.origin, 'reason', cs.reason,
                                             'ticket_ref', cs.ticket_ref, 'request_id', cs.request_id))
        from cmdb.ci_rel_history h join cmdb.change_set cs on cs.id = h.change_set_id
        where h.snapshot ->> 'source_ci_id' = %(id)s::text or h.snapshot ->> 'target_ci_id' = %(id)s::text
    ) v)
end
"""

# One page of live CIs, sorted by name, and the total count, each with its owner organization. `q` is a
# case-insensitive part of the name (served by ci_name_trgm_idx); `class` is a class code and takes its subclasses too.
# The *_BY_CRITICALITY variants also take `criticality`, a list of levels, and keep the CIs with one of them (ADR 0018).
# Null when that class does not exist. LIST_CIS_OF_ORGANIZATION also keeps the CIs of one organization (`organization`),
# and with `subtree` those of its sub-organizations too (served by ci_org_class); `{"unknown": "organization"}` when
# that organization does not exist. The organizations are read through what the party module publishes (ADR 0003).
_LIST_CIS = """
with cls as (select path from cmdb.ci_class where code = %(class)s::text),{orgs}
hit as (
    select c.id, c.name, c.lifecycle, c.created_at, c.updated_at, c.class_id, c.org_id, c.criticality
    from cmdb.ci c
    where c.deleted_at is null{level}
      and (%(q)s::text is null
           or lower(c.name) like '%%' || replace(replace(replace(lower(%(q)s::text), '\\', '\\\\'), '%%', '\\%%'),
                                                  '_', '\\_') || '%%')
      and (%(class)s::text is null or c.class_id in (
               select k.id from cmdb.ci_class k, cls where k.path <@ cls.path)){filter}),
page as (
    select h.*, k.code as class_code, o.name as org_name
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
            'organization_id', p.org_id, 'organization_name', p.org_name, 'criticality', p.criticality)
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
_LEVEL = """
      and c.criticality = any (%(criticality)s::text[])"""
LIST_CIS = _LIST_CIS.format(orgs="", filter="", unknown="", level="")
LIST_CIS_OF_ORGANIZATION = _LIST_CIS.format(orgs=_ORGS, filter=_ORG_FILTER, unknown=_ORG_UNKNOWN, level="")
LIST_CIS_BY_CRITICALITY = _LIST_CIS.format(orgs="", filter="", unknown="", level=_LEVEL)
LIST_CIS_OF_ORGANIZATION_BY_CRITICALITY = _LIST_CIS.format(
    orgs=_ORGS, filter=_ORG_FILTER, unknown=_ORG_UNKNOWN, level=_LEVEL
)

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

# Both directions of a CI's live relationships, with the other CI. `label` reads from this CI's side.
# Null when the CI does not exist.
CI_RELATIONSHIPS = """
select case when exists (select 1 from cmdb.ci where id = %(id)s) then
    (select coalesce(jsonb_agg(jsonb_build_object(
        'id', x.id, 'rel_type', x.code, 'direction', x.direction, 'label', x.label,
        'ci', jsonb_build_object('id', o.id, 'class', k.code, 'name', o.name))
        order by x.code, x.direction, lower(o.name), o.id), '[]'::jsonb)
     from (
        select r.id, t.code, 'outgoing' as direction, t.forward_label as label, r.target_ci_id as other
        from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id
        where r.source_ci_id = %(id)s and r.deleted_at is null
        union all
        select r.id, t.code, 'incoming', t.reverse_label, r.source_ci_id
        from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id
        where r.target_ci_id = %(id)s and r.deleted_at is null) x
     join cmdb.ci o on o.id = x.other and o.deleted_at is null
     join cmdb.ci_class k on k.id = o.class_id)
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
# ancestor define the same code, the deepest definition wins. Null when the class does not exist.
CLASS_ATTRIBUTES = """
with cls as (select id from cmdb.ci_class where code = %(class)s::text),
attr as (
    select distinct on (e.code) e.code, e.label, e.data_type, e.enum_values, e.ref_class_id, e.is_required,
           ad.help_text, nlevel(d.path) as depth
    from cmdb.class_attr_effective e
    join cls on cls.id = e.class_id
    join cmdb.ci_class d on d.id = e.defined_on
    join cmdb.attr_def ad on ad.class_id = e.defined_on and ad.code = e.code
    order by e.code, nlevel(d.path) desc)
select case when exists (select 1 from cls) then
    (select coalesce(jsonb_agg(jsonb_build_object(
        'code', a.code, 'label', a.label, 'data_type', a.data_type, 'enum_values', to_jsonb(a.enum_values),
        'ref_class', rc.code, 'is_required', a.is_required, 'help_text', a.help_text)
        order by a.depth, a.code), '[]'::jsonb)
     from attr a
     left join cmdb.ci_class rc on rc.id = a.ref_class_id)
end
"""

# The lifecycle states, in their natural order.
LIFECYCLE_STATES = """
select coalesce(jsonb_agg(jsonb_build_object(
    'code', s.code, 'label', s.label, 'is_operational', s.is_operational) order by s.sort_order), '[]'::jsonb)
from cmdb.lifecycle_state s
"""

# The relationships a CI of this class may have, read from its side: each rule whose source (outgoing) or target
# (incoming) class is this class or an ancestor. A symmetric type between one class and itself is listed once.
# Null when the class does not exist.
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
        'other_class', o.code, 'other_class_label', o.label, 'max_targets', a.max_targets)
        order by t.code, a.direction desc, o.label), '[]'::jsonb)
     from allowed a
     join cmdb.rel_type t on t.id = a.rel_type_id
     join cmdb.ci_class o on o.id = a.other_class_id)
end
"""

# CSV import (migration 0008): the functions check every row set-based and write only when `apply` and no row has an
# error. They return the outcome of each row.
IMPORT_CIS = "select cmdb.import_cis(%(rows)s, %(apply)s, %(decimal_comma)s)"
IMPORT_RELATIONSHIPS = "select cmdb.import_relationships(%(rows)s, %(apply)s)"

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
CREATE_REL_RULE = "select cmdb.metamodel_create_rel_rule(%(rule)s)"
UPDATE_REL_RULE = "select cmdb.metamodel_update_rel_rule(%(rel_type)s, %(source)s, %(target)s, %(changes)s)"
DELETE_REL_RULE = "select cmdb.metamodel_delete_rel_rule(%(rel_type)s, %(source)s, %(target)s)"
