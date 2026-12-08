"""Organizations (a tree), teams and people (roadmap 2.1 and 2.2, ADR 0015): the `party` module.

They are not CIs. The database refuses cycles in the organization tree and in the manager chain, keeps every version
with its change set, and lets only `admin` and `importer` write (CMD03, 403). The API deactivates instead of deleting
and answers 409 on a stale `row_version`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import threading
import time
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from cairn import demo, migrate
from cairn.config import Settings
from cairn.db import http_error
from cairn.telemetry import Telemetry
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("party-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"party_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def token(key: TestKey, *roles: str, user: str = "ana") -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, reply.body
    return as_dict(reply.body)


def items(reply: Answer) -> list[dict[str, object]]:
    assert reply.status == 200, reply.body
    assert isinstance(reply.body, list)
    return [as_dict(v) for v in reply.body]


def names(rows: object) -> list[object]:
    assert isinstance(rows, list)
    return [as_dict(r)["name"] for r in rows]


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


ACTOR = {"X-Actor": "olga", "X-Change-Reason": "set up the org chart", "X-Cairn-Origin": "ui"}


async def org(api: Api, name: str, parent: object = None) -> str:
    body = ok(await api("POST", "/organizations", body={"name": name, "parent_id": parent}, headers=ACTOR), 201)
    return str(body["id"])


async def team(api: Api, name: str, organization: str) -> str:
    body = ok(await api("POST", "/teams", body={"name": name, "organization_id": organization}, headers=ACTOR), 201)
    return str(body["id"])


async def person(api: Api, name: str, **fields: object) -> str:
    body = ok(await api("POST", "/people", body={"name": name, **fields}, headers=ACTOR), 201)
    return str(body["id"])


# --- AC1: organizations as a tree ------------------------------------------------------------------------------------


def test_ac1_organizations_form_a_tree_read_depth_first(database: str) -> None:
    async def scenario(api: Api) -> None:
        root = await org(api, "Group")
        it = await org(api, "IT", root)
        await org(api, "Finance", root)
        infra = await org(api, "Infrastructure", it)
        await team(api, "Linux", infra)
        await person(api, "Pat Sample", organization_id=infra)

        tree = items(await api("GET", "/organizations/tree"))
        assert [(n["name"], n["depth"]) for n in tree] == [
            ("Group", 0),
            ("Finance", 1),
            ("IT", 1),
            ("Infrastructure", 2),
        ]
        node = next(n for n in tree if n["id"] == infra)
        assert node["parent_id"] == it and node["teams"] == 1 and node["people"] == 1 and node["children"] == 0
        assert next(n for n in tree if n["id"] == root)["children"] == 2

        detail = ok(await api("GET", f"/organizations/{infra}"))
        assert names(detail["ancestors"]) == ["Group", "IT"]
        assert names(detail["teams"]) == ["Linux"] and detail["people_count"] == 1
        assert names(ok(await api("GET", f"/organizations/{root}"))["children"]) == ["Finance", "IT"]
        assert (await api("GET", "/organizations/00000000-0000-4000-8000-000000000000")).status == 404

    run(open_mode(database), scenario)


def test_ac1_a_cycle_in_the_tree_is_refused(database: str) -> None:
    async def scenario(api: Api) -> None:
        root = await org(api, "Group")
        it = await org(api, "IT", root)
        infra = await org(api, "Infrastructure", it)
        for parent in (infra, root):
            reply = await api("PATCH", f"/organizations/{root}", body={"parent_id": parent}, headers=ACTOR)
            assert reply.status == 422, reply.body
            assert "cannot be placed under itself" in as_dict(reply.body)["detail"]
        # A real move works, and a move to the top too.
        moved = ok(await api("PATCH", f"/organizations/{infra}", body={"parent_id": root}, headers=ACTOR))
        assert moved["parent_id"] == root and moved["row_version"] == 2
        assert (
            ok(await api("PATCH", f"/organizations/{infra}", body={"parent_id": None}, headers=ACTOR))["parent_id"]
            is None
        )
        # A team or a person is not a parent.
        linux = await team(api, "Linux", it)
        reply = await api("POST", "/organizations", body={"name": "Sub", "parent_id": linux}, headers=ACTOR)
        assert reply.status == 422 and "only belong to an organization" in as_dict(reply.body)["detail"]
        # Siblings have different names; the same name elsewhere is fine.
        assert (
            await api("POST", "/organizations", body={"name": "it", "parent_id": root}, headers=ACTOR)
        ).status == 409
        await org(api, "IT", infra)

    run(open_mode(database), scenario)


def _make_orgs(url: str) -> tuple[str, str]:
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        a = conn.execute(b"insert into party.party (kind, name) values ('organization', 'A') returning id").fetchone()
        b = conn.execute(b"insert into party.party (kind, name) values ('organization', 'B') returning id").fetchone()
    assert a is not None and b is not None
    return str(a[0]), str(b[0])


MOVE = b"update party.party set parent_id = %s where id = %s"


def test_ac1_two_moves_at_the_same_time_cannot_build_a_cycle(database: str) -> None:
    a, b = _make_orgs(database)
    errors: list[str] = []
    with psycopg.connect(database) as first:
        first.execute(b"select cmdb.begin_change('first')")
        first.execute(MOVE, (b, a))  # A under B, not committed yet: it holds the tree lock

        def second() -> None:
            try:
                with psycopg.connect(database) as conn:
                    conn.execute(b"select cmdb.begin_change('second')")
                    conn.execute(MOVE, (a, b))  # B under A: waits for the first, then sees the cycle
            except psycopg.Error as exc:
                errors.append(f"{exc.sqlstate} {exc.diag.message_primary}")

        thread = threading.Thread(target=second)
        thread.start()
        time.sleep(0.5)
        assert thread.is_alive(), "the second move did not wait for the first"
        first.commit()
    thread.join(timeout=10)
    assert errors and errors[0].startswith("CMD01 an organization cannot be placed under itself")


def _at_once(url: str, *moves: tuple[bytes, tuple[object, ...]]) -> list[str | None]:
    """Run each statement in its own transaction, all released together by a barrier; the SQLSTATE of each (None when
    it committed)."""
    barrier = threading.Barrier(len(moves))
    results: list[str | None] = [None] * len(moves)

    def run_one(i: int) -> None:
        sql, params = moves[i]
        try:
            with psycopg.connect(url) as conn:
                conn.execute(b"select cmdb.begin_change('race')")
                barrier.wait(timeout=10)
                conn.execute(sql, params)
        except psycopg.Error as exc:
            results[i] = exc.sqlstate

    threads = [threading.Thread(target=run_one, args=(i,)) for i in range(len(moves))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads)
    return results


def _new_org(url: str, name: str, parent: str | None = None) -> str:
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        row = conn.execute(
            b"insert into party.party (kind, name, parent_id) values ('organization', %s, %s) returning id",
            (name, parent),
        ).fetchone()
    assert row is not None
    return str(row[0])


def test_ac1_two_opposite_moves_released_together_never_deadlock(database: str) -> None:
    # A under B and B under A at the same instant: one move wins, the other sees the cycle (CMD01, 422). Before the
    # fix, each took a row lock on the other's parent and PostgreSQL killed one with a deadlock (40P01, a 500).
    for round_ in range(8):
        a, b = _new_org(database, f"A{round_}"), _new_org(database, f"B{round_}")
        results = _at_once(database, (MOVE, (b, a)), (MOVE, (a, b)))
        assert "40P01" not in results and "40001" not in results, results
        assert sorted(results, key=str) == ["CMD01", None], results


def test_ac1_a_move_under_an_organization_and_its_deactivation_at_once(database: str) -> None:
    # Never both: an active organization under an inactive one.
    for round_ in range(8):
        parent, child = _new_org(database, f"P{round_}"), _new_org(database, f"C{round_}")
        results = _at_once(
            database,
            (MOVE, (parent, child)),
            (b"update party.party set active = false where id = %s", (parent,)),
        )
        assert "40P01" not in results, results
        assert sorted(results, key=str) == ["CMD01", None], results
        with psycopg.connect(database) as conn:
            row = conn.execute(
                b"select p.active, coalesce(c.parent_id = p.id, false) from party.party p, party.party c"
                b" where p.id = %s and c.id = %s",
                (parent, child),
            ).fetchone()
        assert row in ((True, True), (False, False)), row


def test_ac1_the_database_refuses_bad_parents_without_the_api(database: str) -> None:
    a, _ = _make_orgs(database)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('t')")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(MOVE, (a, a))
    assert caught.value.sqlstate == "CMD01"
    with psycopg.connect(database) as conn, pytest.raises(psycopg.Error) as caught:
        conn.execute(b"select cmdb.begin_change('t')")
        conn.execute(b"insert into party.party (kind, name) values ('team', 'no organization')")
    assert caught.value.sqlstate == "23514"  # a team needs an organization
    with psycopg.connect(database) as conn, pytest.raises(psycopg.Error) as caught:
        conn.execute(b"update party.party set name = 'no change set' where id = %s", (a,))
    assert caught.value.sqlstate == "CMD01"  # every write needs a change set


# --- AC2: teams, people, managers, memberships ----------------------------------------------------------------------


def test_ac2_people_with_teams_manager_and_reports(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await org(api, "IT")
        linux = await team(api, "Linux", it)
        dba = await team(api, "Databases", it)
        boss = await person(api, "Ada Sample", email="ada@demo.invalid", organization_id=it)
        ben = await person(
            api,
            "Ben Example",
            email="ben@demo.invalid",
            username="bexample",
            keycloak_subject="sub-ben",
            external_id="ldap-ben",
            organization_id=it,
            manager_id=boss,
        )
        added = ok(await api("POST", f"/teams/{linux}/members", body={"person_id": ben, "role": "lead"}), 201)
        assert added["role"] == "lead" and added["row_version"] == 1
        ok(await api("POST", f"/teams/{dba}/members", body={"person_id": ben}), 201)
        ok(await api("POST", f"/teams/{dba}/members", body={"person_id": boss}), 201)
        assert (await api("POST", f"/teams/{dba}/members", body={"person_id": boss})).status == 409

        detail = ok(await api("GET", f"/people/{ben}"))
        assert detail["email"] == "ben@demo.invalid" and detail["username"] == "bexample"
        assert detail["keycloak_subject"] == "sub-ben" and detail["external_id"] == "ldap-ben"
        assert as_dict(detail["organization"])["name"] == "IT"
        assert as_dict(detail["manager"]) == {"id": boss, "name": "Ada Sample", "active": True}
        teams = detail["teams"]
        assert isinstance(teams, list)
        assert [(as_dict(t["team"])["name"], t["role"], as_dict(t["organization"])["name"]) for t in teams] == [
            ("Databases", "member", "IT"),
            ("Linux", "lead", "IT"),
        ]
        assert names(ok(await api("GET", f"/people/{boss}"))["reports"]) == ["Ben Example"]

        team_detail = ok(await api("GET", f"/teams/{dba}"))
        members = team_detail["members"]
        assert isinstance(members, list)
        assert [as_dict(m["person"])["name"] for m in members] == ["Ada Sample", "Ben Example"]
        assert as_dict(team_detail["organization"])["id"] == it and team_detail["organization_id"] == it
        page = ok(await api("GET", f"/teams?organization={it}"))
        assert names(page["items"]) == ["Databases", "Linux"] and page["total"] == 2
        assert [as_dict(i)["members"] for i in page["items"]] == [2, 1]

        changed = ok(await api("PATCH", f"/teams/{linux}/members/{ben}", body={"role": "member", "row_version": 1}))
        assert changed["role"] == "member" and changed["row_version"] == 2
        assert (await api("DELETE", f"/teams/{linux}/members/{ben}", headers=ACTOR)).status == 204
        assert (await api("DELETE", f"/teams/{linux}/members/{ben}", headers=ACTOR)).status == 404
        left = ok(await api("GET", f"/people/{ben}"))["teams"]
        assert isinstance(left, list) and [as_dict(t["team"])["name"] for t in left] == ["Databases"]

    run(open_mode(database), scenario)


def test_ac2_search_people_by_part_of_the_name(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await org(api, "IT")
        await person(api, "Cleo Placeholder", organization_id=it)
        await person(api, "Dan Testcase")
        await person(api, "Eve 100%_Fictional")
        page = ok(await api("GET", "/people?q=PLACE"))
        assert names(page["items"]) == ["Cleo Placeholder"] and page["total"] == 1
        assert as_dict(as_dict(page["items"][0])["organization"])["name"] == "IT"
        assert names(ok(await api("GET", "/people?q=0%25_"))["items"]) == ["Eve 100%_Fictional"]
        assert names(ok(await api("GET", "/people?q=_"))["items"]) == ["Eve 100%_Fictional"]  # `_` is literal
        assert names(ok(await api("GET", f"/people?organization={it}"))["items"]) == ["Cleo Placeholder"]
        all_people = ok(await api("GET", "/people?limit=2"))
        assert all_people["total"] == 3 and len(all_people["items"]) == 2
        assert names(ok(await api("GET", "/teams?q=x"))["items"]) == []

    run(open_mode(database), scenario)


def test_ac2_a_cycle_of_managers_and_wrong_kinds_are_refused(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await org(api, "IT")
        linux = await team(api, "Linux", it)
        a = await person(api, "A Sample")
        b = await person(api, "B Sample", manager_id=a)
        c = await person(api, "C Sample", manager_id=b)
        for boss in (c, a):
            reply = await api("PATCH", f"/people/{a}", body={"manager_id": boss}, headers=ACTOR)
            assert reply.status == 422 and "managed by someone they manage" in as_dict(reply.body)["detail"], reply
        reply = await api("POST", "/people", body={"name": "D", "manager_id": linux}, headers=ACTOR)
        assert reply.status == 422 and as_dict(reply.body)["detail"] == "a manager must be a person"
        reply = await api("POST", "/teams", body={"name": "T", "organization_id": a}, headers=ACTOR)
        assert reply.status == 422 and "only belong to an organization" in as_dict(reply.body)["detail"]
        # An unknown team in the path is 404 (an organization is not a team); an unknown person in the body is 422.
        reply = await api("POST", f"/teams/{it}/members", body={"person_id": a})
        assert reply.status == 404 and as_dict(reply.body)["detail"] == "team not found"
        reply = await api("POST", "/teams/00000000-0000-4000-8000-000000000000/members", body={"person_id": a})
        assert reply.status == 404, reply.body
        reply = await api("POST", f"/teams/{linux}/members", body={"person_id": it})
        assert reply.status == 422 and as_dict(reply.body)["detail"] == "unknown person"
        assert (await api("PATCH", f"/teams/{linux}", body={"organization_id": None})).status == 422
        assert (await api("PATCH", f"/people/{a}", body={"name": None})).status == 422
        assert (await api("POST", "/people", body={"name": "   "})).status == 422
        assert (await api("POST", "/people", body={"name": "E", "email": "not an email"})).status == 422
        assert (await api("POST", "/people", body={"name": "E", "username": "a"})).status == 201
        assert (await api("POST", "/people", body={"name": "F", "username": "A"})).status == 409  # one account

    run(open_mode(database), scenario)


# --- AC3: deactivate, never delete -----------------------------------------------------------------------------------


def test_ac3_deactivate_instead_of_delete(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await org(api, "IT")
        linux = await team(api, "Linux", it)
        pat = await person(api, "Pat Sample", organization_id=it)
        boss = await person(api, "Boss Sample", organization_id=it)

        reply = await api("DELETE", f"/organizations/{it}", headers=ACTOR)
        assert reply.status == 422 and "still has active" in as_dict(reply.body)["detail"]

        assert (await api("DELETE", f"/people/{pat}", headers=ACTOR)).status == 204
        assert (await api("DELETE", f"/people/{pat}", headers=ACTOR)).status == 204  # already inactive: no change
        assert ok(await api("GET", f"/people/{pat}"))["active"] is False
        assert names(ok(await api("GET", "/people"))["items"]) == ["Boss Sample"]
        assert names(ok(await api("GET", "/people?include_inactive=true"))["items"]) == ["Boss Sample", "Pat Sample"]
        reply = await api("POST", f"/teams/{linux}/members", body={"person_id": pat})
        assert reply.status == 422 and as_dict(reply.body)["detail"] == "the person is inactive"
        reply = await api("PATCH", f"/people/{boss}", body={"manager_id": pat})
        assert reply.status == 422 and as_dict(reply.body)["detail"] == "the manager is inactive"

        for path in (f"/teams/{linux}", f"/people/{boss}"):
            assert (await api("DELETE", path, headers=ACTOR)).status == 204
        assert (await api("DELETE", f"/organizations/{it}", headers=ACTOR)).status == 204
        assert items(await api("GET", "/organizations/tree")) == []
        assert names(items(await api("GET", "/organizations/tree?include_inactive=true"))) == ["IT"]
        reply = await api("POST", "/teams", body={"name": "New", "organization_id": it}, headers=ACTOR)
        assert reply.status == 422 and as_dict(reply.body)["detail"] == "the organization is inactive"
        # Active again, with its history.
        assert ok(await api("PATCH", f"/organizations/{it}", body={"active": True}))["active"] is True
        assert (await api("DELETE", "/teams/00000000-0000-4000-8000-000000000000", headers=ACTOR)).status == 404
        assert (await api("DELETE", f"/teams/{it}", headers=ACTOR)).status == 404  # an organization is not a team
        with psycopg.connect(database) as conn:
            row = conn.execute(b"select count(*) from party.party").fetchone()
        assert row == (4,)  # nothing was deleted

    run(open_mode(database), scenario)


# --- AC4: history ----------------------------------------------------------------------------------------------------


def test_ac4_every_change_is_kept_with_who_when_and_why(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await org(api, "IT")
        linux = await team(api, "Linux", it)
        pat = await person(api, "Pat Sample", email="pat@demo.invalid")
        change = {"X-Actor": "olga", "X-Change-Reason": "joins IT", "X-Change-Ticket": "HR-1"}
        ok(await api("PATCH", f"/people/{pat}", body={"organization_id": it}, headers=change))
        ok(await api("POST", f"/teams/{linux}/members", body={"person_id": pat}, headers=ACTOR), 201)
        assert (await api("DELETE", f"/teams/{linux}/members/{pat}", headers=ACTOR)).status == 204
        assert (await api("DELETE", f"/people/{pat}", headers=ACTOR)).status == 204

        versions = items(await api("GET", f"/parties/{pat}/history"))
        assert [(v["entity"], v["op"]) for v in versions] == [
            ("party", "I"),
            ("party", "U"),
            ("team_member", "I"),
            ("team_member", "D"),
            ("party", "U"),
        ]
        created, moved = versions[0], versions[1]
        assert as_dict(created["diff"])["name"] == [None, "Pat Sample"]
        assert "manager_id" not in as_dict(created["diff"])  # empty fields are not listed
        assert as_dict(moved["diff"]) == {"parent_id": [None, it]}
        assert as_dict(moved["refs"]) == {it: "IT"}
        cs = as_dict(moved["change_set"])
        assert (cs["actor"], cs["reason"], cs["ticket_ref"], cs["origin"]) == ("olga", "joins IT", "HR-1", "api")
        assert as_dict(as_dict(versions[2]["change_set"]))["origin"] == "ui"
        assert as_dict(versions[2]["refs"]) == {linux: "Linux", pat: "Pat Sample"}
        assert as_dict(versions[4]["diff"]) == {"active": [True, False]}
        assert [v["entity"] for v in items(await api("GET", f"/parties/{linux}/history"))] == [
            "party",
            "team_member",
            "team_member",
        ]
        assert (await api("GET", "/parties/00000000-0000-4000-8000-000000000000/history")).status == 404

    run(open_mode(database), scenario)


# --- AC5: row_version ------------------------------------------------------------------------------------------------


def test_ac5_a_stale_row_version_is_409_and_writes_nothing(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await org(api, "IT")
        linux = await team(api, "Linux", it)
        pat = await person(api, "Pat Sample")
        ok(await api("POST", f"/teams/{linux}/members", body={"person_id": pat}), 201)
        for path, first, second in (
            (f"/organizations/{it}", {"name": "IT 2"}, {"name": "IT 3"}),
            (f"/teams/{linux}", {"name": "Linux 2"}, {"name": "Linux 3"}),
            (f"/people/{pat}", {"email": "p@demo.invalid"}, {"email": None}),
            (f"/teams/{linux}/members/{pat}", {"role": "lead"}, {"role": "member"}),
        ):
            assert ok(await api("PATCH", path, body={**first, "row_version": 1}))["row_version"] == 2
            reply = await api("PATCH", path, body={**second, "row_version": 1})
            assert reply.status == 409, (path, reply.body)
            assert "changed by someone else" in as_dict(reply.body)["detail"]
        assert ok(await api("GET", f"/organizations/{it}"))["name"] == "IT 2"
        assert ok(await api("GET", f"/people/{pat}"))["email"] == "p@demo.invalid"
        # A patch that changes nothing keeps the version.
        assert ok(await api("PATCH", f"/people/{pat}", body={"email": "p@demo.invalid"}))["row_version"] == 2
        assert (await api("PATCH", "/people/00000000-0000-4000-8000-000000000000", body={"name": "x"})).status == 404

    run(open_mode(database), scenario)


# --- AC6: rights -----------------------------------------------------------------------------------------------------


def test_ac6_only_admins_and_importers_write_every_role_reads(database: str, key: TestKey) -> None:
    async def scenario(api: Api) -> None:
        admin, importer = token(key, "admin", user="ada"), token(key, "importer", user="imp")
        owner, reader = token(key, "product-owner", user="ana"), token(key, "risk-manager", user="rita")
        reply = await api("POST", "/organizations", token=admin, body={"name": "IT"}, headers={"X-Actor": "mallory"})
        it = str(ok(reply, 201)["id"])
        reply = await api("POST", "/teams", token=importer, body={"name": "Linux", "organization_id": it})
        linux = str(ok(reply, 201)["id"])
        pat = str(ok(await api("POST", "/people", token=importer, body={"name": "Pat"}), 201)["id"])
        for method, path, body in (
            ("POST", "/organizations", {"name": "Sales"}),
            ("PATCH", f"/organizations/{it}", {"name": "IT 2"}),
            ("DELETE", f"/teams/{linux}", None),
            ("POST", "/people", {"name": "Someone"}),
            ("POST", f"/teams/{linux}/members", {"person_id": pat}),
        ):
            reply = await api(method, path, token=owner, body=body)  # the database refuses (CMD03)
            assert reply.status == 403, (method, path, reply.body)
            assert as_dict(reply.body)["detail"] == "your roles do not allow changing organizations, teams and people"
            assert (await api(method, path, token=reader, body=body)).status == 403  # the API refuses first
        for who in (owner, reader):
            assert names(items(await api("GET", "/organizations/tree", token=who))) == ["IT"]
            assert ok(await api("GET", f"/people/{pat}", token=who))["name"] == "Pat"
        history = items(await api("GET", f"/parties/{it}/history", token=reader))
        assert as_dict(history[0]["change_set"])["actor"] == "ada"  # the token's user, not X-Actor
        assert as_dict(history[0]["change_set"])["actor_subject"] == "sub-ada"
        assert (await api("GET", "/people", token=token(key))).status == 403  # no Cairn role

    run(oidc(database), scenario, FakeIssuer([key]))


def test_ac6_the_database_checks_the_roles_of_the_transaction(database: str) -> None:
    a, _ = _make_orgs(database)
    for roles, allowed in (
        (["product-owner"], False),
        (["rssi"], False),
        ([], False),
        (["importer"], True),
        (None, True),
    ):
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('t', null, null, null, 'api', null, %s::text[])", (roles,))
            if allowed:
                conn.execute(b"update party.party set name = name || '+' where id = %s", (a,))
            else:
                with pytest.raises(psycopg.Error) as caught:
                    conn.execute(b"update party.party set name = name || '+' where id = %s", (a,))
                assert caught.value.sqlstate == "CMD03", roles


# --- AC7: personal data stays out of telemetry ----------------------------------------------------------------------


def test_ac7_names_and_emails_are_not_in_spans_or_logs(database: str, capsys: pytest.CaptureFixture[str]) -> None:
    spans = InMemorySpanExporter()
    settings = open_mode(database)
    telemetry = Telemetry.create(settings)
    telemetry.tracer_provider.add_span_processor(SimpleSpanProcessor(spans))

    async def scenario(api: Api) -> None:
        pat = await person(api, "Zoltan Uniquename", email="zoltan.uniquename@demo.invalid")
        ok(await api("GET", "/people?q=uniquename"))
        reply = await api("POST", "/people", body={"name": "Other", "username": "zu"})
        assert reply.status == 201
        assert (await api("PATCH", f"/people/{pat}", body={"username": "zu"})).status == 409

    try:
        run(settings, scenario, telemetry=telemetry)
    finally:
        telemetry.shutdown()
    out = capsys.readouterr()
    text = out.out + out.err + str([(s.name, dict(s.attributes or {})) for s in spans.get_finished_spans()])
    assert "postgresql insert person" in text  # the spans were captured
    assert (
        "uniquename" not in text.lower()
    )  # not the name, not the email, not the search (query strings are not logged)


# --- AC8: demo data --------------------------------------------------------------------------------------------------


def test_ac8_the_demo_data_has_organizations_teams_and_people(database: str) -> None:
    assert demo.load(database) > 0
    demo.load(database)  # a second load adds nothing

    async def scenario(api: Api) -> None:
        tree = items(await api("GET", "/organizations/tree"))
        assert len(tree) >= 4 and tree[0]["depth"] == 0 and max(int(str(n["depth"])) for n in tree) >= 2
        people = ok(await api("GET", "/people?limit=200"))
        assert int(str(people["total"])) >= 5
        assert all(str(as_dict(p)["email"]).endswith("@demo.invalid") for p in people["items"])
        teams = ok(await api("GET", "/teams"))
        assert int(str(teams["total"])) >= 3
        first = str(as_dict(teams["items"][0])["id"])
        assert ok(await api("GET", f"/teams/{first}"))["members"]

    run(open_mode(database), scenario)
    with psycopg.connect(database) as conn:
        row = conn.execute(b"select count(*) from party.party where external_id not like 'demo-%'").fetchone()
    assert row == (0,)


def test_party_tables_are_not_cis(database: str) -> None:
    async def scenario(api: Api) -> None:
        await org(api, "IT")
        assert ok(await api("GET", "/cis?q=IT"))["total"] == 0

    run(open_mode(database), scenario)


def test_a_deadlock_or_serialization_failure_is_409_not_500() -> None:
    # A safety net: should two writes still deadlock (or fail to serialize), the caller gets 409 and may retry.
    for exc in (psycopg.errors.DeadlockDetected(), psycopg.errors.SerializationFailure()):
        answer = http_error(exc, ("CMD01",))
        assert answer is not None and answer.status_code == 409, exc


def test_history_reads_change_sets_through_the_view_the_cmdb_module_publishes(database: str) -> None:
    # ADR 0003: no foreign key from party to cmdb, and the cmdb module publishes cmdb.change_set_info.
    with psycopg.connect(database) as conn:
        fks = conn.execute(
            b"""select count(*) from pg_constraint c
                where c.contype = 'f' and c.conrelid::regclass::text like 'party.%'
                  and c.confrelid::regclass::text not like 'party.%'"""
        ).fetchone()
        view = conn.execute(b"select to_regclass('cmdb.change_set_info') is not null").fetchone()
    assert fks == (0,) and view == (True,)
