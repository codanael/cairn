"""Lifecycle transitions, retired items hidden by default, and deleted items with restore (roadmap 3.6, ADR 0026,
migration 0031).

Administrators say which changes of lifecycle the items of a class may make; the rules of a class hold for its
subclasses, the nearest class with rules wins, and with no rules every change is allowed. The database refuses any
other change for every writer. Items in an obsolete state (Retired, Disposed) are left out of the list, the search
and the duplicates report unless asked for, and still open by their id. A deleted item comes back with `POST
/cis/{id}/restore`: it needs the right to delete, its values must still be free under the uniqueness rules, and its
relationships come back unless a rule refuses them now.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import time
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run
from test_tenancy_rls import build

ACTOR = {"X-Actor": "lena", "X-Change-Reason": "lifecycle test", "X-Change-Ticket": "CHG-36"}

# The usual way of an item: planned, then in stock, active, maintenance and back, retired, disposed.
HOST_RULES = [
    {"from": "planned", "to": "in_stock"},
    {"from": "in_stock", "to": "active"},
    {"from": "active", "to": "maintenance"},
    {"from": "maintenance", "to": "active"},
    {"from": "active", "to": "retired"},
    {"from": "retired", "to": "disposed"},
]
GLOBAL_RULES = [
    {"from": "planned", "to": "active"},
    {"from": "active", "to": "retired"},
    {"from": "retired", "to": "disposed"},
]


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("lifecycle-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"lifecycle_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def token(key: TestKey, user: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body) if reply.body is not None else {}


def rows(reply: Answer) -> list[dict[str, object]]:
    assert reply.status == 200, (reply.status, reply.body)
    assert isinstance(reply.body, list), reply.body
    return [as_dict(x) for x in reply.body]


def refused(reply: Answer, code: int, *words: str) -> str:
    assert reply.status == code, (reply.status, reply.body)
    text = json.dumps(reply.body)
    for word in words:
        assert word in text, (word, text)
    return text


def names(reply: Answer) -> set[str]:
    page = ok(reply)
    found = page["items"]
    assert isinstance(found, list)
    return {str(as_dict(x)["name"]) for x in found}


def scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return row[0]


async def new_ci(api: Api, cls: str, name: str, lifecycle: str = "planned", tok: str | None = None, **f: object) -> str:
    body = {"class": cls, "name": name, "lifecycle": lifecycle, **f}
    return str(ok(await api("POST", "/cis", body=body, headers=ACTOR, token=tok), 201)["id"])


async def move(api: Api, ci: str, lifecycle: str, tok: str | None = None) -> Answer:
    return await api("PATCH", f"/cis/{ci}", body={"lifecycle": lifecycle}, headers=ACTOR, token=tok)


async def set_rules(api: Api, cls: str, rules: list[dict[str, str]], tok: str | None = None) -> Answer:
    return await api("PUT", f"/lifecycle-transitions/{cls}", body={"transitions": rules}, headers=ACTOR, token=tok)


async def link(api: Api, rel_type: str, source: str, target: str) -> str:
    body = {"rel_type": rel_type, "source_id": source, "target_id": target}
    return str(ok(await api("POST", "/relationships", body=body, headers=ACTOR), 201)["id"])


async def related(api: Api, ci: str) -> set[str]:
    return {str(as_dict(r["ci"])["name"]) for r in rows(await api("GET", f"/cis/{ci}/relationships"))}


# --- AC1: allowed transitions, per class with inheritance ------------------------------------------------------------


def test_ac1_without_rules_every_change_is_allowed_and_rules_follow_the_class_tree(database: str) -> None:
    async def scenario(api: Api) -> None:
        free = ok(await api("GET", "/classes/server/lifecycle-transitions"))
        assert free == {"class": "server", "defined_on": None, "transitions": []}
        s0 = await new_ci(api, "server", "srv-free")
        ok(await move(api, s0, "disposed"))  # no rules: as before
        ok(await move(api, s0, "planned"))

        assert ok(await set_rules(api, "ci", GLOBAL_RULES))["class"] == "ci"
        host = ok(await set_rules(api, "host", HOST_RULES))
        assert host["class_label"] == "Host" and len(host["transitions"]) == 6  # type: ignore[arg-type]
        assert ok(await api("GET", "/classes/server/lifecycle-transitions"))["defined_on"] == "host"
        assert ok(await api("GET", "/classes/application/lifecycle-transitions"))["defined_on"] == "ci"
        listed = rows(await api("GET", "/lifecycle-transitions"))
        assert [r["class"] for r in listed] == ["ci", "host"]  # parents first

        # A server follows the rules of Host: planned -> in stock -> active.
        srv = await new_ci(api, "server", "srv-1")
        refused(await move(api, srv, "active"), 422, "cannot go from Planned to Active", "may go to In stock")
        ok(await move(api, srv, "in_stock"))
        ok(await move(api, srv, "active"))
        ok(await move(api, srv, "maintenance"))
        ok(await move(api, srv, "active"))
        # Keeping the state is always allowed, and other fields still change.
        ok(await api("PATCH", f"/cis/{srv}", body={"name": "srv-1b", "lifecycle": "active"}, headers=ACTOR))

        # An application follows the root class: planned -> active, but not back.
        app = await new_ci(api, "application", "app-1")
        ok(await move(api, app, "active"))
        refused(await move(api, app, "planned"), 422, "from Active, items of class Configuration item may go to")
        # A new item may start in any state; a disposed one cannot leave it.
        gone = await new_ci(api, "application", "app-gone", "disposed")
        refused(await move(api, gone, "active"), 422, "cannot leave Disposed")

        # The history of the item has the changes of lifecycle.
        versions = rows(await api("GET", f"/cis/{srv}/history"))
        assert {"lifecycle": ["in_stock", "active"]} in [v["diff"] for v in versions]

        # Without its own rules, Host follows the root class again.
        assert ok(await set_rules(api, "host", []))["transitions"] == []
        assert ok(await api("GET", "/classes/server/lifecycle-transitions"))["defined_on"] == "ci"
        srv2 = await new_ci(api, "server", "srv-2")
        ok(await move(api, srv2, "active"))

    run(open_mode(database), scenario)


def test_ac1_the_database_refuses_a_change_from_any_writer(database: str) -> None:
    async def scenario(api: Api) -> None:
        ok(await set_rules(api, "ci", GLOBAL_RULES))
        await new_ci(api, "server", "srv-sql")

    run(open_mode(database), scenario)
    with psycopg.connect(database) as conn, pytest.raises(psycopg.Error) as caught:
        conn.execute(b"select cmdb.begin_change('dba')")
        conn.execute(b"update cmdb.ci set lifecycle = 'disposed' where name = 'srv-sql'")
    assert caught.value.sqlstate == "CMD01"
    assert "cannot go from Planned to Disposed" in str(caught.value.diag.message_primary)


def test_ac1_bad_rules_are_refused(database: str) -> None:
    async def scenario(api: Api) -> None:
        refused(await set_rules(api, "server", [{"from": "planned", "to": "gone"}]), 422, "unknown lifecycle state")
        refused(await set_rules(api, "server", [{"from": "active", "to": "active"}]), 422, "another state")
        refused(await set_rules(api, "nope", GLOBAL_RULES), 404)
        refused(await api("PUT", "/lifecycle-transitions/server", body={"transitions": [{"to": "x"}]}), 422)
        assert (await api("GET", "/classes/nope/lifecycle-transitions")).status == 404
        assert rows(await api("GET", "/lifecycle-transitions")) == []

    run(open_mode(database), scenario)


# --- AC2: the rules are part of the metamodel ------------------------------------------------------------------------


def test_ac2_only_administrators_change_the_rules_and_the_data_model_history_keeps_them(
    database: str, key: TestKey
) -> None:
    admin = token(key, "ada", "admin")
    owner = token(key, "pat", "product-owner")

    async def scenario(api: Api) -> None:
        before = ok(await api("GET", "/metamodel", token=admin))["version"]
        refused(await set_rules(api, "host", HOST_RULES, owner), 403, "only an administrator")
        ok(await set_rules(api, "host", HOST_RULES, admin))
        ok(await set_rules(api, "host", HOST_RULES[:5], admin))  # retired -> disposed removed
        after = ok(await api("GET", "/metamodel", token=admin))["version"]
        assert isinstance(before, int) and isinstance(after, int) and after > before
        changes = rows(await api("GET", "/metamodel/history?limit=20", token=owner))
        ours = [c for c in changes if c["kind"] == "lifecycle_transition"]
        assert len(ours) == 7
        items = {(c["item"], c["op"]) for c in ours}
        assert ("host: planned to in_stock", "I") in items and ("host: retired to disposed", "D") in items
        assert all(as_dict(c["change_set"])["actor"] == "ada" for c in ours)
        # Every role reads them.
        assert [r["class"] for r in rows(await api("GET", "/lifecycle-transitions", token=owner))] == ["host"]

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC3: the CSV import checks the transitions ----------------------------------------------------------------------


def test_ac3_csv_rows_that_break_a_rule_are_errors_of_the_row(database: str) -> None:
    async def scenario(api: Api) -> None:
        ok(await set_rules(api, "ci", GLOBAL_RULES))
        await new_ci(api, "application", "csv-a")
        await new_ci(api, "application", "csv-b")
        csv = "class,name,lifecycle\napplication,csv-a,active\napplication,csv-b,disposed\napplication,csv-c,retired\n"
        result = ok(await api("POST", "/imports/cis", body=csv, headers=ACTOR))
        lines = {as_dict(r)["line"]: as_dict(r) for r in result["rows"]}  # type: ignore[attr-defined]
        assert lines[2]["action"] == "update"
        assert lines[3]["action"] == "error"
        assert "cannot go from Planned to Disposed" in str(lines[3]["messages"])
        assert lines[4]["action"] == "create"  # a new item may start in any state

    run(open_mode(database), scenario)


# --- AC4: retired items are hidden by default ------------------------------------------------------------------------


def test_ac4_obsolete_items_are_left_out_of_the_list_the_search_and_the_duplicates(database: str) -> None:
    async def scenario(api: Api) -> None:
        states = {str(s["code"]): s for s in rows(await api("GET", "/lifecycle-states"))}
        assert states["retired"]["is_obsolete"] is True and states["disposed"]["is_obsolete"] is True
        assert states["active"]["is_obsolete"] is False and states["maintenance"]["is_obsolete"] is False

        serial = [{"kind": "serial_number", "value": "OB-1"}]
        new = await new_ci(api, "server", "ob-new", "active", identifiers=serial)
        old = await new_ci(api, "server", "ob-old", "retired", identifiers=serial)
        await new_ci(api, "server", "ob-scrap", "disposed")

        assert names(await api("GET", "/cis?q=ob-")) == {"ob-new"}
        assert names(await api("GET", "/cis?q=ob-&include_obsolete=true")) == {"ob-new", "ob-old", "ob-scrap"}
        assert names(await api("GET", "/cis?class=server&include_obsolete=false")) == {"ob-new"}
        assert ok(await api("GET", "/cis?q=ob-"))["total"] == 1
        # Still reachable by its id.
        assert ok(await api("GET", f"/cis/{old}"))["lifecycle"] == "retired"

        def pair_names(report: dict[str, object]) -> set[frozenset[str]]:
            found = report["pairs"]
            assert isinstance(found, list)
            return {frozenset((str(as_dict(p)["a"]["name"]), str(as_dict(p)["b"]["name"]))) for p in found}

        assert frozenset(("ob-new", "ob-old")) not in pair_names(ok(await api("GET", "/reports/duplicates")))
        both = pair_names(ok(await api("GET", "/reports/duplicates?include_obsolete=true")))
        assert frozenset(("ob-new", "ob-old")) in both

        # Back in service: listed again.
        ok(await move(api, old, "active"))
        assert names(await api("GET", "/cis?q=ob-")) == {"ob-new", "ob-old"}
        assert new

    run(open_mode(database), scenario)


# --- AC5: deleted items and restore ----------------------------------------------------------------------------------


def test_ac5_deleted_items_are_listed_and_restored_with_their_relationships(database: str) -> None:
    async def scenario(api: Api) -> None:
        db = await new_ci(api, "database_instance", "del-db", "active")
        app = await new_ci(api, "application", "del-app", "active")
        live = await new_ci(api, "application", "del-live", "active")
        await link(api, "depends_on", app, db)
        await link(api, "depends_on", live, db)
        headers = {**ACTOR, "X-Change-Reason": "moved to the cloud"}
        assert (await api("DELETE", f"/cis/{app}", headers=headers)).status == 204
        assert await related(api, db) == {"del-live"}

        page = ok(await api("GET", "/deleted-cis"))
        items = [as_dict(i) for i in page["items"]]  # type: ignore[attr-defined]
        assert [i["name"] for i in items] == ["del-app"] and page["total"] == 1
        assert items[0]["deleted_by"] == "lena" and items[0]["reason"] == "moved to the cloud"
        assert items[0]["class"] == "application" and items[0]["organization_name"] == "IT department"
        assert names(await api("GET", "/deleted-cis?q=DEL-A&class=application")) == {"del-app"}
        assert names(await api("GET", "/deleted-cis?class=server")) == set()
        assert (await api("GET", "/deleted-cis?class=nope")).status == 422

        result = ok(await api("POST", f"/cis/{app}/restore", headers=ACTOR))
        assert result == {"id": app, "relationships_restored": 1, "relationships_not_restored": []}
        assert ok(await api("GET", f"/cis/{app}"))["deleted_at"] is None
        assert await related(api, app) == {"del-db"}
        assert names(await api("GET", "/deleted-cis")) == set()
        # The history shows the restore of the item and of its relationship, in one change set.
        versions = rows(await api("GET", f"/cis/{app}/history"))
        back = [
            v
            for v in versions
            if v["op"] == "U" and "deleted_at" in as_dict(v["diff"]) and as_dict(v["diff"])["deleted_at"][1] is None  # type: ignore[index]
        ]
        assert {v["kind"] for v in back} == {"ci", "relationship"}
        assert len({as_dict(v["change_set"])["id"] for v in back}) == 1

        refused(await api("POST", f"/cis/{app}/restore", headers=ACTOR), 409, "not deleted")
        refused(await api("POST", "/cis/00000000-0000-4000-8000-000000000000/restore", headers=ACTOR), 404)

    run(open_mode(database), scenario)


def test_ac5_restore_checks_the_uniqueness_rules_again(database: str) -> None:
    async def scenario(api: Api) -> None:
        body = {"class": "server", "attribute": "name", "scope": "global"}
        ok(await api("POST", "/uniqueness-rules", body=body, headers=ACTOR), 201)
        old = await new_ci(api, "server", "web-1", "active")
        assert (await api("DELETE", f"/cis/{old}", headers=ACTOR)).status == 204
        # A deleted item gives its values back (ADR 0023): a new one takes the name.
        await new_ci(api, "server", "WEB-1", "active")
        refused(await api("POST", f"/cis/{old}/restore", headers=ACTOR), 409, "already used by", "WEB-1")
        assert ok(await api("GET", f"/cis/{old}"))["deleted_at"] is not None

    run(open_mode(database), scenario)


def test_ac5_a_relationship_a_rule_refuses_now_stays_deleted_and_is_listed(database: str) -> None:
    async def scenario(api: Api) -> None:
        vm = await new_ci(api, "virtual_machine", "rel-vm", "active")
        old_host = await new_ci(api, "server", "rel-esx-1", "active")
        new_host = await new_ci(api, "server", "rel-esx-2", "active")
        rack_room = await new_ci(api, "room", "rel-room", "active")
        await link(api, "runs_on", vm, old_host)
        await link(api, "located_in", old_host, rack_room)
        assert (await api("DELETE", f"/cis/{old_host}", headers=ACTOR)).status == 204
        await link(api, "runs_on", vm, new_host)  # a VM runs on one server at most

        result = ok(await api("POST", f"/cis/{old_host}/restore", headers=ACTOR))
        assert result["relationships_restored"] == 1
        not_back = [as_dict(r) for r in result["relationships_not_restored"]]  # type: ignore[attr-defined]
        assert len(not_back) == 1
        assert not_back[0]["rel_type"] == "runs_on" and not_back[0]["direction"] == "incoming"
        assert as_dict(not_back[0]["ci"])["name"] == "rel-vm" and "at most 1" in str(not_back[0]["reason"])
        assert await related(api, old_host) == {"rel-room"}
        assert await related(api, vm) == {"rel-esx-2"}

    run(open_mode(database), scenario)


def test_ac5_a_relationship_to_a_deleted_item_stays_deleted(database: str) -> None:
    async def scenario(api: Api) -> None:
        db = await new_ci(api, "database_instance", "pair-db", "active")
        app = await new_ci(api, "application", "pair-app", "active")
        await link(api, "depends_on", app, db)
        assert (await api("DELETE", f"/cis/{db}", headers=ACTOR)).status == 204
        assert (await api("DELETE", f"/cis/{app}", headers=ACTOR)).status == 204
        # The link was deleted with the database, not with the application.
        assert ok(await api("POST", f"/cis/{app}/restore", headers=ACTOR))["relationships_restored"] == 0
        assert ok(await api("POST", f"/cis/{db}/restore", headers=ACTOR))["relationships_restored"] == 1

    run(open_mode(database), scenario)


def test_ac5_a_relationship_left_deleted_is_restored_alone_later(database: str) -> None:
    async def scenario(api: Api) -> None:
        db = await new_ci(api, "database_instance", "later-db", "active")
        app = await new_ci(api, "application", "later-app", "active")
        rel = await link(api, "depends_on", app, db)
        assert (await api("DELETE", f"/cis/{app}", headers=ACTOR)).status == 204
        assert (await api("DELETE", f"/cis/{db}", headers=ACTOR)).status == 204

        # The link was deleted with the application; its other end is deleted now: listed, left deleted.
        result = ok(await api("POST", f"/cis/{app}/restore", headers=ACTOR))
        assert result["relationships_restored"] == 0
        not_back = [as_dict(r) for r in result["relationships_not_restored"]]  # type: ignore[attr-defined]
        assert [(r["id"], as_dict(r["ci"])["name"]) for r in not_back] == [(rel, "later-db")]
        assert "other end is deleted" in str(not_back[0]["reason"])
        refused(await api("POST", f"/relationships/{rel}/restore", headers=ACTOR), 422, "later-db", "restore the item")

        # The database comes back without it (the link was not deleted with the database), then the link alone.
        assert ok(await api("POST", f"/cis/{db}/restore", headers=ACTOR))["relationships_restored"] == 0
        back = ok(await api("POST", f"/relationships/{rel}/restore", headers=ACTOR))
        assert back["id"] == rel and back["deleted_at"] is None and back["rel_type"] == "depends_on"
        assert await related(api, app) == {"later-db"}
        restored = [
            v
            for v in rows(await api("GET", f"/cis/{app}/history"))
            if v["kind"] == "relationship" and v["op"] == "U" and as_dict(v["diff"])["deleted_at"][1] is None  # type: ignore[index]
        ]
        assert len(restored) == 1 and as_dict(restored[0]["change_set"])["actor"] == "lena"

        refused(await api("POST", f"/relationships/{rel}/restore", headers=ACTOR), 409, "not deleted")
        refused(await api("POST", "/relationships/00000000-0000-4000-8000-000000000000/restore", headers=ACTOR), 404)

    run(open_mode(database), scenario)


def test_ac5_a_relationship_a_rule_refused_is_restored_once_the_rule_allows_it(database: str) -> None:
    async def scenario(api: Api) -> None:
        vm = await new_ci(api, "virtual_machine", "again-vm", "active")
        old_host = await new_ci(api, "server", "again-esx-1", "active")
        new_host = await new_ci(api, "server", "again-esx-2", "active")
        rel = await link(api, "runs_on", vm, old_host)
        assert (await api("DELETE", f"/cis/{old_host}", headers=ACTOR)).status == 204
        moved = await link(api, "runs_on", vm, new_host)

        result = ok(await api("POST", f"/cis/{old_host}/restore", headers=ACTOR))
        assert [as_dict(r)["id"] for r in result["relationships_not_restored"]] == [rel]  # type: ignore[attr-defined]
        # The same rules as adding it: the VM runs on one server at most.
        refused(await api("POST", f"/relationships/{rel}/restore", headers=ACTOR), 422, "at most 1")
        assert (await api("DELETE", f"/relationships/{moved}", headers=ACTOR)).status == 204
        assert ok(await api("POST", f"/relationships/{rel}/restore", headers=ACTOR))["deleted_at"] is None
        assert await related(api, vm) == {"again-esx-1"}

    run(open_mode(database), scenario)


# --- AC6: rights and tenancy -----------------------------------------------------------------------------------------


def test_ac6_restore_needs_the_right_to_delete_and_respects_the_read_scope(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    alma_importer = token(key, "alma", "importer")  # same person and scope, no right to delete
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('sql', 'test setup')")
        conn.execute(b"update cmdb.ci set deleted_at = now() where id = %s", (e.zeta_inst,))

    async def scenario(api: Api) -> None:
        # alpha-app2 depends on zeta-app, which unit A may not read.
        assert (await api("DELETE", f"/cis/{e.alpha_app2}", token=alma)).status == 204
        listed = await api("GET", "/deleted-cis", token=alma)
        assert names(listed) == {"alpha-app2"}
        assert "zeta" not in json.dumps(listed.body).lower()

        refused(await api("POST", f"/cis/{e.alpha_app2}/restore", token=alma_importer), 403, "deleting")
        assert (await api("POST", f"/cis/{e.zeta_inst}/restore", token=alma)).status == 404  # hidden: unknown

        reply = await api("POST", f"/cis/{e.alpha_app2}/restore", token=alma)
        assert ok(reply) == {"id": e.alpha_app2, "relationships_restored": 0, "relationships_not_restored": []}
        assert "zeta" not in json.dumps(reply.body).lower()

        # Under row level security the rules are read too.
        ok(await set_rules(api, "ci", GLOBAL_RULES, token(key, "ada", "admin")))
        refused(await set_rules(api, "ci", [], alma), 403)
        refused(await move(api, e.alpha_app, "planned", alma), 422, "cannot go from Active to Planned")
        ok(await move(api, e.alpha_app, "retired", alma))
        assert "alpha-app" not in names(await api("GET", "/cis?q=alpha", token=alma))

    run(oidc(database), scenario, FakeIssuer([key]))
    # The link to the item unit A may not read stays deleted: someone who reads both may restore it.
    assert scalar(database, "select count(*) from cmdb.ci_rel where deleted_at is null and source_ci_id = %s",
                  e.alpha_app2) == 0  # fmt: skip
    assert scalar(database, "select deleted_at is not null from cmdb.ci where id = %s", e.zeta_inst) is True


def test_ac6_a_relationship_a_scoped_restore_skips_is_restored_by_an_administrator(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    ada = token(key, "ada", "admin")
    hidden = e.zeta_rels[2]  # alpha-app2 depends on zeta-app, which unit A may not read

    async def scenario(api: Api) -> None:
        assert (await api("DELETE", f"/cis/{e.alpha_app2}", token=alma)).status == 204
        reply = await api("POST", f"/cis/{e.alpha_app2}/restore", token=alma)
        assert ok(reply)["relationships_not_restored"] == []  # the hidden link is not named
        # Unit A cannot restore it, nor learn that it exists: the same answer as an unknown id.
        hidden_reply = await api("POST", f"/relationships/{hidden}/restore", token=alma)
        unknown = await api("POST", "/relationships/00000000-0000-4000-8000-000000000000/restore", token=alma)
        assert hidden_reply.status == unknown.status == 404 and hidden_reply.body == unknown.body
        assert "zeta" not in json.dumps(hidden_reply.body).lower()

        # An administrator reads both ends, finds the link in the history of the item, and restores it alone.
        versions = rows(await api("GET", f"/cis/{e.alpha_app2}/history", token=ada))
        assert hidden in {v["entity_id"] for v in versions if v["kind"] == "relationship"}
        back = ok(await api("POST", f"/relationships/{hidden}/restore", token=ada))
        assert back["deleted_at"] is None and back["target_id"] == e.zeta_app

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select deleted_at is null from cmdb.ci_rel where id = %s", hidden) is True
