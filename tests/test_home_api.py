"""UX plan step U7: the Home of the Editor profile, `GET /home/attention` and `GET /home/changes`.

- The caller's items are those of the search "My items" of Home: their person or one of their teams is the owner, the
  business owner, the technical owner or the support team (`rights.caller_parties()`, migration 0073).
- `GET /home/attention` gives the counts (items, with an open vulnerability, past end of support, with a data error)
  and the items that need an action, with why: an exploited or critical CVE with no decision in force, an ended
  support, no owner, no support team, an application with no criticality, a broken data quality rule.
- `GET /home/changes` gives the newest versions of those items, with who, from where and the fields changed.
- Both are one statement as the caller: an item of another unit never shows, even when a team of the caller is its
  contact; a version written while the item was in an organization the caller cannot read is hidden. A caller with no
  person, and sign-in off, get an empty answer (`person: false`), not an error. Both are GET operations with no path
  parameter, so the leak suite of tests/test_tenancy_rls.py calls them too; `assert_no_leak` is checked here as well.

The estate of tests/test_tenancy_rls.py: Alma (unit A, Alpha Retail, in Alpha Team), Zelda (unit B, Zeta Health, in
Alpha Team and Zeta Team), Olga (an overseer of both).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import datetime
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import ACTOR, Estate, _new_database, assert_no_leak, build, token

ROOT = Path(__file__).resolve().parents[1]
# The tests share one estate (a module fixture) and build on each other's changes, in file order (for example
# alpha-app gets a criticality in one test and a later test reads it). With --dist loadgroup, tests with no group go
# to any worker, each with its own estate: so the file is one group and runs on one worker, in order.
pytestmark = pytest.mark.xdist_group("home_api")
PAST = (datetime.date.today() - datetime.timedelta(days=400)).isoformat()


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("home-api-key-1")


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
    """The estate with contacts, vulnerabilities, an ended support and a data error:

    - Alma owns alpha-app (an application with no criticality and no support team), with CVE-2099-0001 (in the KEV
      list) and CVE-2099-0002 (critical, decided a false positive);
    - Alpha Team supports alpha-app2 (no owner) and is the technical owner of zeta-app (unit B: Alma never sees it);
    - Alma owns alpha-srv, whose operating system's support ended, and alpha-moved (an application moved in from unit
      B, with no criticality);
    - Zelda owns zeta-app, with CVE-2099-0003 (critical) and a data error;
    - alpha-app2 breaks the rule "Application without owner".
    """
    url = _new_database(postgres, "home")
    e = build(url)

    async def scenario(api: Api) -> str:
        maker = as_dict((await api("POST", "/manufacturers", body={"name": "Old OS Corp"}, headers=ACTOR)).body)["id"]
        body = {"manufacturer_id": maker, "name": "OldOS", "version": "7", "kind": "os", "end_of_support": PAST}
        reply = await api("POST", "/product-models", body=body, headers=ACTOR)
        assert reply.status == 201, reply.body
        os_model = as_dict(reply.body)["id"]
        srv = {"class": "server", "name": "alpha-srv", "organization_id": e.retail, "lifecycle": "active",
               "os_model_id": os_model, "attrs": {}}  # fmt: skip
        reply = await api("POST", "/cis", body=srv, headers=ACTOR)
        assert reply.status == 201, reply.body
        alpha_srv = str(as_dict(reply.body)["id"])
        for ci, party, role in (
            (e.alpha_app, e.alma, "owner"),
            (e.alpha_app2, e.alpha_team, "support_team"),
            (e.zeta_app, e.alpha_team, "technical_owner"),
            (e.zeta_app, e.zelda, "owner"),
            (e.zeta_app, e.zeta_team, "support_team"),
            (alpha_srv, e.alma, "owner"),
            (alpha_srv, e.alpha_team, "support_team"),
            (e.alpha_moved, e.alma, "owner"),
            (e.alpha_moved, e.alpha_team, "support_team"),
            (e.it_esx, e.olga, "owner"),
        ):
            reply = await api("POST", f"/cis/{ci}/contacts", body={"party_id": party, "role": role}, headers=ACTOR)
            assert reply.status == 201, reply.body
        return alpha_srv

    alpha_srv = run(Settings(database_url=url), scenario)
    _sql(
        url,
        """
        insert into vuln.vulnerability (code, severity, cvss_score, kev_added) values
            ('CVE-2099-0001', 'high', 8.1, current_date - 30),
            ('CVE-2099-0002', 'critical', 9.8, null),
            ('CVE-2099-0003', 'critical', 9.0, null)
        """,
    )
    _sql(
        url,
        """
        insert into vuln.exposure (ci_id, vuln_id, org_id, opened_at, to_check, exact)
        select x.ci, v.id, c.org_id, now() - interval '3 days', false, true
        from (values (%s::uuid, 'CVE-2099-0001'), (%s::uuid, 'CVE-2099-0002'), (%s::uuid, 'CVE-2099-0003')) x(ci, code)
        join vuln.vulnerability v on v.code = x.code join cmdb.ci c on c.id = x.ci
        """,
        e.alpha_app, e.alpha_app, e.zeta_app,
    )  # fmt: skip
    _sql(
        url,
        """
        insert into vuln.decision (vuln_id, ci_id, org_id, status, note, decided_by)
        select v.id, c.id, c.org_id, 'false_positive', 'not this library', 'olga'
        from vuln.vulnerability v, cmdb.ci c where v.code = 'CVE-2099-0002' and c.id = %s
        """,
        e.alpha_app,
    )
    _sql(
        url,
        """
        insert into reporting.quality_rule (code, name, scope, test, severity, updated_by) values
            ('app-without-owner', 'Application without owner', '{"v": 1, "class": "application"}',
             '{"not": {"contact": "owner"}}', 'high', 'test'),
            ('zeta-rule', 'Zeta secret rule', '{"v": 1}', '{"field": "name", "op": "is_set"}', 'low', 'test')
        """,
    )
    _sql(
        url,
        """
        insert into reporting.quality_finding (rule_id, ci_id, org_id, since)
        select r.id, c.id, c.org_id, now() - interval '2 days'
        from reporting.quality_rule r, cmdb.ci c
        where (r.code = 'app-without-owner' and c.id = %s) or (r.code = 'zeta-rule' and c.id = %s)
        """,
        e.alpha_app2, e.zeta_app,
    )  # fmt: skip
    yield Setup(url, e, alpha_srv)


def ok(reply: Answer) -> dict[str, object]:
    assert reply.status == 200, (reply.status, reply.body)
    return as_dict(reply.body)


def rows(body: dict[str, object], key: str = "rows") -> list[dict[str, object]]:
    found = body[key]
    assert isinstance(found, list)
    return [as_dict(r) for r in found]


def kinds(row: dict[str, object]) -> list[str]:
    reasons = row["reasons"]
    assert isinstance(reasons, list)
    return [str(as_dict(r)["kind"]) for r in reasons]


def by_name(body: dict[str, object]) -> dict[str, dict[str, object]]:
    return {str(r["name"]): r for r in rows(body)}


# --- GET /home/attention ----------------------------------------------------------------------------------------------


def test_attention_gives_the_counts_and_the_items_that_need_the_owner(estate: Setup, key: TestKey) -> None:
    e = estate.e
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        reply = await api("GET", "/home/attention", token=alma)
        assert_no_leak(e, "attention of alma", reply)
        body = ok(reply)
        # alpha-app, alpha-app2 (through Alpha Team), alpha-srv, alpha-moved; never zeta-app.
        assert body["person"] is True
        assert body["items"] == 4
        assert body["vulnerable"] == 1  # alpha-app; the false positive is not counted
        assert body["ended"] == 1  # alpha-srv
        assert body["data_errors"] == 1  # alpha-app2
        found = by_name(body)
        assert set(found) == {"alpha-app", "alpha-app2", "alpha-srv", "alpha-moved"}, found
        assert body["total"] == 4 and body["limit"] == 10
        assert kinds(found["alpha-moved"]) == ["no_criticality"]
        app = found["alpha-app"]
        assert kinds(app) == ["exploited_vulnerability", "no_support_team", "no_criticality"]
        first = as_dict(rows(app, "reasons")[0])
        assert first["detail"] == "CVE-2099-0001" and first["count"] == 1
        assert first["since"] == (datetime.date.today() - datetime.timedelta(days=3)).isoformat()
        assert app["since"] == first["since"] and app["class"] == "application" and app["criticality"] is None
        assert app["class_label"] == "Application"
        assert kinds(found["alpha-app2"]) == ["no_owner", "no_criticality", "data_error"]
        error = rows(found["alpha-app2"], "reasons")[2]
        assert error["detail"] == "Application without owner" and error["count"] == 1
        ended = rows(found["alpha-srv"], "reasons")
        assert [r["kind"] for r in ended] == ["end_of_support"]
        assert ended[0]["detail"] == "Old OS Corp OldOS 7" and ended[0]["since"] == PAST
        # Nothing of the secrets of unit B: its CVE, its rule.
        text = json.dumps(body)
        assert "CVE-2099-0003" not in text and "Zeta secret rule" not in text

    run(oidc(estate.url), scenario, FakeIssuer([key]))


def test_attention_sorts_by_criticality_and_follows_changes(estate: Setup, key: TestKey) -> None:
    e = estate.e
    alma = token(key, "alma", "product-owner", "operator")  # she changes a server too (ADR 0066)

    async def scenario(api: Api) -> None:
        # alpha-srv becomes critical: it comes first; a limit of 1 gives it alone, with the total.
        reply = await api("PATCH", f"/cis/{estate.alpha_srv}", body={"criticality": "critical"}, token=alma)
        assert reply.status == 200, reply.body
        body = ok(await api("GET", "/home/attention?limit=1", token=alma))
        assert [r["name"] for r in rows(body)] == ["alpha-srv"] and body["total"] == 4 and body["limit"] == 1
        assert rows(body)[0]["criticality"] == "critical"
        # A criticality on alpha-app takes away that reason.
        reply = await api("PATCH", f"/cis/{e.alpha_app}", body={"criticality": "low"}, token=alma)
        assert reply.status == 200, reply.body
        found = by_name(ok(await api("GET", "/home/attention", token=alma)))
        assert kinds(found["alpha-app"]) == ["exploited_vulnerability", "no_support_team"]
        assert (await api("GET", "/home/attention?limit=0", token=alma)).status == 422
        assert (await api("GET", "/home/attention?limit=51", token=alma)).status == 422

    run(oidc(estate.url), scenario, FakeIssuer([key]))


def test_another_unit_never_shows_even_through_a_shared_team(estate: Setup, key: TestKey) -> None:
    e = estate.e

    async def scenario(api: Api) -> None:
        # Zelda is in Alpha Team too, but reads only unit B: alpha-app2, alpha-srv and alpha-moved never show.
        reply = await api("GET", "/home/attention", token=token(key, "zelda", "product-owner"))
        body = ok(reply)
        assert body["items"] == 1 and body["vulnerable"] == 1 and body["data_errors"] == 1 and body["ended"] == 0
        found = by_name(body)
        assert set(found) == {"zeta-app"}
        assert kinds(found["zeta-app"]) == ["critical_vulnerability", "no_criticality", "data_error"]
        assert "alpha" not in json.dumps(body)
        changes = ok(await api("GET", "/home/changes", token=token(key, "zelda", "product-owner")))
        assert {c["name"] for c in rows(changes, "items")} == {"zeta-app"}
        # An overseer of both units sees only their own items (it-esx), not those of the people they oversee.
        olga = ok(await api("GET", "/home/attention", token=token(key, "olga", "it-manager")))
        assert olga["items"] == 1 and {r["name"] for r in rows(olga)} <= {"it-esx"}
        # Every read of unit A, with each limit, leaks nothing of unit B.
        alma = token(key, "alma", "product-owner")
        for path in ("/home/attention", "/home/attention?limit=50", "/home/changes", "/home/changes?limit=50"):
            assert_no_leak(e, path, await api("GET", path, token=alma))

    run(oidc(estate.url), scenario, FakeIssuer([key]))


def test_a_caller_with_no_person_and_open_mode_get_an_empty_answer(estate: Setup, key: TestKey) -> None:
    empty = {"person": False, "items": 0, "vulnerable": 0, "ended": 0, "data_errors": 0, "total": 0, "limit": 10,
             "rows": []}  # fmt: skip

    async def signed_in(api: Api) -> None:
        for who in (token(key, "newcomer", "product-owner"), token(key, "newadmin", "admin")):
            assert ok(await api("GET", "/home/attention", token=who)) == empty
            assert ok(await api("GET", "/home/changes", token=who)) == {"person": False, "limit": 10, "items": []}

    run(oidc(estate.url), signed_in, FakeIssuer([key]))

    async def open_mode(api: Api) -> None:
        assert ok(await api("GET", "/home/attention")) == empty
        assert ok(await api("GET", "/home/changes")) == {"person": False, "limit": 10, "items": []}

    run(Settings(database_url=estate.url), open_mode)


# --- GET /home/changes ------------------------------------------------------------------------------------------------


def test_changes_give_the_newest_versions_of_my_items(estate: Setup, key: TestKey) -> None:
    e = estate.e
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        reply = await api("PATCH", f"/cis/{e.alpha_inst}", body={"criticality": "medium"}, token=alma)
        assert reply.status == 200, reply.body
        reply = await api(
            "PATCH", f"/cis/{e.alpha_app2}", body={"criticality": "high"}, token=alma,
            headers={"X-Change-Reason": "review of the year"},
        )  # fmt: skip
        assert reply.status == 200, reply.body
        reply = await api("GET", "/home/changes", token=alma)
        assert_no_leak(e, "changes of alma", reply)
        page = ok(reply)
        assert page["person"] is True and page["limit"] == 10
        items = rows(page, "items")
        # Newest first; alpha-inst is not Alma's, so its change does not show.
        newest = items[0]
        assert newest["name"] == "alpha-app2" and newest["op"] == "U" and newest["actor"] == "alma"
        assert newest["reason"] == "review of the year" and newest["class_label"] == "Application"
        assert newest["fields"] == [{"code": "criticality", "label": "Criticality"}]
        assert newest["ci_id"] == e.alpha_app2 and isinstance(newest["version"], int)
        names = {str(i["name"]) for i in items}
        assert "alpha-inst" not in names and names <= {"alpha-app", "alpha-app2", "alpha-srv", "alpha-moved"}
        ats = [str(i["at"]) for i in items]
        assert ats == sorted(ats, reverse=True)
        # alpha-moved: its versions of unit B (created there as zeta-old-name) are hidden; the move shows, with the
        # names of the fields only.
        moved = [i for i in items if i["name"] == "alpha-moved"]
        assert [m["op"] for m in moved] == ["U"]
        assert {f["code"] for f in rows(moved[0], "fields")} >= {"name", "org_id"}
        assert "zeta" not in json.dumps(page)
        # A creation has no fields.
        created = [i for i in items if i["op"] == "I"]
        assert created and all(i["fields"] == [] for i in created)
        # The limit.
        one = ok(await api("GET", "/home/changes?limit=1", token=alma))
        assert len(rows(one, "items")) == 1 and rows(one, "items")[0]["name"] == "alpha-app2"
        assert (await api("GET", "/home/changes?limit=51", token=alma)).status == 422

    run(oidc(estate.url), scenario, FakeIssuer([key]))


def test_the_leak_suite_covers_both_operations() -> None:
    """tests/test_tenancy_rls.py calls every GET operation of the OpenAPI document as Alma: these two have no path
    parameter, so it calls them with no id to give."""
    doc = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    for path, op in (("/home/attention", "home_attention"), ("/home/changes", "home_changes")):
        get = doc["paths"][path]["get"]
        assert get["operationId"] == op
        assert [p for p in get.get("parameters", []) if p["in"] == "path"] == []


def test_a_decision_in_force_and_a_retired_item_need_no_action(estate: Setup, key: TestKey) -> None:
    """A risk accepted until a date takes away the reason of the CVE (the item still counts as vulnerable); a retired
    item leaves the counts and "Needs your action", and its retirement shows in the recent changes."""
    e = estate.e
    alma = token(key, "alma", "product-owner", "operator")  # she changes a server too (ADR 0066)
    _sql(
        estate.url,
        """
        insert into vuln.decision (vuln_id, ci_id, org_id, status, note, decided_by, expires_at)
        select v.id, c.id, c.org_id, 'risk_accepted', 'patch window in March', 'alma', now() + interval '30 days'
        from vuln.vulnerability v, cmdb.ci c where v.code = 'CVE-2099-0001' and c.id = %s
        """,
        e.alpha_app,
    )

    async def scenario(api: Api) -> None:
        before = ok(await api("GET", "/home/attention", token=alma))
        assert before["vulnerable"] == 1
        found = by_name(before)
        # alpha-app keeps "no support team" (a reason of its own), not the CVE.
        assert kinds(found["alpha-app"]) == ["no_support_team"]
        assert "alpha-srv" in found and before["ended"] == 1
        reply = await api("PATCH", f"/cis/{estate.alpha_srv}", body={"lifecycle": "retired"}, token=alma)
        assert reply.status == 200, reply.body
        after = ok(await api("GET", "/home/attention", token=alma))
        assert after["items"] == int(str(before["items"])) - 1 and after["ended"] == 0
        assert "alpha-srv" not in by_name(after)
        newest = rows(ok(await api("GET", "/home/changes", token=alma)), "items")[0]
        assert newest["name"] == "alpha-srv" and newest["op"] == "U"
        assert {"code": "lifecycle", "label": "Lifecycle"} in rows(newest, "fields")

    run(oidc(estate.url), scenario, FakeIssuer([key]))


def test_a_server_with_no_support_team_needs_no_action(estate: Setup, key: TestKey) -> None:
    """ "No owner", "no support team" and "no criticality" are reasons only for applications and business services:
    on every server or disk they would fill the list (review of U7). A server with only an owner is one of the
    caller's items, and needs no action."""
    e = estate.e
    alma = token(key, "alma", "product-owner", "operator")  # she changes a server too (ADR 0066)

    async def scenario(api: Api) -> None:
        srv = {"class": "server", "name": "alpha-srv2", "organization_id": e.retail, "lifecycle": "active", "attrs": {}}
        reply = await api("POST", "/cis", body=srv, token=alma)
        assert reply.status == 201, reply.body
        ci = str(as_dict(reply.body)["id"])
        reply = await api("POST", f"/cis/{ci}/contacts", body={"party_id": e.alma, "role": "owner"}, token=alma)
        assert reply.status in (200, 201), reply.body
        body = ok(await api("GET", "/home/attention", token=alma))
        assert "alpha-srv2" not in by_name(body)
        mine = ok(await api("GET", "/home/changes", token=alma))
        assert "alpha-srv2" in {r["name"] for r in rows(mine, "items")}

    run(oidc(estate.url), scenario, FakeIssuer([key]))
