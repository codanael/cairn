"""UX plan step U18: the organization scope of the top bar, read by the lists that have the filter `organization`.

- `scope` (repeated: `?scope=<id>&scope=<id>`) keeps the items of these organizations and of the organizations under
  them, and always those of the shared organizations (`shared_read`): on `GET /cis`, the vulnerability lists
  (`GET /vulnerabilities`, its detail, exposed items, decisions and trend, the patches) and data quality.
- With `organization` (the filter of a page) too, both hold.
- The scope only narrows: a unit never gets the items of another unit through it.
- `party.organization_filter` (migration 0077) runs as the caller; the item list with a scope stays cheap on the large
  seed (docs/data-access.md rule 7).

The estate of tests/test_tenancy_rls.py: Olga oversees Alpha Retail (unit A) and Zeta Health (unit B); IT Shared is
shared; Alma writes unit A. One exposure on an item of each.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

from collections.abc import Iterator
from dataclasses import dataclass

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import demo
from cairn.cmdb import store as cmdb_store
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import Estate, _new_database, assert_no_leak, build, token

# The tests share one estate (a module fixture) and only read it: one group, so one worker builds it once.
pytestmark = pytest.mark.xdist_group("org_scope")

ON_RETAIL = "CVE-2099-2001"  # on alpha-app (unit A)
ON_HEALTH = "CVE-2099-2002"  # on zeta-app (unit B)
ON_SHARED = "CVE-2099-2003"  # on it-esx (IT Shared)


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("org-scope-key-1")


@dataclass(frozen=True)
class Setup:
    url: str
    e: Estate


@pytest.fixture(scope="module")
def estate(postgres: Postgres) -> Iterator[Setup]:
    url = _new_database(postgres, "org_scope")
    e = build(url)
    with psycopg.connect(url) as conn:
        conn.execute(b"set local session_replication_role = replica")
        conn.execute(
            b"insert into vuln.vulnerability (code, severity, cvss_score) values "
            b"('CVE-2099-2001', 'high', 8.0), ('CVE-2099-2002', 'high', 8.0), ('CVE-2099-2003', 'high', 8.0)"
        )
        conn.execute(
            b"insert into vuln.exposure (ci_id, vuln_id, org_id, opened_at, to_check, exact) "
            b"select x.ci, v.id, c.org_id, now(), false, true "
            b"from (values (%s::uuid, 'CVE-2099-2001'), (%s::uuid, 'CVE-2099-2002'), (%s::uuid, 'CVE-2099-2003')) "
            b"x(ci, code) join vuln.vulnerability v on v.code = x.code join cmdb.ci c on c.id = x.ci",
            (e.alpha_app, e.zeta_app, e.it_esx),
        )
    yield Setup(url, e)


def ok(reply: Answer) -> dict[str, object]:
    assert reply.status == 200, (reply.status, reply.body)
    return as_dict(reply.body)


def names(body: dict[str, object]) -> set[str]:
    found = body["items"]
    assert isinstance(found, list)
    return {str(as_dict(x)["name"]) for x in found}


def codes(body: dict[str, object]) -> set[str]:
    found = body["items"]
    assert isinstance(found, list)
    return {str(as_dict(x)["code"]) for x in found}


def scope(*ids: str) -> str:
    return "&".join(f"scope={i}" for i in ids)


def test_the_item_list_keeps_the_scope_and_the_shared_items(estate: Setup, key: TestKey) -> None:
    e = estate.e
    olga = token(key, "olga", "it-manager")

    async def scenario(api: Api) -> None:
        every = names(ok(await api("GET", "/cis", token=olga)))
        assert {"alpha-app", "zeta-app", "it-esx"} <= every
        retail = names(ok(await api("GET", f"/cis?{scope(e.retail)}", token=olga)))
        assert {"alpha-app", "alpha-inst", "it-esx"} <= retail
        assert not {"zeta-app", "zeta-inst"} & retail
        health = names(ok(await api("GET", f"/cis?{scope(e.health)}", token=olga)))
        assert {"zeta-app", "it-esx"} <= health
        assert "alpha-app" not in health
        both = names(ok(await api("GET", f"/cis?{scope(e.retail, e.health)}", token=olga)))
        assert both == every
        # An id in upper case is the same organization.
        assert names(ok(await api("GET", f"/cis?{scope(e.retail.upper())}", token=olga))) == retail
        # The filter of the page narrows the scope; outside it, nothing.
        page = ok(await api("GET", f"/cis?organization={e.it}&{scope(e.retail)}", token=olga))
        assert names(page) == {"it-esx"}
        assert ok(await api("GET", f"/cis?organization={e.health}&{scope(e.retail)}", token=olga))["total"] == 0
        # An id that names no organization keeps only the shared items.
        unknown = "00000000-0000-7000-8000-000000000000"
        assert names(ok(await api("GET", f"/cis?{scope(unknown)}", token=olga))) == {"it-esx"}
        reply = await api("GET", "/cis?scope=not-an-id", token=olga)
        assert reply.status == 422, reply.body

    run(oidc(estate.url), scenario, FakeIssuer([key]))


def test_a_unit_never_widens_its_reads_with_a_scope(estate: Setup, key: TestKey) -> None:
    e = estate.e
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        reply = await api("GET", f"/cis?{scope(e.health)}", token=alma)
        assert_no_leak(e, "the item list of alma with the scope of unit B", reply)
        assert names(ok(reply)) == {"it-esx"}
        reply = await api("GET", f"/vulnerabilities?{scope(e.health)}", token=alma)
        assert_no_leak(e, "the vulnerabilities of alma with the scope of unit B", reply)
        assert codes(ok(reply)) == {ON_SHARED}

    run(oidc(estate.url), scenario, FakeIssuer([key]))


def test_the_vulnerability_lists_keep_the_scope(estate: Setup, key: TestKey) -> None:
    e = estate.e
    olga = token(key, "olga", "it-manager")

    async def scenario(api: Api) -> None:
        assert codes(ok(await api("GET", "/vulnerabilities", token=olga))) == {ON_RETAIL, ON_HEALTH, ON_SHARED}
        retail = ok(await api("GET", f"/vulnerabilities?{scope(e.retail)}", token=olga))
        assert codes(retail) == {ON_RETAIL, ON_SHARED}
        page = ok(await api("GET", f"/vulnerabilities?organization={e.health}&{scope(e.retail)}", token=olga))
        assert codes(page) == set()
        detail = ok(await api("GET", f"/vulnerabilities/detail?id={ON_HEALTH}&{scope(e.retail)}", token=olga))
        assert detail["code"] == ON_HEALTH
        exposed = ok(await api("GET", f"/vulnerabilities/exposed?id={ON_HEALTH}&{scope(e.retail)}", token=olga))
        assert exposed["total"] == 0
        exposed = ok(await api("GET", f"/vulnerabilities/exposed?id={ON_HEALTH}&{scope(e.health)}", token=olga))
        assert exposed["total"] == 1
        for path in ("/vulnerabilities/trend", "/vulnerabilities/decisions", "/patches", "/quality/summary"):
            ok(await api("GET", f"{path}?{scope(e.retail)}", token=olga))

    run(oidc(estate.url), scenario, FakeIssuer([key]))


def test_the_function_runs_as_the_caller_and_gives_null_without_a_filter(estate: Setup) -> None:
    e = estate.e
    with psycopg.connect(estate.url) as conn:
        row = conn.execute(
            b"select prosecdef from pg_proc "
            b"where oid = 'party.organization_filter(uuid, boolean, uuid[])'::regprocedure"
        ).fetchone()
        assert row == (False,)
        row = conn.execute(b"select party.organization_filter(null, true, null)").fetchone()
        assert row == (None,)
        row = conn.execute(
            b"select array(select unnest(party.organization_filter(null, false, %s::uuid[])) order by 1)::text[]",
            ([e.retail],),
        ).fetchone()
        assert row is not None
        assert sorted(row[0]) == sorted([e.retail, e.it])
        row = conn.execute(b"select party.organization_filter(%s::uuid, false, null)::text[]", (e.group,)).fetchone()
        assert row == ([e.group],)
        # An organization of the scope takes the organizations under it.
        row = conn.execute(
            b"select party.organization_filter(null, false, %s::uuid[])::text[]", ([e.group],)
        ).fetchone()
        assert row is not None
        assert {e.group, e.retail, e.health, e.it} <= set(row[0])


# --- The large seed: the plan (docs/data-access.md rule 7) -----------------------------------------------------------


def test_the_item_list_with_a_scope_stays_cheap_on_the_large_seed(postgres: Postgres) -> None:
    """On the large seed (about 5,000 items), the item list with a scope of two organizations costs less than
    `jit_above_cost`, as the owner and as a scoped caller (a compiled plan costs more time than the statement)."""
    url = _new_database(postgres, "org_scope_large")
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url) as conn:
        conn.execute(b"analyze")
        row = conn.execute(b"select current_setting('jit_above_cost')::float").fetchone()
        assert row is not None
        limit = float(str(row[0]))
        orgs = conn.execute(
            b"select array_agg(id order by name)::text[] from party.party "
            b"where kind = 'organization' and not shared_read"
        ).fetchone()
        assert orgs is not None
        every = conn.execute(b"select array_agg(id)::text from party.party where kind = 'organization'").fetchone()
        assert every is not None
        sql = cmdb_store.list_cis_sql(scope=True)
        params = {"q": None, "class": None, "limit": 50, "offset": 0, "scope": orgs[0][:2]}
        for who in ("owner", "scoped"):
            with conn.transaction():
                if who == "scoped":
                    conn.execute(b"select set_config('cairn.read_orgs', %s, true)", (every[0],))
                    conn.execute(b"select set_config('cairn.write_orgs', %s, true)", (every[0],))
                    conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
                    conn.execute(b"select set_config('cairn.subject', 'person-1', true)")
                    conn.execute(b"set local role cairn_scoped")
                plan = conn.execute(("explain (format json) " + sql).encode(), params).fetchone()
                assert plan is not None
                cost = float(plan[0][0]["Plan"]["Total Cost"])
                assert cost < limit, (who, cost, limit)
                answer = conn.execute(sql.encode(), params).fetchone()
                assert answer is not None
                assert int(as_dict(answer[0])["total"]) > 0, who
