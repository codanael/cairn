"""UX plan step U14: the filters of the triage list, `GET /vulnerabilities` (migration 0074).

- `service`: only the vulnerabilities that reach a business service of at least this criticality ("Reaches a
  critical service"); an item of that criticality that is no business service does not count.
- `undecided`: only the exposures with no decision in force ("No decision yet").
- `opened_since`: only the exposures found on or after this day ("New this week").
- `mine`: only the caller's items (owner, business owner, technical owner or support team, through a team too), as
  "My items" of Home; read as the caller, so an item of another unit never comes in, even through a shared team. A
  caller with no person, and sign-in off, get an empty list, not an error.
- `epss_min`, `epss_max`: the EPSS score in this range (422 when `epss_min` is above `epss_max`); `feed`: only those
  this feed names, by a statement that they affect a package (not one that they do not).
- Each filter changes the counts (`total`, `items_exposed`) too; bad values answer 422.

The estate of tests/test_tenancy_rls.py: Alma (unit A, Alpha Retail, in Alpha Team), Zelda (unit B, Zeta Health, in
Alpha Team and Zeta Team), Olga (an overseer of both).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import datetime
import json
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import ACTOR, Estate, _new_database, assert_no_leak, build, token

# The tests share one estate (a module fixture) and only read it: one group, so one worker builds it once.
pytestmark = pytest.mark.xdist_group("vuln_triage")

KEV = "CVE-2099-1001"  # known exploited, EPSS 0.9, on alpha-app (Alma owns it), found 3 days ago
SERVICE = "CVE-2099-1002"  # reaches a critical business service, EPSS 0.02, on alpha-app2 (Alpha Team), 30 days ago
DECIDED = "CVE-2099-1003"  # mitigated on alpha-app2, 20 days ago; named by the feed osv-maven
CRIT_ITEM = "CVE-2099-1004"  # on alpha-srv, a critical item that is no business service, 2 days ago
ZETA = "CVE-2099-1005"  # on zeta-app (unit B), Alpha Team is its technical owner, 1 day ago


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("vuln-triage-key-1")


@dataclass(frozen=True)
class Setup:
    url: str
    e: Estate
    alpha_srv: str


def _sql(url: str, sql: str, *params: object) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"set local session_replication_role = replica")
        conn.execute(sql.encode(), params)


@pytest.fixture(scope="module")
def estate(postgres: Postgres) -> Iterator[Setup]:
    url = _new_database(postgres, "triage")
    e = build(url)

    async def scenario(api: Api) -> str:
        srv = {"class": "server", "name": "alpha-srv", "organization_id": e.retail, "lifecycle": "active",
               "criticality": "critical", "attrs": {}}  # fmt: skip
        reply = await api("POST", "/cis", body=srv, headers=ACTOR)
        assert reply.status == 201, reply.body
        alpha_srv = str(as_dict(reply.body)["id"])
        for ci, party, role in (
            (e.alpha_app, e.alma, "owner"),
            (e.alpha_app2, e.alpha_team, "support_team"),
            (e.zeta_app, e.alpha_team, "technical_owner"),
            (e.zeta_app, e.zelda, "owner"),
        ):
            reply = await api("POST", f"/cis/{ci}/contacts", body={"party_id": party, "role": role}, headers=ACTOR)
            assert reply.status == 201, reply.body
        return alpha_srv

    alpha_srv = run(Settings(database_url=url), scenario)
    _sql(
        url,
        """
        insert into vuln.vulnerability (code, severity, cvss_score, kev_added) values
            ('CVE-2099-1001', 'high', 8.1, current_date - 30),
            ('CVE-2099-1002', 'critical', 9.8, null),
            ('CVE-2099-1003', 'medium', 5.0, null),
            ('CVE-2099-1004', 'low', 3.0, null),
            ('CVE-2099-1005', 'critical', 9.0, null);
        insert into vuln.epss (code, score, percentile, as_of) values
            ('CVE-2099-1001', 0.9, 0.99, current_date), ('CVE-2099-1002', 0.02, 0.5, current_date)
        """,
    )
    _sql(
        url,
        """
        insert into vuln.exposure (ci_id, vuln_id, org_id, opened_at, to_check, exact)
        select x.ci, v.id, c.org_id, now() - make_interval(days => x.days), false, true
        from (values (%s::uuid, 'CVE-2099-1001', 3), (%s::uuid, 'CVE-2099-1002', 30), (%s::uuid, 'CVE-2099-1003', 20),
                     (%s::uuid, 'CVE-2099-1004', 2), (%s::uuid, 'CVE-2099-1005', 1)) x(ci, code, days)
        join vuln.vulnerability v on v.code = x.code join cmdb.ci c on c.id = x.ci
        """,
        e.alpha_app, e.alpha_app2, e.alpha_app2, alpha_srv, e.zeta_app,
    )  # fmt: skip
    _sql(
        url,
        """
        insert into vuln.ci_reach (ci_id, org_id, impacted_org_id, crit_rank, service_rank, services, items)
        select c.id, c.org_id, c.org_id, 4, 4, 1, 2 from cmdb.ci c where c.id = %s
        """,
        e.alpha_app2,
    )
    _sql(
        url,
        """
        insert into vuln.decision (vuln_id, ci_id, org_id, status, note, expires_at, decided_by)
        select v.id, c.id, c.org_id, 'mitigated', 'a rule in the firewall', now() + interval '30 days', 'olga'
        from vuln.vulnerability v, cmdb.ci c where v.code = 'CVE-2099-1003' and c.id = %s
        """,
        e.alpha_app2,
    )
    _sql(
        url,
        """
        insert into vuln.affected (vuln_id, feed, doc_key, entry_no, ecosystem, name, scheme)
        select v.id, 'osv-maven', 'GHSA-test-1003', 1, 'maven', 'org.example:lib', 'maven'
        from vuln.vulnerability v where v.code = 'CVE-2099-1003'
        """,
    )
    # A statement that the known exploited one does not affect a package: osv-pypi does not name it then.
    _sql(
        url,
        """
        insert into vuln.affected (vuln_id, feed, doc_key, entry_no, ecosystem, name, scheme, status)
        select v.id, 'osv-pypi', 'PYSEC-test-1001', 1, 'pypi', 'example-lib', 'pep440', 'not_affected'
        from vuln.vulnerability v where v.code = 'CVE-2099-1001'
        """,
    )
    yield Setup(url, e, alpha_srv)


def ok(reply: Answer) -> dict[str, object]:
    assert reply.status == 200, (reply.status, reply.body)
    return as_dict(reply.body)


def codes(body: dict[str, object]) -> list[str]:
    found = body["items"]
    assert isinstance(found, list)
    return [str(as_dict(x)["code"]) for x in found]


def test_each_quick_filter_narrows_the_list_and_its_counts(estate: Setup) -> None:
    week = (datetime.datetime.now(datetime.UTC).date() - datetime.timedelta(days=7)).isoformat()

    async def scenario(api: Api) -> None:
        every = ok(await api("GET", "/vulnerabilities?limit=500"))
        assert set(codes(every)) >= {KEV, SERVICE, DECIDED, CRIT_ITEM, ZETA}
        # Known exploited (the filter of before).
        assert codes(ok(await api("GET", "/vulnerabilities?kev=true"))) == [KEV]
        # Reaches a critical service: the critical server alone is no business service.
        service = ok(await api("GET", "/vulnerabilities?service=critical"))
        # alpha-app2 reaches the service: both its vulnerabilities (a mitigation stays in the open list, lower).
        assert codes(service) == [SERVICE, DECIDED]
        assert service["total"] == 2 and service["items_exposed"] == 1
        first = service["items"]
        assert isinstance(first, list) and as_dict(first[0])["service_criticality"] == "critical"
        assert CRIT_ITEM in codes(ok(await api("GET", "/vulnerabilities?criticality=critical")))
        assert set(codes(ok(await api("GET", "/vulnerabilities?service=high")))) == {SERVICE, DECIDED}
        # No decision yet: the mitigated exposure leaves.
        undecided = codes(ok(await api("GET", "/vulnerabilities?undecided=true&limit=500")))
        assert DECIDED not in undecided and {KEV, SERVICE, CRIT_ITEM, ZETA} <= set(undecided)
        # New this week: the exposures of the last 7 days.
        new = ok(await api("GET", f"/vulnerabilities?opened_since={week}&limit=500"))
        assert set(codes(new)) == {KEV, CRIT_ITEM, ZETA}
        assert new["items_exposed"] == 3
        # Two filters together: AND.
        assert codes(ok(await api("GET", f"/vulnerabilities?opened_since={week}&kev=true"))) == [KEV]

    run(Settings(database_url=estate.url), scenario)


def test_more_filters_epss_range_and_feed(estate: Setup) -> None:
    async def scenario(api: Api) -> None:
        assert codes(ok(await api("GET", "/vulnerabilities?epss_min=0.5"))) == [KEV]
        assert codes(ok(await api("GET", "/vulnerabilities?epss_max=0.1"))) == [SERVICE]
        assert set(codes(ok(await api("GET", "/vulnerabilities?epss_min=0&epss_max=1")))) == {KEV, SERVICE}
        assert codes(ok(await api("GET", "/vulnerabilities?feed=osv-maven&decision=all"))) == [DECIDED]
        # osv-pypi only says the known exploited one does not affect its package: it does not name it.
        assert codes(ok(await api("GET", "/vulnerabilities?feed=osv-pypi&decision=all"))) == []
        for bad in ("epss_min=2", "epss_max=-1", "feed=No%20Such", "service=urgent", "opened_since=yesterday",
                    "epss_min=0.6&epss_max=0.5"):  # fmt: skip
            assert (await api("GET", f"/vulnerabilities?{bad}")).status == 422, bad
        # A range of one value is no error.
        assert codes(ok(await api("GET", "/vulnerabilities?epss_min=0.9&epss_max=0.9"))) == [KEV]

    run(Settings(database_url=estate.url), scenario)


def test_mine_gives_the_items_of_the_caller_and_never_another_unit(estate: Setup, key: TestKey) -> None:
    e = estate.e

    async def scenario(api: Api) -> None:
        alma = token(key, "alma", "product-owner")
        reply = await api("GET", "/vulnerabilities?mine=true&decision=all&limit=500", token=alma)
        assert_no_leak(e, "mine of alma", reply)
        body = ok(reply)
        # alpha-app (owner) and alpha-app2 (through Alpha Team); not alpha-srv (no contact), never zeta-app.
        assert set(codes(body)) == {KEV, SERVICE, DECIDED}
        assert body["items_exposed"] == 2
        assert ZETA not in json.dumps(body)
        # Without `mine`, Alma reads unit A: alpha-srv too.
        assert CRIT_ITEM in codes(ok(await api("GET", "/vulnerabilities?limit=500", token=alma)))
        # Zelda is in Alpha Team too, but reads only unit B.
        zelda = ok(await api("GET", "/vulnerabilities?mine=true", token=token(key, "zelda", "product-owner")))
        assert codes(zelda) == [ZETA]
        # An overseer of both units owns nothing here.
        olga = ok(await api("GET", "/vulnerabilities?mine=true", token=token(key, "olga", "it-manager")))
        assert codes(olga) == [] and olga["total"] == 0 and olga["items_exposed"] == 0
        # A caller who is no person of Cairn: empty, not an error.
        nobody = ok(await api("GET", "/vulnerabilities?mine=true", token=token(key, "nobody", "rssi")))
        assert nobody["total"] == 0

    run(oidc(estate.url), scenario, FakeIssuer([key]))


def test_mine_with_sign_in_off_is_empty(estate: Setup) -> None:
    async def scenario(api: Api) -> None:
        body = ok(await api("GET", "/vulnerabilities?mine=true"))
        assert body["total"] == 0 and codes(body) == []

    run(Settings(database_url=estate.url), scenario)


def test_a_call_of_before_still_works_and_keeps_jit_off(estate: Setup) -> None:
    """The older calls (9 and 10 arguments, as tests/test_vuln_page_scale.py makes) still run: the new parameters have
    defaults. The function keeps `jit = off` (compiling its plan took longer than running it)."""
    with psycopg.connect(estate.url) as conn:
        row = conn.execute(
            b"select vuln.vulnerabilities_json(null, null, false, null, null, 'all', null, 50, 0)"
        ).fetchone()
        assert row is not None and as_dict(row[0])["total"] == 5
        config = conn.execute(
            b"select p.proconfig from pg_proc p join pg_namespace n on n.oid = p.pronamespace"
            b" where n.nspname = 'vuln' and p.proname = 'vulnerabilities_json'"
        ).fetchall()
        assert len(config) == 1 and "jit=off" in (config[0][0] or []), config
