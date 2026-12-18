"""Tenancy, step 3 (ADR 0017): read isolation between organizations, with PostgreSQL row level security.

Owner decision, "hide and protect": with the switch on, a signed-in caller sees only the items of the organizations
their grants cover, plus the shared organizations (read only). Overseers see the organizations they oversee, an
administrator sees everything, and sign-in off is unchanged.

The estate: Omega Group > Alpha Retail (unit A), Zeta Health (unit B), IT Shared (shared). `alma` writes Alpha
Retail; everything of unit B and of the group has a canary name ("zeta", "omega"). The leak suite calls every GET
operation of the OpenAPI document as `alma`, with the ids of unit B where an operation takes an id, and checks that no
canary name or id is anywhere in any answer.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import os
import re
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate
from cairn.cmdb import store
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run

ROOT = Path(__file__).resolve().parents[1]
ACTOR = {"X-Actor": "olga", "X-Change-Reason": "rls test"}
ZETA_ACTOR = {"X-Actor": "zeta-actor", "X-Change-Reason": "zeta setup"}
# Names of unit B and of the group: none may reach unit A.
CANARY_WORDS = ("zeta", "omega")

# Every SECURITY DEFINER function of Cairn (migration 0016). They see every row: each one must keep its answers and
# messages free of the items of other organizations. Add a new one here on purpose, after that review.
DEFINER_FUNCTIONS = {
    "cmdb.trg_ci_history",
    "cmdb.trg_ci_rel_history",
    "cmdb.trg_ci_delete_cascade",
    "cmdb.trg_ci_rel_validate",
    "cmdb.trg_ci_rel_symmetric",
    "cmdb.organization_in_use",
    "cmdb.impacted_by_set_full",
    "cmdb.depends_on_set_full",
    "cmdb.ha_eval_full",
    "cmdb.single_points_of_failure_full",
    "party.trg_party_validate",
    "party.trg_team_member_validate",
    "party.trg_organization_owner",
    "party.trg_history",
    "party.parties_of_subject",
    "rights.party_has_grants",
    "rights.organization_granted",
}

# Tables with a policy.
SCOPED_TABLES = (
    "cmdb.ci",
    "cmdb.ci_rel",
    "cmdb.ci_history",
    "cmdb.ci_rel_history",
    "party.party",
    "party.team_member",
    "party.history",
    "rights.org_grant",
    "rights.org_grant_history",
)

# Tables that cairn_scoped may read without a policy: they hold no data of an organization.
NOT_TENANT_DATA = {
    "cmdb.attr_def",
    "cmdb.ci_class",
    "cmdb.lifecycle_state",
    "cmdb.rel_rule",
    "cmdb.rel_type",
    "cmdb.change_set",  # reached only through the versions a caller may see; never listed
    "party.setting",
    "rights.class_right",
    "rights.class_right_history",
    "rights.right_action",
    "rights.user_role",
    "rights.tenancy_setting",
    "rights.tenancy_setting_history",
}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("rls-key-1")


def _new_database(postgres: Postgres, prefix: str) -> str:
    name = f"{prefix}_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    return url


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "rls")


def token(key: TestKey, user: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, reply.body
    return as_dict(reply.body)


def items(reply: Answer) -> list[dict[str, object]]:
    assert reply.status == 200, reply.body
    body = reply.body
    if isinstance(body, dict):
        body = body["items"]
    assert isinstance(body, list), body
    return [as_dict(x) for x in body]


def names(reply: Answer) -> set[str]:
    return {str(x["name"]) for x in items(reply)}


def scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return row[0]


@dataclass
class Estate:
    group: str
    retail: str
    health: str
    it: str
    alma: str
    zelda: str
    olga: str
    alpha_team: str
    zeta_team: str
    zelda_grant: str
    it_esx: str
    alpha_inst: str
    alpha_app: str
    alpha_app2: str
    alpha_moved: str
    zeta_inst: str
    zeta_app: str
    zeta_rels: list[str]
    alpha_rels: list[str]

    def canaries(self) -> list[str]:
        """What unit A must never see: names of unit B and of the group, and their ids."""
        ids = [self.group, self.health, self.zelda, self.zeta_team, self.zelda_grant, self.zeta_inst, self.zeta_app]
        return [*CANARY_WORDS, *ids, *self.zeta_rels]


async def _post(api: Api, path: str, body: dict[str, object], headers: dict[str, str] = ACTOR) -> dict[str, object]:
    return ok(await api("POST", path, body=body, headers=headers), 201)


async def _org(api: Api, name: str, parent: str | None = None) -> str:
    return str((await _post(api, "/organizations", {"name": name, "parent_id": parent}))["id"])


async def _ci(
    api: Api, name: str, org: str, cls: str, attrs: dict[str, object] | None = None, headers: dict[str, str] = ACTOR
) -> str:
    body = {"class": cls, "name": name, "organization_id": org, "lifecycle": "active", "attrs": attrs or {}}
    return str((await _post(api, "/cis", body, headers))["id"])


async def _rel(api: Api, rel_type: str, source: str, target: str, headers: dict[str, str] = ACTOR) -> str:
    body = {"rel_type": rel_type, "source_id": source, "target_id": target}
    return str((await _post(api, "/relationships", body, headers))["id"])


async def _grant(api: Api, org: str, level: str, party: str) -> str:
    return str((await _post(api, "/grants", {"organization_id": org, "level": level, "party_id": party}))["id"])


def build(url: str, *, isolated: bool = True) -> Estate:
    """The estate, written with sign-in off. With `isolated`, the checks of writes and of reads are turned on."""

    async def scenario(api: Api) -> Estate:
        group = await _org(api, "Omega Group")
        retail = await _org(api, "Alpha Retail", group)
        health = await _org(api, "Zeta Health", group)
        it = await _org(api, "IT Shared", group)
        with psycopg.connect(url) as conn:
            conn.execute(b"select cmdb.begin_change('setup')")
            conn.execute(b"update party.party set shared_read = true where id = %s", (it,))
        zelda = str(
            (
                await _post(
                    api,
                    "/people",
                    {"name": "Zelda Zeta", "organization_id": health, "keycloak_subject": "sub-zelda"},
                    ZETA_ACTOR,
                )
            )["id"]
        )
        alma = str(
            (
                await _post(
                    api,
                    "/people",
                    {
                        "name": "Alma Alpha",
                        "organization_id": retail,
                        "keycloak_subject": "sub-alma",
                        "manager_id": zelda,
                    },
                )
            )["id"]
        )
        olga = str(
            (
                await _post(
                    api, "/people", {"name": "Olga Overseer", "organization_id": it, "keycloak_subject": "sub-olga"}
                )
            )["id"]
        )
        await _post(api, "/people", {"name": "Ivan IT", "organization_id": it})
        alpha_team = str((await _post(api, "/teams", {"name": "Alpha Team", "organization_id": retail}))["id"])
        zeta_team = str(
            (await _post(api, "/teams", {"name": "Zeta Team", "organization_id": health}, ZETA_ACTOR))["id"]
        )
        await _post(api, f"/teams/{alpha_team}/members", {"person_id": alma})
        await _post(api, f"/teams/{alpha_team}/members", {"person_id": zelda})
        await _post(api, f"/teams/{zeta_team}/members", {"person_id": zelda}, ZETA_ACTOR)
        await _grant(api, retail, "write", alma)
        zelda_grant = await _grant(api, health, "write", zelda)
        await _grant(api, retail, "overseer", olga)
        await _grant(api, health, "overseer", olga)

        it_esx = await _ci(api, "it-esx", it, "server")
        alpha_inst = await _ci(api, "alpha-inst", retail, "application_instance", {"ha_mode": "none"})
        alpha_app = await _ci(api, "alpha-app", retail, "application")
        alpha_app2 = await _ci(api, "alpha-app2", retail, "application")
        zeta_inst = await _ci(api, "zeta-inst", health, "application_instance", {"ha_mode": "none"}, ZETA_ACTOR)
        zeta_app = await _ci(api, "zeta-app", health, "application", None, ZETA_ACTOR)
        alpha_rels = [
            await _rel(api, "runs_on", alpha_inst, it_esx),
            await _rel(api, "contains", alpha_app, alpha_inst),
        ]
        zeta_rels = [
            await _rel(api, "runs_on", zeta_inst, it_esx, ZETA_ACTOR),
            await _rel(api, "contains", zeta_app, zeta_inst, ZETA_ACTOR),
            await _rel(api, "depends_on", alpha_app2, zeta_app),  # a link to a hidden CI is hidden too
        ]
        # A CI of unit B, renamed and moved to unit A in one change: its old name and owner stay hidden.
        moved = await _ci(api, "zeta-old-name", health, "application", None, ZETA_ACTOR)
        ok(await api("PATCH", f"/cis/{moved}", body={"name": "alpha-moved", "organization_id": retail}, headers=ACTOR))
        if isolated:
            ok(await api("PUT", "/write-scope", body={"checked": True}, headers=ACTOR))
            ok(await api("PUT", "/read-scope", body={"checked": True}, headers=ACTOR))
        return Estate(
            group=group, retail=retail, health=health, it=it, alma=alma, zelda=zelda, olga=olga,
            alpha_team=alpha_team, zeta_team=zeta_team, zelda_grant=zelda_grant, it_esx=it_esx,
            alpha_inst=alpha_inst, alpha_app=alpha_app, alpha_app2=alpha_app2, alpha_moved=moved,
            zeta_inst=zeta_inst, zeta_app=zeta_app, zeta_rels=zeta_rels, alpha_rels=alpha_rels,
        )  # fmt: skip

    return run(Settings(database_url=url), scenario)


def assert_no_leak(e: Estate, what: str, reply: Answer) -> None:
    assert reply.status < 500, (what, reply.status, reply.body)
    text = json.dumps(reply.body).lower()
    for canary in e.canaries():
        assert canary.lower() not in text, f"{what} leaks {canary!r}: {reply.body}"


# --- The leak suite --------------------------------------------------------------------------------------------------

# Operations whose main id is an item: an item of unit B answers 404, as an id that does not exist.
NOT_FOUND = {
    "get_ci",
    "ci_relationships",
    "history",
    "impact",
    "get_relationship",
    "get_organization",
    "get_team",
    "get_person",
    "party_history",
}


def _get_operations() -> list[tuple[str, str, list[str]]]:
    doc = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    found = []
    for path, ops in doc["paths"].items():
        if "get" in ops:
            op = ops["get"]
            params = [p["name"] for p in op.get("parameters", []) if p["in"] == "path"]
            found.append((path, op["operationId"], params))
    return found


def _hidden_ids(e: Estate) -> dict[str, list[str]]:
    """For each path parameter, ids of unit B (and of the group) to try."""
    return {
        "ci_id": [e.zeta_app, e.zeta_inst],
        "rel_id": e.zeta_rels,
        "organization_id": [e.health, e.group],
        "team_id": [e.zeta_team],
        "person_id": [e.zelda],
        "party_id": [e.zelda, e.health, e.zeta_team, e.group],
    }


def _visible_ids(e: Estate) -> dict[str, list[str]]:
    """For each path parameter, ids unit A may read, whose answers touch unit B."""
    return {
        "ci_id": [e.it_esx, e.alpha_app2, e.alpha_moved, e.alpha_inst],
        "rel_id": e.alpha_rels,
        "organization_id": [e.retail, e.it],
        "team_id": [e.alpha_team],
        "person_id": [e.alma],
        "party_id": [e.alma, e.retail, e.alpha_team, e.it],
        "code": ["application"],
        "name": ["cleanup_old_jobs"],
    }


def _queries(e: Estate) -> dict[str, list[str]]:
    """Query strings to try on top of none, by operation."""
    return {
        "list_cis": [
            "q=zeta",
            f"organization={e.health}",
            f"organization={e.group}&include_sub_organizations=true",
            "class=application&limit=200",
        ],
        "list_people": ["q=zel", f"organization={e.health}", "include_inactive=true&limit=200"],
        "list_teams": ["q=zeta", f"organization={e.health}", "include_inactive=true"],
        "list_grants": [f"party_id={e.zelda}", f"organization_id={e.health}"],
        "organization_tree": ["include_inactive=true"],
        "impact": [f"also_failing={e.zeta_inst}"],
        "grant_history": ["limit=1000"],
    }


def test_leak_suite_unit_a_sees_nothing_of_unit_b_on_any_get_operation(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    operations = _get_operations()
    hidden, visible, queries = _hidden_ids(e), _visible_ids(e), _queries(e)
    assert {"list_cis", "get_ci", "impact", "single_points_of_failure", "organization_tree"} <= {
        op for _, op, _ in operations
    }

    async def scenario(api: Api) -> None:
        calls = 0
        for path, op, params in operations:
            unknown = [p for p in params if p not in visible]
            assert not unknown, f"{op}: give the leak suite ids for {unknown}"
            # With ids unit A may read, and every query of this operation.
            paths = [path]
            for param in params:
                paths = [p.replace("{" + param + "}", v) for p in paths for v in visible[param]]
            for p in paths:
                for query in ["", *queries.get(op, [])]:
                    url = f"{p}?{query}" if query else p
                    assert_no_leak(e, f"GET {url}", await api("GET", url, token=alma))
                    calls += 1
            # With the ids of unit B: 404 for the item itself, and never a leak.
            for param in params:
                for hidden_id in hidden.get(param, []):
                    p = path.replace("{" + param + "}", hidden_id)
                    for other in params:
                        p = p.replace("{" + other + "}", visible[other][0])
                    reply = await api("GET", p, token=alma)
                    assert_no_leak(e, f"GET {p}", reply)
                    calls += 1
                    if op in NOT_FOUND:
                        assert reply.status == 404, (p, reply.status, reply.body)
        assert calls > 80

    run(oidc(database), scenario, FakeIssuer([key]))


def test_writes_to_hidden_items_answer_as_for_unknown_ids(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    unknown = str(uuid.uuid4())

    async def scenario(api: Api) -> None:
        for target in (e.zeta_app, unknown):
            assert (await api("PATCH", f"/cis/{target}", token=alma, body={"name": "x"})).status == 404
            assert (await api("DELETE", f"/cis/{target}", token=alma)).status == 404
        for target in (e.zeta_rels[0], unknown):
            assert (await api("DELETE", f"/relationships/{target}", token=alma)).status == 404
        for target in (e.zeta_app, unknown):
            reply = await api(
                "POST", "/relationships", token=alma,
                body={"rel_type": "depends_on", "source_id": e.alpha_app, "target_id": target},
            )  # fmt: skip
            assert reply.status == 422 and as_dict(reply.body)["detail"] == "the source or the target CI does not exist"
        # An organization unit A cannot see is unknown, as one that does not exist.
        for org in (e.health, unknown):
            reply = await api("PATCH", f"/cis/{e.alpha_app}", token=alma, body={"organization_id": org})
            assert reply.status == 422 and as_dict(reply.body)["detail"] == "unknown organization", reply.body
            reply = await api("POST", "/cis", token=alma, body={"class": "application", "name": "x",
                                                                 "organization_id": org})  # fmt: skip
            assert reply.status == 422 and as_dict(reply.body)["detail"] == "unknown organization", reply.body
        # Grants: a non-administrator is refused before any lookup (ADR 0017, a leak of step 2).
        body = {"party_id": e.alma, "organization_id": e.health, "level": "write"}
        assert (await api("POST", "/grants", token=alma, body=body)).status == 403
        for target in (e.zelda_grant, unknown):
            reply = await api("PATCH", f"/grants/{target}", token=alma, body={"level": "read", "row_version": 99})
            assert reply.status == 403, reply.body
            assert (await api("DELETE", f"/grants/{target}", token=alma)).status == 403

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select name from cmdb.ci where id = %s", e.zeta_app) == "zeta-app"
    assert scalar(database, "select deleted_at is null from cmdb.ci_rel where id = %s", e.zeta_rels[0]) is True


def test_csv_import_sees_only_the_organizations_and_items_in_scope(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        csv = (
            "class,name,organization\n"
            "application,alpha-new-1,Zeta Health\n"
            "application,alpha-new-2,Nowhere\n"
            "application,alpha-new-3,Omega Group/Zeta Health\n"
            "application,zeta-app,\n"
            "application,alpha-app,\n"
        )
        result = ok(await api("POST", "/imports/cis", token=alma, body=csv))
        rows = {int(str(r["line"])): r for r in result["rows"]}  # type: ignore[union-attr]
        assert rows[2]["messages"] == ['unknown organization "Zeta Health"']
        assert rows[3]["messages"] == ['unknown organization "Nowhere"']
        assert rows[4]["messages"] == ['unknown organization "Omega Group/Zeta Health"']
        # A name of unit B matches nothing: it would be a new item of unit A.
        assert rows[5]["action"] == "create" and rows[5]["id"] is None
        assert rows[6]["action"] == "unchanged" and rows[6]["id"] == e.alpha_app
        csv = (
            "source_class,source_name,rel_type,target_class,target_name\n"
            "application,alpha-app,depends_on,application,zeta-app\n"
            "application,alpha-app,depends_on,application,nothing-here\n"
        )
        result = as_dict((await api("POST", "/imports/relationships", token=alma, body=csv)).body)
        messages = [r["messages"] for r in result["rows"]]  # type: ignore[union-attr]
        # The caller's own text comes back; a CI of unit B gets the same answer as a name that does not exist.
        assert messages == [['no live application named "zeta-app"'], ['no live application named "nothing-here"']]

    run(oidc(database), scenario, FakeIssuer([key]))


def test_impact_from_shared_infrastructure_shows_a_count_of_hidden_items(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    ada = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        mine = ok(await api("GET", f"/cis/{e.it_esx}/impact", token=alma))
        impacted = {str(x["name"]): x for x in mine["impacted"]}  # type: ignore[union-attr]
        assert {"alpha-inst", "alpha-app", "alpha-app2"} <= set(impacted)
        assert mine["hidden"] == 2  # zeta-inst and zeta-app
        # alpha-app2 is impacted through zeta-app: the CIs of unit B on its path are null.
        path = impacted["alpha-app2"]["path"]
        assert isinstance(path, list) and path[0] == e.it_esx and path[-1] == e.alpha_app2 and None in path
        assert_no_leak(e, "impact", Answer(200, {}, mine))

        summary = ok(await api("GET", f"/cis/{e.it_esx}/impact?summary=true", token=alma))
        assert summary["hidden"] == 2 and summary["impacted"] == []
        assert summary["counts"], "the readable items are counted"
        assert_no_leak(e, "impact summary", Answer(200, {}, summary))

        everything = ok(await api("GET", f"/cis/{e.it_esx}/impact", token=ada))
        assert everything.get("hidden", 0) == 0
        assert {"zeta-inst", "zeta-app", "alpha-app2"} <= {str(x["name"]) for x in everything["impacted"]}  # type: ignore[union-attr]

        report = await api("GET", "/reports/single-points-of-failure", token=alma)
        assert_no_leak(e, "single points of failure", report)
        rows = {str(as_dict(r["ci"])["name"]): r for r in items(report)}
        assert "alpha-app" in rows and as_dict(rows["alpha-app"]["single_point_of_failure"])["id"] == e.it_esx
        assert "alpha-app2" in rows and rows["alpha-app2"]["hidden_in_path"] > 0  # type: ignore[operator]
        admin_report = items(await api("GET", "/reports/single-points-of-failure", token=ada))
        assert "zeta-app" in {str(as_dict(r["ci"])["name"]) for r in admin_report}

    run(oidc(database), scenario, FakeIssuer([key]))


def test_overseer_sees_a_and_b_admin_sees_all_and_open_mode_is_unchanged(database: str, key: TestKey) -> None:
    e = build(database)
    olga = token(key, "olga", "product-owner")
    ada = token(key, "ada", "admin")
    nobody = token(key, "nobody", "rssi")
    alma = token(key, "alma", "product-owner")

    async def signed_in(api: Api) -> None:
        overseen = names(await api("GET", "/cis?limit=200", token=olga))
        assert {"alpha-app", "zeta-app", "it-esx"} <= overseen
        assert (await api("GET", f"/cis/{e.zeta_app}", token=olga)).status == 200
        assert {"alpha-app", "zeta-app", "it-esx"} <= names(await api("GET", "/cis?limit=200", token=ada))
        assert {"Zeta Health", "Omega Group"} <= {
            str(x["name"]) for x in items(await api("GET", "/organizations/tree", token=ada))
        }
        # A caller without grants sees only the shared infrastructure.
        assert names(await api("GET", "/cis?limit=200", token=nobody)) == {"it-esx"}
        mine = names(await api("GET", "/cis?limit=200", token=alma))
        assert {"alpha-app", "alpha-moved", "it-esx"} <= mine and not any("zeta" in n for n in mine)
        tree = {str(x["name"]): x for x in items(await api("GET", "/organizations/tree", token=alma))}
        assert set(tree) == {"Alpha Retail", "IT Shared"}
        assert tree["Alpha Retail"]["parent_id"] is None

    run(oidc(database), signed_in, FakeIssuer([key]))

    async def open_mode(api: Api) -> None:
        assert {"alpha-app", "zeta-app", "it-esx"} <= names(await api("GET", "/cis?limit=200"))
        assert "hidden" not in ok(await api("GET", f"/cis/{e.it_esx}/impact"))

    run(Settings(database_url=database), open_mode)


def test_switch_off_by_default_and_its_rules(database: str, key: TestKey) -> None:
    e = build(database, isolated=False)
    alma = token(key, "alma", "product-owner")
    ada = token(key, "ada", "admin")
    headers = {"X-Change-Reason": "rls switch"}

    async def scenario(api: Api) -> None:
        # After the migration nobody loses visibility.
        assert ok(await api("GET", "/read-scope", token=alma)) == {"checked": False}
        assert "zeta-app" in names(await api("GET", "/cis?limit=200", token=alma))
        # Only an administrator turns it; it needs the check of writes.
        assert (await api("PUT", "/read-scope", token=alma, body={"checked": True})).status == 403
        reply = await api("PUT", "/read-scope", token=ada, body={"checked": True}, headers=headers)
        assert reply.status == 422 and as_dict(reply.body)["detail"] == "turn on the check of writes first"
        ok(await api("PUT", "/write-scope", token=ada, body={"checked": True}, headers=headers))
        assert ok(await api("PUT", "/read-scope", token=ada, body={"checked": True}, headers=headers)) == {
            "checked": True
        }
        reply = await api("PUT", "/write-scope", token=ada, body={"checked": False}, headers=headers)
        assert reply.status == 422 and as_dict(reply.body)["detail"] == "turn off reading by organization first"
        assert "zeta-app" not in names(await api("GET", "/cis?limit=200", token=alma))
        history = items(await api("GET", "/grants/history", token=ada))
        assert {"kind": "read_switch", "checked": True}.items() <= history[0].items()
        assert (await api("GET", f"/cis/{e.zeta_app}", token=alma)).status == 404

    run(oidc(database), scenario, FakeIssuer([key]))


# --- The database guards ---------------------------------------------------------------------------------------------


def test_fail_closed_cairn_scoped_without_a_scope_sees_no_row(database: str) -> None:
    build(database)
    with psycopg.connect(database) as conn:
        assert scalar(database, "select count(*) from cmdb.ci") == 7  # type: ignore[comparison-overlap]
        conn.execute(b"set local role cairn_scoped")
        for table in SCOPED_TABLES:
            row = conn.execute(f"select count(*) from {table}".encode()).fetchone()  # noqa: S608 (constant names)
            assert row == (0,), table
        # A forged "every organization" is no scope either.
        conn.execute(b"select set_config('cairn.read_orgs', '*', true)")
        assert conn.execute(b"select count(*) from cmdb.ci").fetchone() == (0,)
        assert conn.execute(b"select count(*) from party.organization_info").fetchone() == (0,)


def test_the_role_cairn_scoped_cannot_bypass_the_policies(database: str) -> None:
    with psycopg.connect(database) as conn:
        row = conn.execute(
            b"select rolsuper, rolbypassrls, rolcanlogin, rolcreaterole, "
            b"pg_has_role('cairn_scoped', current_user, 'USAGE') from pg_roles where rolname = 'cairn_scoped'"
        ).fetchone()
        assert row == (False, False, False, False, False)
        owned = conn.execute(
            b"select count(*) from pg_class c join pg_roles r on r.oid = c.relowner where r.rolname = 'cairn_scoped'"
        ).fetchone()
        assert owned == (0,)


def test_every_view_runs_with_the_rights_of_the_caller(database: str) -> None:
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select n.nspname || '.' || c.relname, coalesce(c.reloptions, '{}') from pg_class c "
            b"join pg_namespace n on n.oid = c.relnamespace "
            b"where c.relkind in ('v', 'm') and n.nspname in ('cmdb', 'party', 'rights', 'audit', 'jobs', 'public')"
        ).fetchall()
    assert {"cmdb.change_set_info", "party.organization_info"} <= {r[0] for r in rows}
    assert [r[0] for r in rows if "security_invoker=true" not in r[1]] == []


def test_security_definer_functions_are_on_the_allow_list(database: str) -> None:
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select n.nspname || '.' || p.proname, coalesce(p.proconfig, '{}') from pg_proc p "
            b"join pg_namespace n on n.oid = p.pronamespace "
            b"where p.prosecdef and n.nspname not in ('pg_catalog', 'information_schema')"
        ).fetchall()
    assert {r[0] for r in rows} == DEFINER_FUNCTIONS
    for name, config in rows:
        assert any(c.startswith("search_path=") for c in config), f"{name} needs a fixed search_path"


def test_every_table_with_data_of_an_organization_has_a_policy(database: str) -> None:
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select n.nspname || '.' || c.relname, c.relrowsecurity from pg_class c "
            b"join pg_namespace n on n.oid = c.relnamespace "
            b"where c.relkind in ('r', 'p') and has_table_privilege('cairn_scoped', c.oid, 'select') "
            b"and n.nspname in ('cmdb', 'party', 'rights', 'audit', 'jobs', 'public')"
        ).fetchall()
    readable = dict(rows)
    assert {"cmdb.ci", "party.party", "rights.org_grant"} <= set(readable)
    unguarded = {t for t, guarded in readable.items() if not guarded} - NOT_TENANT_DATA
    assert unguarded == set(), "add a policy (migration) or, for data of no organization, NOT_TENANT_DATA"
    assert not any(t.startswith(("audit.", "jobs.")) for t in readable)


# --- Plan check on the large seed ------------------------------------------------------------------------------------

LIST_MS = 2_000


def test_list_and_search_under_row_level_security_on_the_large_seed(postgres: Postgres) -> None:
    """The CI list and the search as a scoped caller of Demo Finance: the policy is computed once (an InitPlan) and
    both stay fast. Set CAIRN_RLS_EXPLAIN to a file name to keep the plans (docs/data-access.md rule 7)."""
    url = _new_database(postgres, "rls_large")
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url) as conn:
        orgs = conn.execute(
            b"select array_agg(id)::text from party.party where kind = 'organization' "
            b"and (external_id = 'demo-org-finance' or shared_read)"
        ).fetchone()
        assert orgs is not None
        expected = conn.execute(
            b"select count(*) from cmdb.ci where deleted_at is null and org_id = any (%s::uuid[])", (orgs[0],)
        ).fetchone()
        conn.execute(b"select set_config('cairn.read_orgs', %s, true)", (orgs[0],))
        conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
        conn.execute(b"set local role cairn_scoped")
        plans = []
        for label, params in (
            ("list", {"q": None, "class": None, "limit": 50, "offset": 0}),
            ("search", {"q": "billing", "class": None, "limit": 50, "offset": 0}),
        ):
            conn.execute(store.LIST_CIS.encode(), params).fetchone()  # warm
            start = time.perf_counter()
            row = conn.execute(store.LIST_CIS.encode(), params).fetchone()
            elapsed_ms = (time.perf_counter() - start) * 1000
            assert row is not None and elapsed_ms < LIST_MS, (label, elapsed_ms)
            if label == "list":
                assert row[0]["total"] == expected[0]  # type: ignore[index]
            plan = "\n".join(
                r[0] for r in conn.execute(b"explain (analyze, buffers) " + store.LIST_CIS.encode(), params).fetchall()
            )
            assert re.search(r"InitPlan", plan), plan
            plans.append(f"-- {label} as a scoped caller of Demo Finance ({elapsed_ms:.1f} ms)\n{plan}\n")
    out = os.environ.get("CAIRN_RLS_EXPLAIN")
    if out:
        Path(out).write_text("\n".join(plans), encoding="utf-8")


# --- Writes as a scoped caller ---------------------------------------------------------------------------------------


def test_a_scoped_caller_still_writes_in_scope_and_integrity_rules_see_every_row(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    headers = {"X-Change-Reason": "rls writes"}

    async def scenario(api: Api) -> None:
        new = ok(await api("POST", "/cis", token=alma, headers=headers,
                           body={"class": "application", "name": "alpha-new", "lifecycle": "active"}), 201)  # fmt: skip
        assert new["organization_id"] == e.retail and new["organization_name"] == "Alpha Retail"
        changed = ok(await api("PATCH", f"/cis/{new['id']}", token=alma, headers=headers,
                               body={"name": "alpha-new-2", "row_version": new["row_version"]}))  # fmt: skip
        assert changed["name"] == "alpha-new-2"
        link = {"rel_type": "depends_on", "source_id": new["id"], "target_id": e.alpha_app}
        rel = ok(await api("POST", "/relationships", token=alma, headers=headers, body=link), 201)
        history = items(await api("GET", f"/cis/{new['id']}/history", token=alma))
        assert {"ci", "relationship"} <= {str(v["kind"]) for v in history}
        assert (await api("DELETE", f"/relationships/{rel['id']}", token=alma, headers=headers)).status == 204
        # alpha-app2 depends on zeta-app (hidden): deleting it deletes that relationship too.
        assert (await api("DELETE", f"/cis/{e.alpha_app2}", token=alma, headers=headers)).status == 204
        csv = "class,name\napplication,alpha-csv\n"
        result = ok(await api("POST", "/imports/cis?apply=true", token=alma, body=csv, headers=headers))
        assert result["created"] == 1

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select deleted_at is not null from cmdb.ci_rel where id = %s", e.zeta_rels[2]) is True
    assert scalar(database, "select org_id::text from cmdb.ci where name = 'alpha-csv'") == e.retail


def test_a_scoped_importer_writes_parties_in_scope_only(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "importer")
    headers = {"X-Change-Reason": "rls parties"}

    async def scenario(api: Api) -> None:
        # Organizations are changed by administrators only (see tests/test_tenancy_rls_review.py).
        reply = await api("POST", "/organizations", token=alma, headers=headers,
                          body={"name": "Alpha Shop", "parent_id": e.retail})  # fmt: skip
        assert reply.status == 403, reply.body
        shop = ok(await api("POST", "/organizations", token=token(key, "ada", "admin"), headers=headers,
                            body={"name": "Alpha Shop", "parent_id": e.retail}), 201)  # fmt: skip
        assert shop["parent_id"] == e.retail
        assert (await api("GET", f"/organizations/{shop['id']}", token=alma)).status == 200
        reply = await api("POST", "/teams", token=alma, headers=headers,
                          body={"name": "Sneaky", "organization_id": e.health})  # fmt: skip
        assert reply.status == 422 and as_dict(reply.body)["detail"] == "unknown organization"
        reply = await api("POST", "/people", token=alma, headers=headers,
                          body={"name": "New Person", "organization_id": e.retail, "manager_id": e.zelda})  # fmt: skip
        assert reply.status == 422 and as_dict(reply.body)["detail"] == "unknown manager"
        reply = await api("POST", f"/teams/{e.alpha_team}/members", token=alma, headers=headers,
                          body={"person_id": e.zelda})  # fmt: skip
        assert reply.status in (409, 422) and "zeta" not in json.dumps(reply.body).lower()
        assert (await api("POST", f"/teams/{e.zeta_team}/members", token=alma, headers=headers,
                          body={"person_id": e.alma})).status == 404  # fmt: skip
        # The rules of the party module still apply (run as the owner).
        ok(await api("POST", "/people", token=alma, headers=headers,
                     body={"name": "Shop Person", "organization_id": shop["id"]}), 201)  # fmt: skip
        reply = await api("DELETE", f"/organizations/{shop['id']}", token=alma, headers=headers)
        assert reply.status == 403, reply.body

    run(oidc(database), scenario, FakeIssuer([key]))
