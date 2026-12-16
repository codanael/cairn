"""Phase 6, step 7: data quality rules and their run (roadmap 6.4, ADR 0058, migration 0061).

- A run adds findings, removes the fixed ones and keeps `since` for the findings that stay.
- A second run with no change writes nothing but the counts of the day (and its own run row).
- A broken rule (a deleted attribute, a hostile stored query) is marked and does not stop the run.
- Unit A sees no finding and no count of unit B, through the API and by SQL as `cairn_scoped`; counts never hold
  items the caller may not read.
- Only an administrator creates, changes, deletes or runs rules (the trigger: CMD03); read-only roles cannot.
- The run is one set-based statement per rule; measured on the large seed.
- The seeded rules are there, on, at severity medium, and run on the demo estate.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import logging
import os
import time
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

import cairn.reporting.jobs  # registers the job kind reporting.quality_run
from cairn import demo
from cairn.config import Settings
from cairn.jobs import store as jobs_store
from cairn.jobs import worker
from cairn.jobs.api import REGISTRY, JobContext
from cairn.telemetry import Telemetry
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import _new_database, assert_no_leak, build, scalar, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "quality rules test"}
NO_CRITICALITY = {
    "code": "application-without-criticality",
    "name": "Application with no criticality",
    "description": "Set the criticality of the application.",
    "category": "ownership",
    "scope": {"v": 1, "class": "application"},
    "test": {"field": "criticality", "op": "is_set", "value": False},
    "test_finds": "errors",
}
SEEDED = {
    "application-without-owner",
    "critical-service-without-support",
    "server-without-location",
    "active-past-end-of-support",
    "not-seen-for-30-days",
    "virtual-machine-without-host",
    # migration 0072
    "api-without-provider",
    "api-with-several-providers",
}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("quality-rules-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "quality")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def rule_of(body: dict[str, object], code: str) -> dict[str, object]:
    items = body["items"] if "items" in body else body["rules"]
    assert isinstance(items, list)
    return next(as_dict(x) for x in items if as_dict(x)["code"] == code)


async def process(url: str) -> int:
    """Run the queued jobs with a worker, as `python -m cairn.jobs.worker` would; return how many ran."""
    telemetry = Telemetry.create(Settings(database_url=url))
    ran = 0
    try:
        async with AsyncConnectionPool(url, min_size=1, max_size=4, open=False) as pool:
            w = worker.Worker(pool, telemetry, REGISTRY, "quality-test-worker")
            while await w.run_once():
                ran += 1
    finally:
        telemetry.shutdown()
    return ran


def run_now(url: str) -> None:
    """Queue a run as "Run now" does (sign-in off: no roles, so allowed) and let a worker run it."""

    async def scenario(api: Api) -> None:
        queued = ok(await api("POST", "/quality-rules/run", headers=ADMIN), 202)
        assert queued["queued_already"] is False and isinstance(queued["job_id"], int)

    run(Settings(database_url=url), scenario)
    assert asyncio.run(process(url)) >= 1
    assert scalar(url, "select state from reporting.quality_run order by id desc limit 1") == "done"


def findings(url: str, rule: str) -> dict[str, tuple[str, object]]:
    """name -> (org_id, since) of the findings of a rule, as the owner."""
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select c.name, f.org_id::text, f.since from reporting.quality_finding f "
            b"join reporting.quality_rule r on r.id = f.rule_id join cmdb.ci c on c.id = f.ci_id where r.code = %s",
            (rule,),
        ).fetchall()
    return {str(n): (str(o), s) for n, o, s in rows}


def _ci_id(url: str, name: str) -> str:
    return str(scalar(url, "select id::text from cmdb.ci where name = %s", name))


# --- AC: a run adds, removes, keeps `since`; a second run writes only the counts --------------------------------------


def test_a_run_adds_findings_removes_fixed_ones_and_keeps_since(database: str) -> None:
    e = build(database, isolated=False)

    async def create(api: Api) -> None:
        created = ok(await api("POST", "/quality-rules", body=NO_CRITICALITY, headers=ADMIN), 201)
        assert created["state"] == "ok" and created["checked"] is None and created["severity"] == "medium"

    run(Settings(database_url=database), create)
    run_now(database)
    first = findings(database, "application-without-criticality")
    assert {"alpha-app", "alpha-app2", "alpha-moved", "zeta-app"} <= set(first)
    assert first["zeta-app"][0] == e.health and first["alpha-app"][0] == e.retail
    # The seeded rule on owners found the applications too (no contact at all in this estate).
    assert {"alpha-app", "zeta-app"} <= set(findings(database, "application-without-owner"))

    with psycopg.connect(database) as conn:
        conn.execute(b"update reporting.quality_finding set since = since - interval '3 days'")
    before = findings(database, "application-without-criticality")

    async def change(api: Api) -> None:
        # alpha-app is fixed; a new application is wrong; zeta-app moves to unit A (its finding follows it).
        ok(await api("PATCH", f"/cis/{e.alpha_app}", body={"criticality": "high"}, headers=ADMIN))
        body = {"class": "application", "name": "alpha-new", "organization_id": e.retail, "lifecycle": "active"}
        ok(await api("POST", "/cis", body=body, headers=ADMIN), 201)
        ok(await api("PATCH", f"/cis/{e.zeta_app}", body={"organization_id": e.retail}, headers=ADMIN))

    run(Settings(database_url=database), change)
    run_now(database)
    after = findings(database, "application-without-criticality")
    assert "alpha-app" not in after
    assert "alpha-new" in after and after["alpha-new"][1] > before["alpha-app2"][1]  # type: ignore[operator]
    assert after["alpha-app2"][1] == before["alpha-app2"][1]  # since stays
    assert after["zeta-app"] == (e.retail, before["zeta-app"][1])  # moved, since stays

    async def read(api: Api) -> None:
        listed = ok(await api("GET", "/quality-rules"))
        assert {str(as_dict(x)["code"]) for x in listed["items"]} >= SEEDED  # type: ignore[union-attr]
        mine = rule_of(listed, "application-without-criticality")
        # Checked: the wrong ones and alpha-app, right now.
        assert mine["errors"] == len(after) and mine["checked"] == len(after) + 1
        assert mine["percent"] == round(100 * len(after) / (len(after) + 1), 1) and listed["day"] is not None
        one = ok(await api("GET", "/quality-rules/application-without-criticality"))
        assert one["errors"] == len(after) and one["scope"] == {"v": 1, "class": "application"}
        summary = ok(await api("GET", "/quality/summary?group=organization&days=30"))
        assert summary["errors"] >= len(after) and summary["last_run"] is not None  # type: ignore[operator]
        assert len(summary["trend"]) == 1  # type: ignore[arg-type]
        assert {as_dict(o)["id"] for o in summary["organizations"]} >= {e.retail}  # type: ignore[union-attr]
        trend = rule_of(summary, "application-without-criticality")["trend"]
        assert trend == [{"day": summary["day"], "checked": len(after) + 1, "errors": len(after)}]
        runs = ok_list(await api("GET", "/quality/runs"))
        assert len(runs) == 2 and runs[0]["state"] == "done" and runs[0]["rules"] == len(SEEDED) + 1

    run(Settings(database_url=database), read)


def ok_list(reply: Answer) -> list[dict[str, object]]:
    assert reply.status == 200, reply.body
    assert isinstance(reply.body, list)
    return [as_dict(x) for x in reply.body]


def test_a_second_run_with_no_change_writes_nothing_but_the_daily_counts(database: str) -> None:
    build(database, isolated=False)

    async def create(api: Api) -> None:
        ok(await api("POST", "/quality-rules", body=NO_CRITICALITY, headers=ADMIN), 201)

    run(Settings(database_url=database), create)
    run_now(database)
    snapshot = (
        b"select coalesce(jsonb_agg(jsonb_build_array(t, x) order by t, x), '[]') from ("
        b" select 'finding' as t, xmin::text || ':' || ctid::text || ':' || rule_id || ci_id as x"
        b" from reporting.quality_finding"
        b" union all select 'rule', xmin::text || ':' || ctid::text || ':' || id from reporting.quality_rule"
        b" union all select 'history', id::text from reporting.history) s"
    )
    with psycopg.connect(database) as conn:
        before = conn.execute(snapshot).fetchone()
        daily_before = conn.execute(
            b"select count(*), sum(checked), sum(errors) from reporting.quality_daily"
        ).fetchone()
        daily_xmin = conn.execute(b"select min(xmin::text::bigint) from reporting.quality_daily").fetchone()
    assert before is not None and len(before[0]) > 5
    run_now(database)
    with psycopg.connect(database) as conn:
        assert conn.execute(snapshot).fetchone() == before
        assert (
            conn.execute(b"select count(*), sum(checked), sum(errors) from reporting.quality_daily").fetchone()
            == daily_before
        )
        # The counts of the day were written again by the second run (same day, same values).
        oldest = conn.execute(b"select min(xmin::text::bigint) from reporting.quality_daily").fetchone()
        assert oldest is not None and daily_xmin is not None and oldest[0] > daily_xmin[0]
        assert conn.execute(b"select count(*) from reporting.quality_run where state = 'done'").fetchone() == (2,)


# --- AC: a broken rule is marked and does not stop the run -----------------------------------------------------------


def test_a_broken_rule_is_marked_and_does_not_stop_the_run(database: str) -> None:
    build(database, isolated=False)

    async def setup(api: Api) -> None:
        attribute = {"code": "rack_slot", "label": "Rack slot", "data_type": "string"}
        ok(await api("POST", "/metamodel/classes/server/attributes", body=attribute, headers=ADMIN), 201)
        slot = {
            "code": "server-without-slot",
            "name": "Server with no rack slot",
            "scope": {"v": 1, "class": "server"},
            "test": {"field": "attr:rack_slot", "op": "is_set"},
            "test_finds": "valid",
        }
        ok(await api("POST", "/quality-rules", body=slot, headers=ADMIN), 201)
        ok(await api("POST", "/quality-rules", body=NO_CRITICALITY, headers=ADMIN), 201)
        # A query the engine refuses is refused when saved.
        bad = {**NO_CRITICALITY, "code": "bad", "test": {"field": "attr:no_such_thing", "op": "is_set"}}
        refused = await api("POST", "/quality-rules", body=bad, headers=ADMIN)
        assert refused.status == 422 and "no_such_thing" in str(as_dict(refused.body)["detail"])
        assert (await api("POST", "/quality-rules", body=NO_CRITICALITY, headers=ADMIN)).status == 409

    run(Settings(database_url=database), setup)
    run_now(database)
    assert "it-esx" in findings(database, "server-without-slot")
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga')")
        conn.execute(b"delete from cmdb.attr_def where code = 'rack_slot'")
        # Hostile stored queries, written past the trigger (as a restore of a dump could): a field name with SQL in
        # it, and a value with SQL in it (a value is only a parameter: it runs and finds nothing).
        conn.execute(b"set local session_replication_role = replica")
        hostile = [
            ("hostile-field", {"v": 1}, {"field": "name'); drop table reporting.quality_finding; --", "op": "eq"}),
            ("hostile-value", {"v": 1, "class": "server"}, {"field": "name", "op": "eq", "value": "x'; select 1; --"}),
            ("hostile-class", {"v": 1, "class": "$1"}, {"field": "name", "op": "is_set"}),
            ("hostile-shape", {"v": 1}, {"and": "not a list"}),
        ]
        for code, scope, test in hostile:
            conn.execute(
                b"insert into reporting.quality_rule (code, name, scope, test, updated_by) "
                b"values (%s, %s, %s, %s, 'x')",
                (code, code, Jsonb(scope), Jsonb(test)),
            )
    started = time.monotonic()
    run_now(database)
    assert time.monotonic() - started < 25
    with psycopg.connect(database) as conn:
        states = dict(conn.execute(b"select code, state || ':' || coalesce(problem, '') from reporting.quality_rule"))
    assert states["server-without-slot"].startswith("broken:") and "rack_slot" in states["server-without-slot"]
    for code in ("hostile-field", "hostile-class", "hostile-shape"):
        assert states[code].startswith("broken:"), states[code]
        assert "drop table" not in states[code] and "$1" not in states[code]
    assert states["hostile-value"] == "ok:"
    assert states["application-without-criticality"] == "ok:"
    assert "alpha-app" in findings(database, "application-without-criticality")
    # A broken rule keeps its findings; the run says how many rules are broken.
    assert "it-esx" in findings(database, "server-without-slot")
    assert scalar(database, "select broken from reporting.quality_run order by id desc limit 1") == 4

    async def fix(api: Api) -> None:
        listed = ok(await api("GET", "/quality-rules"))
        assert rule_of(listed, "server-without-slot")["state"] == "broken"
        changed = {"test": {"field": "attr:fqdn", "op": "is_set"}, "row_version": 1}
        fixed = ok(await api("PATCH", "/quality-rules/server-without-slot", body=changed, headers=ADMIN))
        assert fixed["state"] == "ok" and fixed["problem"] is None and fixed["row_version"] == 2
        stale = await api("PATCH", "/quality-rules/server-without-slot", body=changed, headers=ADMIN)
        assert stale.status == 409

    run(Settings(database_url=database), fix)
    # A changed test drops the findings of the old one.
    assert findings(database, "server-without-slot") == {}


# --- AC: unit A sees no finding and no count of unit B ---------------------------------------------------------------


def test_unit_a_sees_no_finding_and_no_count_of_unit_b(database: str, key: TestKey) -> None:
    e = build(database)
    admin = token(key, "ada", "admin")
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")

    async def create(api: Api) -> None:
        ok(await api("POST", "/quality-rules", token=admin, body=NO_CRITICALITY), 201)
        ok(await api("POST", "/quality-rules/run", token=admin), 202)

    run(oidc(database), create, FakeIssuer([key]))
    assert asyncio.run(process(database)) == 1
    # The worker sees the whole CMDB: the rule found the items of both units.
    every = findings(database, "application-without-criticality")
    assert {"alpha-app", "zeta-app"} <= set(every)

    async def read(api: Api) -> None:
        paths = [
            "/quality-rules",
            "/quality-rules/application-without-criticality",
            f"/quality-rules?organization={e.health}",
            f"/quality-rules?organization={e.group}",
            "/quality/summary?group=organization&days=30",
            f"/quality/summary?group=organization&organization={e.health}",
            f"/quality/summary?organization={e.group}&include_sub_organizations=true",
            "/quality/runs",
        ]
        for path in paths:
            assert_no_leak(e, f"GET {path}", await api("GET", path, token=alma))
        # The counts of unit A are those of the items alma reads: the same as her search.
        search = {"query": {"v": 1, "class": "application", "where": {"field": "criticality", "op": "is_set",
                                                                        "value": False}}}  # fmt: skip
        total = ok(await api("POST", "/search/cis", token=alma, body=search))["total"]
        mine = ok(await api("GET", "/quality-rules/application-without-criticality", token=alma))
        assert mine["errors"] == total and mine["checked"] == total
        for path in (f"/quality-rules/application-without-criticality?organization={e.health}",):
            assert ok(await api("GET", path, token=alma))["errors"] == 0
        summary = ok(await api("GET", "/quality/summary?group=organization", token=alma))
        orgs = {as_dict(o)["id"] for o in summary["organizations"]}  # type: ignore[union-attr]
        assert e.health not in orgs and e.retail in orgs
        theirs = ok(await api("GET", "/quality-rules/application-without-criticality", token=zelda))
        assert 0 < int(theirs["errors"]) < len(every)  # type: ignore[call-overload]
        everything = ok(await api("GET", "/quality-rules/application-without-criticality", token=admin))
        assert everything["errors"] == len(every)
        assert int(mine["errors"]) + int(theirs["errors"]) <= len(every)  # type: ignore[call-overload]

    run(oidc(database), read, FakeIssuer([key]))

    # By SQL as cairn_scoped: the policies give only the rows of unit A.
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('alma', null, null, null, 'api', 'sub-alma', array['product-owner'])")
        assert conn.execute(b"select current_user").fetchone() == ("cairn_scoped",)
        orgs = {r[0] for r in conn.execute(b"select distinct org_id::text from reporting.quality_finding")}
        days = {r[0] for r in conn.execute(b"select distinct org_id::text from reporting.quality_daily")}
        assert e.health not in orgs | days and e.retail in orgs and e.retail in days
        assert conn.execute(b"select count(*) from reporting.quality_rule").fetchone() == (len(SEEDED) + 1,)
        # No write: no grant (the trigger refuses everyone but an administrator anyway).
        with pytest.raises(psycopg.Error) as refused:
            conn.execute(b"delete from reporting.quality_finding")
        assert refused.value.sqlstate == "42501"
    with psycopg.connect(database) as conn:
        conn.execute(b"set local role cairn_scoped")  # fail closed: no scope, no row
        assert conn.execute(b"select count(*) from reporting.quality_finding").fetchone() == (0,)
        assert conn.execute(b"select count(*) from reporting.quality_daily").fetchone() == (0,)


# --- AC: who may create and change rules -----------------------------------------------------------------------------


def test_only_an_administrator_writes_or_runs_rules_and_every_role_reads_them(database: str, key: TestKey) -> None:
    build(database, isolated=False)
    admin = token(key, "ada", "admin")
    alma = token(key, "alma", "product-owner")
    rita = token(key, "rita", "rssi")

    async def scenario(api: Api) -> None:
        for who in (alma, rita):
            assert (await api("POST", "/quality-rules", token=who, body=NO_CRITICALITY)).status == 403
            assert (await api("POST", "/quality-rules/run", token=who)).status == 403
            assert (
                await api("PATCH", "/quality-rules/application-without-owner", token=who, body={"enabled": False})
            ).status == 403
            assert (await api("PATCH", "/quality-rules/application-without-owner", token=who, body={})).status == 403
            assert (await api("DELETE", "/quality-rules/application-without-owner", token=who)).status == 403
            listed = ok(await api("GET", "/quality-rules", token=who))
            assert {str(as_dict(x)["code"]) for x in listed["items"]} >= SEEDED  # type: ignore[union-attr]
            ok(await api("GET", "/quality/summary", token=who))
            ok_list(await api("GET", "/quality/runs", token=who))
        created = ok(await api("POST", "/quality-rules", token=admin, body=NO_CRITICALITY), 201)
        assert created["updated_by"] == "ada"
        off = ok(await api("PATCH", "/quality-rules/application-without-owner", token=admin, body={"enabled": False}))
        assert off["enabled"] is False and off["row_version"] == 2
        first = ok(await api("POST", "/quality-rules/run", token=admin), 202)
        again = ok(await api("POST", "/quality-rules/run", token=admin), 202)
        assert again == {"job_id": first["job_id"], "queued_already": True}
        assert (await api("DELETE", "/quality-rules/application-without-criticality", token=admin)).status == 204
        assert (await api("GET", "/quality-rules/application-without-criticality", token=admin)).status == 404
        assert (await api("DELETE", "/quality-rules/application-without-criticality", token=admin)).status == 404
        refused = await api("POST", "/quality-rules", token=admin, body={**NO_CRITICALITY, "scope": {
            "v": 1, "class": "application", "columns": ["name"]}})  # fmt: skip
        assert refused.status == 422

    run(oidc(database), scenario, FakeIssuer([key]))
    # The writes are versions with their change set.
    with psycopg.connect(database) as conn:
        versions = conn.execute(
            b"select h.code, h.op, i.actor from reporting.history h join cmdb.change_set_info i "
            b"on i.id = h.change_set_id where h.kind = 'quality_rule' order by h.id"
        ).fetchall()
    assert ("application-without-criticality", "insert", "ada") in versions
    assert ("application-without-owner", "update", "ada") in versions
    assert ("application-without-criticality", "delete", "ada") in versions
    # By SQL, a writer who is not an administrator is refused by the trigger (CMD03), also without the API.
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('alma', null, null, null, 'api', 'sub-alma', array['product-owner'])")
        with pytest.raises(psycopg.Error) as refused:
            conn.execute(b"update reporting.quality_rule set severity = 'high' where code = 'server-without-location'")
        assert refused.value.sqlstate == "CMD03"
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('alma', null, null, null, 'api', 'sub-alma', array['product-owner'])")
        with pytest.raises(psycopg.Error) as refused:
            conn.execute(b"select reporting.request_quality_run()")
        assert refused.value.sqlstate == "CMD03"
    with psycopg.connect(database) as conn, pytest.raises(psycopg.Error) as refused:
        conn.execute(b"update reporting.quality_rule set severity = 'high' where code = 'server-without-location'")
    assert refused.value.sqlstate == "CMD01"  # no change set


def test_the_seeded_rules_and_the_schedule_and_the_guards_of_the_schema(database: str) -> None:
    with psycopg.connect(database) as conn:
        rules = conn.execute(b"select code, enabled, severity, state from reporting.quality_rule").fetchall()
        schedule = conn.execute(
            b"select kind, cron, enabled from jobs.job_schedule where name = 'reporting_quality_run'"
        ).fetchone()
        tables = conn.execute(
            b"select c.relname, c.relrowsecurity, has_table_privilege('cairn_scoped', c.oid, 'select') "
            b"from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            b"where n.nspname = 'reporting' and c.relkind in ('r', 'p')"
        ).fetchall()
        definers = conn.execute(
            b"select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'reporting' and p.prosecdef"
        ).fetchall()
    assert {r[0] for r in rules} == SEEDED
    assert all(r[1:] == (True, "medium", "ok") for r in rules), rules
    assert schedule == ("reporting.quality_run", "30 2 * * *", True)
    assert {"quality_rule", "quality_finding", "quality_daily", "quality_run"} <= {t[0] for t in tables}
    assert all(t[1] and t[2] for t in tables), tables
    assert definers == []
    assert "reporting.quality_run" in REGISTRY.kinds()


def test_the_seeded_rules_run_on_the_demo_estate(postgres: Postgres) -> None:
    url = _new_database(postgres, "quality_demo")
    assert demo.load(url) > 0
    run_now(url)
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select r.code, r.state, coalesce(sum(d.checked), 0) from reporting.quality_rule r "
            b"left join reporting.quality_daily d on d.rule_id = r.id group by r.code, r.state"
        ).fetchall()
    assert all(state == "ok" for _, state, _ in rows), rows
    checked = {code: n for code, _, n in rows}
    assert checked["application-without-owner"] > 0 and checked["virtual-machine-without-host"] > 0


# --- The run is set-based: one statement per rule; measured on the large seed ----------------------------------------

RULE_MS = 10_000


class _CountingDb(jobs_store.Db):
    """Counts the statements the handler runs, by name."""

    def __init__(self, pool: AsyncConnectionPool, telemetry: Telemetry) -> None:
        super().__init__(pool, telemetry)
        self.names: list[str] = []
        self.times: list[tuple[str, float]] = []

    async def run(
        self,
        conn: psycopg.AsyncConnection,
        name: str,
        sql: str,
        params: Mapping[str, object] | None = None,
        *,
        quiet: bool = False,
    ) -> object | None:
        self.names.append(name)
        start = time.perf_counter()
        try:
            return await super().run(conn, name, sql, params, quiet=quiet)
        finally:
            self.times.append((str((params or {}).get("rule", "")), time.perf_counter() - start))


def test_the_run_is_one_statement_per_rule_on_the_large_seed(postgres: Postgres) -> None:
    url = _new_database(postgres, "quality_large")
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url) as conn:
        items = conn.execute(b"select count(*) from cmdb.ci where deleted_at is null").fetchone()
        rules = dict(conn.execute(b"select id::text, code from reporting.quality_rule").fetchall())

    async def go() -> tuple[_CountingDb, dict[str, object]]:
        telemetry = Telemetry.create(Settings(database_url=url))
        try:
            async with AsyncConnectionPool(url, min_size=1, max_size=2, open=False) as pool:
                db = _CountingDb(pool, telemetry)
                ctx = JobContext(1, "reporting.quality_run", 1, logging.getLogger("test"), db)
                handler = REGISTRY.get("reporting.quality_run")
                assert handler is not None
                result = await handler(ctx, {})
                assert result is not None
                return db, dict(result)
        finally:
            telemetry.shutdown()

    found = (
        "select jsonb_build_array(count(*), coalesce(string_agg(xmin::text || ctid::text, ',' order by rule_id, ci_id),"
        " '')) from reporting.quality_finding"
    )
    started = time.perf_counter()
    db, result = asyncio.run(go())
    first = time.perf_counter() - started
    after_first = scalar(url, found)
    started = time.perf_counter()
    db2, result2 = asyncio.run(go())
    second = time.perf_counter() - started
    assert result["broken"] == 0 and result["rules"] == len(rules)
    # Per rule: the set-up (time limit) and one statement; then start and finish. Nothing per item.
    assert db.names.count("quality run rule") == len(rules)
    assert len(db.names) == 2 + 2 * len(rules), db.names
    per_rule = {rules[r]: round(t * 1000) for r, t in db.times if r in rules}
    assert all(ms < RULE_MS for ms in per_rule.values()), per_rule
    # The second run wrote no finding (no row version changed); the job result holds no count of items.
    assert scalar(url, found) == after_first and result2["rules"] == len(rules)
    assert set(result) == {"run_id", "rules", "broken"}
    report = {
        "items": items[0] if items else None,
        "first_run_s": round(first, 2),
        "second_run_s": round(second, 2),
        "rule_ms_first_run": per_rule,
        "rule_ms_second_run": {rules[r]: round(t * 1000) for r, t in db2.times if r in rules},
        "findings": after_first[0] if isinstance(after_first, list) else None,
    }
    target = os.environ.get("CAIRN_QUALITY_TIMES")
    if target:
        Path(target).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


# --- Review of step 7: the items checked, the bookkeeping of the run, the time limit, the job result -----------------

# Rules whose scope and test hold the shapes where the paths of the two statements could differ: no `where` (null),
# nested groups with `not` and `text`, a link test (with its own `where`) in the scope, a `not` around a link test.
SHAPES: dict[str, tuple[dict[str, object], dict[str, object], str]] = {
    "shape-no-where": (
        {"v": 1, "class": "application", "where": None},
        {"rel": "contains", "direction": "out"},
        "valid",
    ),
    "shape-nested": (
        {
            "v": 1,
            "text": "app",
            "where": {
                "or": [
                    {
                        "and": [
                            {"field": "name", "op": "starts_with", "value": "alpha"},
                            {"not": {"field": "name", "op": "eq", "value": "alpha-moved"}},
                        ]
                    },
                    {"field": "name", "op": "contains", "value": "zeta"},
                ]
            },
        },
        {"not": {"rel": "depends_on", "direction": "out"}},
        "valid",
    ),
    "shape-link-scope": (
        {
            "v": 1,
            "where": {"rel": "runs_on", "direction": "out", "where": {"field": "name", "op": "eq", "value": "it-esx"}},
        },
        {"field": "name", "op": "starts_with", "value": "zeta"},
        "errors",
    ),
}


def _ids_of(conn: psycopg.Connection[tuple[object, ...]], query: dict[str, object]) -> set[str]:
    """The items of a query by the engine's `ids` statement, run on its own (the query is its own $1)."""
    row = conn.execute(b"select cmdb.filter_sql(%s, 'ids')", (Jsonb(query),)).fetchone()
    assert row is not None
    conn.execute(b"deallocate all")
    conn.execute(f"prepare ids_q(jsonb) as {row[0]}".encode())
    with psycopg.ClientCursor(conn) as cur:  # EXECUTE takes no server-side parameter: the query as a literal
        return {str(r[0]) for r in cur.execute(b"execute ids_q(%s::jsonb)", (json.dumps(query),))}


def test_the_items_checked_are_those_of_the_scope_for_every_shape_of_rule(database: str) -> None:
    build(database, isolated=False)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga')")
        for code, (scope, test, finds) in SHAPES.items():
            rule = {"code": code, "name": code, "scope": scope, "test": test, "test_finds": finds}
            conn.execute(b"select reporting.create_quality_rule(%s)", (Jsonb(rule),))
    run_now(database)
    with psycopg.connect(database, autocommit=True) as conn:
        for code, (scope, test, finds) in SHAPES.items():
            state = conn.execute(b"select state from reporting.quality_rule where code = %s", (code,)).fetchone()
            assert state == ("ok",), (code, state)
            wrong_query = conn.execute(
                b"select reporting.rule_query(%s, %s, %s, true)", (Jsonb(scope), Jsonb(test), finds)
            ).fetchone()
            assert wrong_query is not None
            # Each statement on its own, with its own query as $1: what the run must agree with.
            in_scope = _ids_of(conn, {k: v for k, v in scope.items() if v is not None})
            wrong = _ids_of(conn, wrong_query[0])
            found = {
                str(r[0])
                for r in conn.execute(
                    b"select f.ci_id from reporting.quality_finding f "
                    b"join reporting.quality_rule r on r.id = f.rule_id where r.code = %s",
                    (code,),
                )
            }
            counts = conn.execute(
                b"select sum(d.checked)::int, sum(d.errors)::int from reporting.quality_daily d "
                b"join reporting.quality_rule r on r.id = d.rule_id where r.code = %s",
                (code,),
            ).fetchone()
            assert wrong and wrong < in_scope, (code, wrong, in_scope)  # not a vacuous rule
            assert found == wrong, code
            assert counts == (len(in_scope), len(wrong)), (code, counts, len(in_scope), len(wrong))
        # The result of the job, which every role reads in GET /jobs, holds no count of items of any organization.
        result = conn.execute(
            b"select result from jobs.job where kind = 'reporting.quality_run' order by id desc limit 1"
        ).fetchone()
    assert result is not None and set(result[0]) == {"run_id", "rules", "broken"}, result


def test_only_the_run_writes_the_state_of_a_rule(database: str) -> None:
    build(database, isolated=False)
    bookkeeping = (
        b"update reporting.quality_rule set state = 'broken', problem = 'x' where code = 'server-without-location'"
    )
    callers = [
        b"select cmdb.begin_change('alma', null, null, null, 'api', 'sub-alma', array['product-owner'])",
        b"select cmdb.begin_change('ada', null, null, null, 'api', 'sub-ada', array['admin'])",
        b"select cmdb.begin_change('olga')",  # sign-in off: a write of the API, not the run
        b"select rights.set_roles(array['product-owner'])",
    ]
    for caller in callers:
        with psycopg.connect(database) as conn:
            conn.execute(caller)
            assert conn.execute(b"select current_user").fetchone() != ("cairn_scoped",)
            with pytest.raises(psycopg.Error) as refused:
                conn.execute(bookkeeping)
            assert refused.value.sqlstate == "CMD03", caller
    # A PATCH with no field, by an administrator: nothing changes, no version.
    with psycopg.connect(database) as conn:
        conn.execute(callers[1])
        conn.execute(b"select reporting.update_quality_rule('server-without-location', '{}', null)")
        assert conn.execute(b"select count(*) from reporting.history where kind = 'quality_rule'").fetchone() == (0,)
    # The worker (the owner, no caller, no change set) writes it, without a version.
    with psycopg.connect(database) as conn:
        conn.execute(bookkeeping)
    with psycopg.connect(database) as conn:
        row = conn.execute(
            b"select state, problem, row_version from reporting.quality_rule where code = 'server-without-location'"
        ).fetchone()
        assert row == ("broken", "x", 1)
        assert conn.execute(b"select count(*) from reporting.history where kind = 'quality_rule'").fetchone() == (0,)


def test_a_rule_past_its_time_limit_is_broken_and_the_others_run(
    database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    build(database, isolated=False)
    monkeypatch.setattr(cairn.reporting.jobs, "RULE_TIME_LIMIT_MS", 1_500)
    slow = scalar(database, "select id from reporting.quality_rule where code = 'server-without-location'")
    assert isinstance(slow, int)
    # Another run of the same rule holds its lock: this run waits for it until the time limit stops the statement.
    with psycopg.connect(database) as holder:
        holder.execute(b"select pg_advisory_xact_lock(1366256964, %s::int)", (slow,))
        started = time.monotonic()
        run_now(database)
        assert time.monotonic() - started < 20
    with psycopg.connect(database) as conn:
        states = dict(conn.execute(b"select code, state || ':' || coalesce(problem, '') from reporting.quality_rule"))
        daily = {str(r[0]) for r in conn.execute(
            b"select distinct r.code from reporting.quality_daily d join reporting.quality_rule r on r.id = d.rule_id"
        )}  # fmt: skip
    assert states["server-without-location"].startswith("broken:the rule took longer than 60 seconds")
    assert all(s == "ok:" for c, s in states.items() if c != "server-without-location"), states
    assert "server-without-location" not in daily and "application-without-owner" in daily
    assert scalar(database, "select broken from reporting.quality_run order by id desc limit 1") == 1
