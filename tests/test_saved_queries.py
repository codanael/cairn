"""Phase 6, step 6: saved searches and favourites (roadmap 6.3, ADR 0055, migration 0060).

- A read-only role saves a private search and a star; it cannot share (403 from the trigger, also by SQL as
  `cairn_scoped`). A writer shares with an organization it writes; only an administrator shares with everyone.
- A shared search gives each caller their own rows: two units, one search, different items and totals, and nothing of
  the other unit (items, totals, private searches of others, versions of searches shared with others).
- A machine client fetches an export by URL with its token; the export is in the log of API calls.
- A search that names a deleted attribute shows "needs a fix" and does not answer 500.
- Hostile names, codes and stored queries are safe.
- The schema `reporting` has row level security on every table, grants for `cairn_scoped`, no SECURITY DEFINER.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import csv
import io
import json
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from fastapi import FastAPI
from psycopg.types.json import Jsonb
from starlette.types import Message

from cairn.app import create_app
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, call, claims, mint, oidc, run
from test_tenancy_rls import Estate, _new_database, assert_no_leak, build, scalar, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "saved searches test"}
APPS = {"v": 1, "class": "application", "sort": [{"field": "name", "dir": "asc"}]}
CANARIES = ("zeta", "omega")


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("saved-queries-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "saved")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def codes(reply: Answer) -> set[str]:
    body = ok(reply)
    items = body["items"]
    assert isinstance(items, list)
    return {str(as_dict(x)["code"]) for x in items}


def item_names(reply: Answer) -> set[str]:
    body = ok(reply)
    items = body["items"]
    assert isinstance(items, list)
    return {str(as_dict(as_dict(x)["cells"])["name"]) for x in items}


def _people(url: str, e: Estate) -> None:
    """Rita (rssi, read-only, reads Alpha Retail), a robot (a machine client that reads Alpha Retail)."""

    async def scenario(api: Api) -> None:
        rita = ok(
            await api(
                "POST",
                "/people",
                body={"name": "Rita Reader", "organization_id": e.retail, "keycloak_subject": "sub-rita"},
                headers=ADMIN,
            ),
            201,
        )
        for body in (
            {"organization_id": e.retail, "level": "read", "party_id": rita["id"]},
            {"organization_id": e.retail, "level": "read", "subject": "sub-robot"},
        ):
            ok(await api("POST", "/grants", body=body, headers=ADMIN), 201)

    run(Settings(database_url=url), scenario)


def _robot(key: TestKey) -> str:
    return mint(
        key,
        claims(
            realm_access={"roles": ["rssi"]},
            preferred_username="service-account-robot",
            client_id="robot",
            azp="robot",
            sub="sub-robot",
        ),
    )


def _save(name: str, query: dict[str, object] | None = None, **more: object) -> dict[str, object]:
    return {"name": name, "query": query or APPS, **more}


def _scoped(conn: psycopg.Connection[tuple[object, ...]], user: str, *roles: str) -> None:
    """Open a change set as a signed-in user would: with read isolation on, the transaction runs as cairn_scoped."""
    conn.execute(
        b"select cmdb.begin_change(%s, null, null, null, 'api', %s, %s::text[])", (user, f"sub-{user}", list(roles))
    )
    assert conn.execute(b"select current_user").fetchone() == ("cairn_scoped",)


# --- AC: a read-only role saves privately, never shares ---------------------------------------------------------------


def test_a_read_only_role_saves_a_private_search_and_a_star_and_cannot_share(database: str, key: TestKey) -> None:
    e = build(database)
    _people(database, e)
    rita = token(key, "rita", "rssi")
    alma = token(key, "alma", "product-owner")
    admin = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        saved = ok(await api("POST", "/saved-queries", token=rita, body=_save("My apps")), 201)
        assert saved["code"] == "my-apps" and saved["mine"] is True and saved["visibility"] == "private"
        assert saved["owner_name"] == "rita" and saved["needs_fix"] is False and saved["favourite"] is False
        star = ok(await api("PUT", "/saved-queries/my-apps/favourite", token=rita))
        assert star == {"favourite": True}
        assert codes(await api("GET", "/saved-queries?favourites=true", token=rita)) == {"my-apps"}
        # Sharing needs a writer of the organization, or an administrator for everyone.
        for body in (
            _save("Shared", visibility="organization", organization_id=e.retail),
            _save("Everyone", visibility="everyone"),
        ):
            refused = await api("POST", "/saved-queries", token=rita, body=body)
            assert refused.status == 403, refused.body
        patch = {"visibility": "organization", "organization_id": e.retail}
        refused = await api("PATCH", "/saved-queries/my-apps", token=rita, body=patch)
        assert refused.status == 403 and "write" in str(as_dict(refused.body)["detail"])
        # A writer shares with its own organization, not with another one or with everyone.
        shared = ok(await api("POST", "/saved-queries", token=alma, body=_save("Retail apps", **patch)), 201)
        assert shared["visibility"] == "organization" and as_dict(shared["organization"])["id"] == e.retail
        other = {"visibility": "organization", "organization_id": e.health}
        assert (await api("POST", "/saved-queries", token=alma, body=_save("x", **other))).status == 403
        assert (await api("POST", "/saved-queries", token=alma, body=_save("x", visibility="everyone"))).status == 403
        everyone = ok(
            await api("POST", "/saved-queries", token=admin, body=_save("All apps", visibility="everyone")), 201
        )
        assert everyone["visibility"] == "everyone"
        # The star stays the reader's own; rita reads the search shared with Alpha Retail and stars it too.
        assert codes(await api("GET", "/saved-queries", token=rita)) == {"my-apps", "retail-apps", "all-apps"}
        ok(await api("PUT", "/saved-queries/retail-apps/favourite", token=rita))
        assert codes(await api("GET", "/saved-queries?favourites=true", token=alma)) == set()
        # Only the owner (or an administrator) changes or deletes a search.
        assert (await api("PATCH", "/saved-queries/retail-apps", token=rita, body={"name": "Mine"})).status == 403
        assert (await api("DELETE", "/saved-queries/retail-apps", token=rita)).status == 403
        ok(await api("PATCH", "/saved-queries/retail-apps", token=admin, body={"name": "Retail applications"}))
        # The read-only role's writes are in the log of API calls, as any write.
        ok(await api("DELETE", "/saved-queries/my-apps/favourite", token=rita))

    run(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        logged = conn.execute(
            b"select method, route, status from audit.api_call where actor = 'rita' order by at"
        ).fetchall()
    assert ("POST", "/saved-queries", 201) in logged and ("PUT", "/saved-queries/{code}/favourite", 200) in logged
    assert ("PATCH", "/saved-queries/{code}", 403) in logged

    # By SQL as cairn_scoped: the trigger refuses the sharing (CMD03), also for a new row.
    with psycopg.connect(database) as conn:
        _scoped(conn, "rita", "rssi")
        with pytest.raises(psycopg.Error) as refused:
            conn.execute(
                b"update reporting.saved_query set visibility = 'organization', org_id = %s where code = 'my-apps'",
                (e.retail,),
            )
        assert refused.value.sqlstate == "CMD03"
    with psycopg.connect(database) as conn:
        _scoped(conn, "rita", "rssi")
        with pytest.raises(psycopg.Error) as refused:
            conn.execute(
                b"insert into reporting.saved_query (code, name, query, owner, owner_name, visibility, updated_by) "
                b"values ('sneaky', 'Sneaky', '{\"v\": 1}', 'x', 'x', 'everyone', 'x')"
            )
        assert refused.value.sqlstate == "CMD03"
    with psycopg.connect(database) as conn:
        _scoped(conn, "rita", "rssi")
        # The owner always comes from the change set: a private row is written as rita's, whatever is given.
        conn.execute(
            b"insert into reporting.saved_query (code, name, query, owner, owner_name, updated_by) "
            b"values ('own', 'Own', '{\"v\": 1}', 'sub-zelda', 'zelda', 'x')"
        )
        assert conn.execute(b"select owner, owner_name from reporting.saved_query where code = 'own'").fetchone() == (
            "sub-rita",
            "rita",
        )
        # A search of another person cannot be changed: row level security hides it from the update.
        changed = conn.execute(b"update reporting.saved_query set name = 'x' where code = 'all-apps'")
        assert changed.rowcount == 0


# --- AC: a shared search gives each caller their own rows ------------------------------------------------------------


def test_a_shared_search_gives_each_caller_their_own_rows_and_nothing_of_the_other_unit(
    database: str, key: TestKey
) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")
    olga = token(key, "olga", "product-owner")
    admin = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        ok(await api("POST", "/saved-queries", token=admin, body=_save("All apps", visibility="everyone")), 201)
        mine = _save("Zeta secret omega", {"v": 1, "class": "application", "text": "zeta"})
        ok(await api("POST", "/saved-queries", token=zelda, body=mine), 201)
        retail = {"visibility": "organization", "organization_id": e.retail}
        ok(await api("POST", "/saved-queries", token=alma, body=_save("Retail apps", **retail)), 201)

        a_page = await api("GET", "/saved-queries/all-apps/items", token=alma)
        z_page = await api("GET", "/saved-queries/all-apps/items", token=zelda)
        assert {"alpha-app", "alpha-app2", "alpha-moved"} <= item_names(a_page)
        assert {"zeta-app"} <= item_names(z_page) and not item_names(z_page) & {"alpha-app", "alpha-app2"}
        assert ok(a_page)["total"] != ok(z_page)["total"]
        assert ok(a_page)["code"] == "all-apps" and ok(a_page)["name"] == "All apps"
        # Nothing of unit B reaches unit A: not in the list, not by code, not in the items or the totals.
        for path in (
            "/saved-queries",
            "/saved-queries?favourites=true",
            "/saved-queries/all-apps",
            "/saved-queries/all-apps/items",
            "/saved-queries/all-apps/items?offset=1&limit=1",
            "/saved-queries/zeta-secret-omega",
            "/saved-queries/zeta-secret-omega/items",
            "/saved-queries/zeta-secret-omega/export",
        ):
            reply = await api("GET", path, token=alma)
            assert_no_leak(e, f"GET {path}", reply)
        assert (await api("GET", "/saved-queries/zeta-secret-omega", token=alma)).status == 404
        assert (await api("GET", "/saved-queries/zeta-secret-omega/items", token=alma)).status == 404
        assert (await api("PUT", "/saved-queries/zeta-secret-omega/favourite", token=alma)).status == 404
        assert (await api("PATCH", "/saved-queries/zeta-secret-omega", token=alma, body={"name": "x"})).status == 404
        assert (await api("DELETE", "/saved-queries/zeta-secret-omega", token=alma)).status == 404
        # The search shared with Alpha Retail: unit B does not see it; the overseer of both units does.
        assert "retail-apps" not in codes(await api("GET", "/saved-queries", token=zelda))
        assert (await api("GET", "/saved-queries/retail-apps/items", token=zelda)).status == 404
        assert {"all-apps", "retail-apps"} <= codes(await api("GET", "/saved-queries", token=olga))
        assert "zeta-secret-omega" not in codes(await api("GET", "/saved-queries", token=olga))
        # An administrator opens any search, and runs it with the rows an administrator reads.
        assert "zeta-app" in item_names(await api("GET", "/saved-queries/zeta-secret-omega/items", token=admin))
        ok(await api("PATCH", "/saved-queries/retail-apps", token=alma, body={"description": "v2"}))
        ok(await api("PATCH", "/saved-queries/retail-apps", token=alma, body={"visibility": "private"}))

    run(oidc(database), scenario, FakeIssuer([key]))

    with psycopg.connect(database) as conn:
        versions = conn.execute(
            b"select op, visibility from reporting.history where code = 'retail-apps' order by id"
        ).fetchall()
    assert versions == [("insert", "organization"), ("update", "organization"), ("update", "private")]
    assert scalar(database, "select count(*) from reporting.history where code = 'zeta-secret-omega'") == 0
    # Versions follow the sharing of each version: unit B sees none; the owner sees all.
    with psycopg.connect(database) as conn:
        _scoped(conn, "zelda", "product-owner")
        assert conn.execute(b"select count(*) from reporting.history where code = 'retail-apps'").fetchone() == (0,)
        assert conn.execute(b"select count(*) from reporting.saved_query where code = 'retail-apps'").fetchone() == (0,)
    with psycopg.connect(database) as conn:
        _scoped(conn, "olga", "product-owner")
        assert conn.execute(b"select count(*) from reporting.history where code = 'retail-apps'").fetchone() == (2,)
    with psycopg.connect(database) as conn:
        _scoped(conn, "alma", "product-owner")
        assert conn.execute(b"select count(*) from reporting.history where code = 'retail-apps'").fetchone() == (3,)
        assert conn.execute(b"select count(*) from reporting.saved_query where code like 'zeta%'").fetchone() == (0,)


# --- Export by URL ---------------------------------------------------------------------------------------------------


@dataclass
class Got:
    status: int
    headers: dict[str, str]
    data: bytes


async def download(app: FastAPI, path: str, bearer: str | None = None) -> Got:
    """GET a file in process; the body is kept as bytes (the client of test_auth reads JSON only)."""
    head = [] if bearer is None else [(b"authorization", f"Bearer {bearer}".encode())]
    route, _, query = path.partition("?")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "path": route,
        "raw_path": route.encode(),
        "root_path": "",
        "scheme": "http",
        "query_string": query.encode(),
        "headers": head,
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
        "app": app,
    }
    sent: list[Message] = []
    asked = False
    never = asyncio.Event()

    async def receive() -> Message:
        nonlocal asked
        if asked:
            await never.wait()
        asked = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    found = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in start["headers"]}
    return Got(
        int(start["status"]), found, b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    )


def serve[T](settings: Settings, scenario: Callable[[FastAPI], Awaitable[T]], issuer: FakeIssuer) -> T:
    app = create_app(settings, http_get=issuer.get)

    async def go() -> T:
        async with app.router.lifespan_context(app):
            return await scenario(app)

    return asyncio.run(go())


def _rows(got: Got) -> list[list[str]]:
    assert got.status == 200, got.data[:500]
    return list(csv.reader(io.StringIO(got.data.decode("utf-8").lstrip("﻿"))))


def test_a_machine_client_exports_a_saved_search_by_url_with_its_token_and_the_log_keeps_it(
    database: str, key: TestKey
) -> None:
    e = build(database)
    _people(database, e)
    robot = _robot(key)
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")
    admin = token(key, "ada", "admin")

    async def scenario(app: FastAPI) -> None:
        body = _save("All apps", visibility="everyone")
        ok(await call(app, "POST", "/saved-queries", token=admin, body=body), 201)
        files = {name: _rows(await download(app, "/saved-queries/all-apps/export", bearer)) for name, bearer in
                 (("robot", robot), ("alma", alma), ("zelda", zelda))}  # fmt: skip
        assert files["robot"][0][:2] == ["name", "class"]
        robot_names = {r[0] for r in files["robot"][1:]}
        assert {"alpha-app", "alpha-app2"} <= robot_names and "zeta-app" not in robot_names
        assert "zeta-app" in {r[0] for r in files["zelda"][1:]}
        assert not {r[0] for r in files["zelda"][1:]} & {"alpha-app", "alpha-app2"}
        for canary in (*CANARIES, e.health):
            assert canary not in json.dumps(files["alma"]).lower()
        xlsx = await download(app, "/saved-queries/all-apps/export?format=xlsx&headers=labels", robot)
        assert xlsx.status == 200 and xlsx.data[:2] == b"PK"
        assert xlsx.headers["content-disposition"].startswith('attachment; filename="cairn-all-apps-')
        assert (await download(app, "/saved-queries/all-apps/export")).status == 401
        assert (await download(app, "/saved-queries/no-such-search/export", robot)).status == 404
        # A private search of someone else is unknown to the robot.
        ok(await call(app, "POST", "/saved-queries", token=zelda, body=_save("Mine")), 201)
        assert (await download(app, "/saved-queries/mine/export", robot)).status == 404
        # Running a search is a read: not in the log.
        ok(await call(app, "GET", "/saved-queries/all-apps/items", token=robot))

    serve(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        calls = conn.execute(
            b"select method, route, status, actor, client_id, path_params from audit.api_call "
            b"where route like '/saved-queries%%' and method = 'GET' order by at"
        ).fetchall()
    exported = [c for c in calls if c[1] == "/saved-queries/{code}/export" and c[3] == "service-account-robot"]
    assert any(c[2] == 200 and c[4] == "robot" and c[5] == {"code": "all-apps"} for c in exported), calls
    assert any(c[2] == 404 for c in exported)
    assert not any(c[1] == "/saved-queries/{code}/items" for c in calls)


# --- A search the model no longer fits -------------------------------------------------------------------------------


def test_a_search_that_names_a_deleted_attribute_needs_a_fix_and_never_answers_500(database: str) -> None:
    build(database, isolated=False)

    async def scenario(api: Api) -> None:
        attribute = {"code": "rack_slot", "label": "Rack slot", "data_type": "string"}
        ok(await api("POST", "/metamodel/classes/server/attributes", body=attribute, headers=ADMIN), 201)
        query = {"v": 1, "class": "server", "where": {"field": "attr:rack_slot", "op": "eq", "value": "a1"}}
        saved = ok(await api("POST", "/saved-queries", body=_save("Slot a1", query), headers=ADMIN), 201)
        assert saved["needs_fix"] is False and saved["problem"] is None
        ok(await api("GET", "/saved-queries/slot-a1/items"))
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('olga')")
            conn.execute(b"delete from cmdb.attr_def where code = 'rack_slot'")
        listed = ok(await api("GET", "/saved-queries"))["items"]
        assert isinstance(listed, list)
        one = next(as_dict(x) for x in listed if as_dict(x)["code"] == "slot-a1")
        assert one["needs_fix"] is True and "rack_slot" in str(one["problem"])
        assert ok(await api("GET", "/saved-queries/slot-a1"))["needs_fix"] is True
        run_it = await api("GET", "/saved-queries/slot-a1/items")
        assert run_it.status == 422 and "needs a fix" in str(as_dict(run_it.body)["detail"])
        export = await api("GET", "/saved-queries/slot-a1/export")
        assert export.status == 422
        # The search can be fixed: a new query that runs.
        fixed = {"query": {"v": 1, "class": "server"}}
        assert ok(await api("PATCH", "/saved-queries/slot-a1", body=fixed, headers=ADMIN))["needs_fix"] is False
        # A query that does not run is refused when saved.
        refused = await api("POST", "/saved-queries", body=_save("Bad", query), headers=ADMIN)
        assert refused.status == 422 and "rack_slot" in str(as_dict(refused.body)["detail"])

    run(Settings(database_url=database), scenario)


# --- Hostile input ---------------------------------------------------------------------------------------------------

HOSTILE_NAMES = ["'; drop table reporting.saved_query; --", "$1", "Robert'); --", "a\\b%_", "Serveurs à jour é", "Ω"]


def test_hostile_names_codes_and_stored_queries_are_safe(database: str) -> None:
    build(database, isolated=False)

    async def scenario(api: Api) -> None:
        made = []
        for name in HOSTILE_NAMES:
            saved = ok(await api("POST", "/saved-queries", body=_save(name), headers=ADMIN), 201)
            assert saved["name"] == name
            made.append(str(saved["code"]))
        assert "serveurs-a-jour-e" in made and "search" in made and "1" in made
        assert all(c.replace("-", "").isalnum() and c == c.lower() for c in made)
        # The same name again gets the next free code.
        again = ok(await api("POST", "/saved-queries", body=_save("$1"), headers=ADMIN), 201)
        assert again["code"] == "1-2"
        for name in ("\x00x", "a\x07b", "", "   ", "x" * 201, "a\nb"):
            reply = await api("POST", "/saved-queries", body=_save(name), headers=ADMIN)
            assert reply.status == 422, (name, reply.status)
        for body in (
            {"name": "x", "query": APPS, "visibility": "organization"},
            {"name": "x", "query": APPS, "organization_id": "00000000-0000-0000-0000-000000000001"},
            {"name": "x", "query": {"v": 1, "where": {"field": "name", "op": "eq", "value": "\x00"}}},
            {"name": "x", "query": APPS, "description": "nul \x00"},
            {"name": "x", "query": "select 1"},
            {"name": "x", "query": APPS, "owner": "sub-zelda"},
        ):
            reply = await api("POST", "/saved-queries", body=body, headers=ADMIN)
            assert reply.status == 422, (body, reply.status, reply.body)
        unknown_org = {"visibility": "organization", "organization_id": "00000000-0000-0000-0000-000000000001"}
        assert (await api("POST", "/saved-queries", body=_save("x", **unknown_org), headers=ADMIN)).status == 422
        for code in ("x'%3B--", "%24", "..%2F..", "A", "a--b", "-a", "a" * 81, "%00"):
            for path in (f"/saved-queries/{code}", f"/saved-queries/{code}/items", f"/saved-queries/{code}/export"):
                reply = await api("GET", path)
                assert reply.status in (404, 422), (path, reply.status)

    run(Settings(database_url=database), scenario)

    # Stored queries that never passed the API or the engine's check (written with the triggers off).
    hostile = [
        {"v": 1, "class": "server'; drop table cmdb.ci; --"},
        {"v": 1, "where": {"field": "name'); delete from cmdb.ci; --", "op": "eq", "value": "x"}},
        {"v": 1, "where": {"field": "name", "op": "eq'", "value": "x"}},
        {"v": 1, "where": "$1"},
        {"v": 1, "columns": [{"x": 1}], "sort": "name; drop"},
        {"v": 99, "class": "server"},
        {"v": 1, "where": {"and": [[]]}},
        {"v": 1, "text": 12},
    ]
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga')")
        conn.execute(b"alter table reporting.saved_query disable trigger saved_query_0_rules")
        for n, query in enumerate(hostile):
            conn.execute(
                b"insert into reporting.saved_query (code, name, query, owner, owner_name, updated_by) "
                b"values (%s, %s, %s, 'olga', 'olga', 'olga')",
                (f"hostile-{n}", f"Hostile {n}", Jsonb(query)),
            )
        conn.execute(b"alter table reporting.saved_query enable trigger saved_query_0_rules")
        # A value is only a value: this one is valid, and runs as a plain search that finds nothing.
        conn.execute(
            b"insert into reporting.saved_query (code, name, query, owner, owner_name, updated_by) "
            b"values ('valued', 'Valued', %s, 'olga', 'olga', 'olga')",
            (Jsonb({"v": 1, "where": {"field": "name", "op": "eq", "value": "'; select pg_sleep(30); --"}}),),
        )

    async def read_them(api: Api) -> None:
        listed = ok(await api("GET", "/saved-queries?limit=500"))["items"]
        assert isinstance(listed, list)
        marks = {str(as_dict(x)["code"]): as_dict(x) for x in listed}
        for n in range(len(hostile)):
            assert marks[f"hostile-{n}"]["needs_fix"] is True, marks[f"hostile-{n}"]
            for path in (f"/saved-queries/hostile-{n}/items", f"/saved-queries/hostile-{n}/export"):
                reply = await api("GET", path)
                assert reply.status == 422, (path, reply.status, reply.body)
        assert marks["valued"]["needs_fix"] is False
        assert ok(await api("GET", "/saved-queries/valued/items"))["total"] == 0

    run(Settings(database_url=database), read_them)
    assert scalar(database, "select count(*) from cmdb.ci") == 7  # type: ignore[comparison-overlap]
    assert scalar(database, "select count(*) from reporting.saved_query") == len(HOSTILE_NAMES) + 2 + len(hostile)  # type: ignore[comparison-overlap]


# --- Conflicts, codes and open mode ----------------------------------------------------------------------------------


def test_row_version_conflicts_codes_and_sign_in_off(database: str) -> None:
    build(database, isolated=False)

    async def scenario(api: Api) -> None:
        first = ok(await api("POST", "/saved-queries", body=_save("Linux servers"), headers=ADMIN), 201)
        second = ok(await api("POST", "/saved-queries", body=_save("Linux servers"), headers=ADMIN), 201)
        assert (first["code"], second["code"]) == ("linux-servers", "linux-servers-2")
        changed = ok(
            await api("PATCH", "/saved-queries/linux-servers", body={"name": "Linux", "row_version": 1}, headers=ADMIN)
        )
        assert changed["row_version"] == 2 and changed["code"] == "linux-servers" and changed["name"] == "Linux"
        stale = await api(
            "PATCH", "/saved-queries/linux-servers", body={"name": "Old", "row_version": 1}, headers=ADMIN
        )
        assert stale.status == 409
        assert (await api("PATCH", "/saved-queries/linux-servers", body={"name": None}, headers=ADMIN)).status == 422
        # With sign-in off nobody signs in: every search is visible and may change, the stars are one list.
        ok(await api("PUT", "/saved-queries/linux-servers/favourite", headers=ADMIN))
        listed = ok(await api("GET", "/saved-queries?favourites=true"))
        assert [as_dict(x)["code"] for x in listed["items"]] == ["linux-servers"]  # type: ignore[union-attr]
        assert as_dict(listed["items"][0])["may_change"] is True  # type: ignore[index]
        assert (await api("DELETE", "/saved-queries/linux-servers", headers=ADMIN)).status == 204
        assert (await api("GET", "/saved-queries/linux-servers")).status == 404
        assert ok(await api("GET", "/saved-queries?favourites=true"))["total"] == 0

    run(Settings(database_url=database), scenario)
    assert scalar(database, "select count(*) from reporting.favourite") == 0  # type: ignore[comparison-overlap]


# --- The guards of the schema ----------------------------------------------------------------------------------------


def test_every_table_of_reporting_has_row_level_security_and_no_definer_function(database: str) -> None:
    with psycopg.connect(database) as conn:
        tables = conn.execute(
            b"select c.relname, c.relrowsecurity, has_table_privilege('cairn_scoped', c.oid, 'select') "
            b"from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            b"where n.nspname = 'reporting' and c.relkind in ('r', 'p')"
        ).fetchall()
        definers = conn.execute(
            b"select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'reporting' and p.prosecdef"
        ).fetchall()
    assert {t[0] for t in tables} >= {"saved_query", "favourite", "history"}
    assert all(t[1] and t[2] for t in tables), tables
    assert definers == []


def test_fail_closed_cairn_scoped_without_a_scope_sees_no_saved_search(database: str, key: TestKey) -> None:
    build(database)
    admin = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        ok(await api("POST", "/saved-queries", token=admin, body=_save("All", visibility="everyone")), 201)
        ok(await api("POST", "/saved-queries", token=admin, body=_save("Mine")), 201)
        ok(await api("PUT", "/saved-queries/mine/favourite", token=admin))

    run(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        conn.execute(b"set local role cairn_scoped")
        assert conn.execute(b"select code from reporting.saved_query").fetchall() == [("all",)]
        assert conn.execute(b"select count(*) from reporting.favourite").fetchone() == (0,)
        assert conn.execute(b"select count(*) from reporting.history").fetchone() == (1,)
        assert conn.execute(b"delete from reporting.saved_query").rowcount == 0


# --- Review of step 6: the marks, the callers row level security lets through, forged versions ----------------------


def test_only_the_writes_of_own_settings_and_the_export_by_url_carry_the_new_marks() -> None:
    """`x-cairn-own-settings` opens a write to the read-only roles, and `x-cairn-logged-get` puts a GET in the log of
    API calls. A route that carried the first by mistake would let a reader write; pin both lists, in the app and in the
    committed OpenAPI file."""
    from pathlib import Path

    from cairn.auth.api import is_logged_get, is_own_settings

    def routes(items: list[object]) -> Iterator[object]:
        for item in items:
            inner = getattr(item, "original_router", None) or item
            if hasattr(inner, "routes"):
                yield from routes(list(inner.routes))
            else:
                yield item

    every = list(routes(list(create_app(Settings(database_url="postgresql://?host=/nonexistent")).routes)))
    assert len(every) > 100

    def marked(check: Callable[[object], bool]) -> set[tuple[str, str]]:
        return {(m, str(getattr(r, "path", ""))) for r in every if check(r) for m in getattr(r, "methods", set())}

    own = {
        ("POST", "/saved-queries"),
        ("PATCH", "/saved-queries/{code}"),
        ("DELETE", "/saved-queries/{code}"),
        ("PUT", "/saved-queries/{code}/favourite"),
        ("DELETE", "/saved-queries/{code}/favourite"),
    }
    assert marked(is_own_settings) == own
    assert marked(is_logged_get) == {("GET", "/saved-queries/{code}/export")}
    spec = json.loads((Path(__file__).parent.parent / "openapi.json").read_text(encoding="utf-8"))

    def in_spec(key: str) -> set[tuple[str, str]]:
        return {
            (method.upper(), path)
            for path, item in spec["paths"].items()
            for method, operation in item.items()
            if isinstance(operation, dict) and operation.get(key) is True
        }

    assert in_spec("x-cairn-own-settings") == own
    assert in_spec("x-cairn-logged-get") == {("GET", "/saved-queries/{code}/export")}
    for check in (is_own_settings, is_logged_get):
        assert not check(None) and not check(object())


def test_callers_that_row_level_security_lets_through_see_only_their_own_private_searches(
    database: str, key: TestKey
) -> None:
    """With read isolation off, a signed-in caller is not `cairn_scoped`: only the subject the API gives the read
    functions hides the private searches of others. An administrator's list holds only theirs and the shared ones; an
    administrator still opens and manages any search by its code."""
    build(database, isolated=False)
    alma = token(key, "alma", "product-owner")
    rita = token(key, "rita", "rssi")
    zelda = token(key, "zelda", "product-owner")
    admin = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        ok(await api("POST", "/saved-queries", token=zelda, body=_save("Zelda private")), 201)
        ok(await api("PUT", "/saved-queries/zelda-private/favourite", token=zelda))
        ok(await api("POST", "/saved-queries", token=alma, body=_save("Alma private")), 201)
        ok(await api("POST", "/saved-queries", token=admin, body=_save("Ada private")), 201)
        ok(await api("POST", "/saved-queries", token=admin, body=_save("For all", visibility="everyone")), 201)
        for who in (alma, rita):
            seen = codes(await api("GET", "/saved-queries", token=who))
            assert "zelda-private" not in seen and "ada-private" not in seen and "for-all" in seen
            assert "zelda-private" not in codes(await api("GET", "/saved-queries?favourites=true", token=who))
            for method, path in (
                ("GET", "/saved-queries/zelda-private"),
                ("GET", "/saved-queries/zelda-private/items"),
                ("GET", "/saved-queries/zelda-private/export"),
                ("PUT", "/saved-queries/zelda-private/favourite"),
                ("DELETE", "/saved-queries/zelda-private/favourite"),
                ("DELETE", "/saved-queries/zelda-private"),
            ):
                assert (await api(method, path, token=who)).status == 404, (method, path)
            refused = await api("PATCH", "/saved-queries/zelda-private", token=who, body={"name": "Mine now"})
            assert refused.status == 404
            # A search shared with everyone: read, starred, never changed by someone else.
            assert (await api("PATCH", "/saved-queries/for-all", token=who, body={"name": "x"})).status == 403
            assert (await api("DELETE", "/saved-queries/for-all", token=who)).status == 403
        assert codes(await api("GET", "/saved-queries", token=alma)) == {"alma-private", "for-all"}
        assert codes(await api("GET", "/saved-queries", token=admin)) == {"ada-private", "for-all"}
        assert ok(await api("GET", "/saved-queries/zelda-private", token=admin))["may_change"] is True
        ok(await api("PATCH", "/saved-queries/zelda-private", token=admin, body={"description": "checked"}))
        # The star of zelda stays hers: nobody else's list shows it.
        favourites = ok(await api("GET", "/saved-queries?favourites=true", token=zelda))
        assert [as_dict(x)["code"] for x in favourites["items"]] == ["zelda-private"]  # type: ignore[union-attr]
        assert ok(await api("GET", "/saved-queries?favourites=true", token=admin))["total"] == 0
        # A read-only role keeps its search private, also with read isolation off.
        ok(await api("POST", "/saved-queries", token=rita, body=_save("Rita private")), 201)
        assert (
            await api("PATCH", "/saved-queries/rita-private", token=rita, body={"visibility": "everyone"})
        ).status == 403

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select owner from reporting.saved_query where code = 'zelda-private'") == "sub-zelda"  # type: ignore[comparison-overlap]
    assert scalar(database, "select description from reporting.saved_query where code = 'zelda-private'") == "checked"  # type: ignore[comparison-overlap]


def test_a_scoped_caller_cannot_forge_a_version_of_a_shared_search(database: str, key: TestKey) -> None:
    """A version of `reporting.history` comes only from the trigger: a plain insert as `cairn_scoped`, even with the
    caller's own subject and change set, is refused, so nobody writes a false version of a search others read."""
    e = build(database)
    admin = token(key, "ada", "admin")
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        ok(await api("POST", "/saved-queries", token=admin, body=_save("For all", visibility="everyone")), 201)
        retail = {"visibility": "organization", "organization_id": e.retail}
        ok(await api("POST", "/saved-queries", token=alma, body=_save("Alma retail", **retail)), 201)

    run(oidc(database), scenario, FakeIssuer([key]))
    before = scalar(database, "select count(*) from reporting.history")
    for code in ("for-all", "alma-retail"):
        with psycopg.connect(database) as conn:
            _scoped(conn, "alma", "product-owner")
            with pytest.raises(psycopg.Error) as refused:
                conn.execute(
                    b"insert into reporting.history (kind, code, row_version, op, change_set_id, owner, visibility, "
                    b"snapshot) select 'saved_query', %s, 9, 'update', cmdb.current_change_set(), 'sub-alma', "
                    b"'everyone', '{\"name\": \"forged\"}'",
                    (code,),
                )
            assert refused.value.sqlstate == "42501", refused.value
    # The trigger still writes the versions of the caller's own shared search.
    with psycopg.connect(database) as conn:
        _scoped(conn, "alma", "product-owner")
        conn.execute(b"update reporting.saved_query set name = 'Alma retail 2' where code = 'alma-retail'")
    assert scalar(database, "select count(*) from reporting.history") == before + 1  # type: ignore[operator]
    assert scalar(database, "select count(*) from reporting.history where snapshot ->> 'name' = 'forged'") == 0  # type: ignore[comparison-overlap]
