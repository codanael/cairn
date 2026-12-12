"""Phase 6, step 12: the dashboard editor (roadmap 6.6 part 2, ADR 0059, migration 0067).

- Every role makes, changes, stars and deletes its own private dashboards through the API, also a read-only role; the
  code comes from the name; a change with an old `row_version` gives 409.
- Sharing follows the rules of saved searches (403); only the owner or an administrator changes or deletes a dashboard;
  a dashboard someone may not open answers 404 to every write.
- A widget that does not run is refused on save (422), with its place; nothing is written.
- The preview computes widgets that are not saved as the caller: two units get their own numbers and nothing of the
  other unit; a widget that does not run gives `needs_fix`; it writes nothing.
- Stars: the caller's own, starred first in the list, gone with the dashboard; row level security refuses a star on a
  dashboard the caller may not read, also by SQL as `cairn_scoped`; stars of saved searches still work.
- The new mark `x-cairn-own-dashboard` (readers may call) is on the calls of the editor only.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.app import create_app
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_saved_queries import _people, _scoped
from test_tenancy_rls import _new_database, assert_no_leak, build, scalar, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "dashboard editor test"}
APPS = {"v": 1, "class": "application"}
COUNT_APPS = {"title": "Applications", "kind": "count", "query": APPS}
BY_ORG = {"title": "By organization", "kind": "groups", "query": {"v": 1}, "group_by": "organization", "top": 5}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("dashboard-editor-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "dashedit")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def codes(reply: Answer) -> list[str]:
    items = ok(reply)["items"]
    assert isinstance(items, list)
    return [str(as_dict(x)["code"]) for x in items]


def widgets(body: dict[str, object]) -> list[dict[str, object]]:
    found = body["widgets"]
    assert isinstance(found, list)
    return [as_dict(w) for w in found]


def total(widget: dict[str, object]) -> int:
    assert widget["needs_fix"] is False, widget
    return int(str(as_dict(widget["data"])["total"]))


def count(url: str, sql: str) -> int:
    return int(str(scalar(url, sql)))


# --- AC: every role makes its own dashboards ------------------------------------------------------------------------


def test_a_read_only_role_makes_changes_stars_and_deletes_its_own_dashboard(database: str, key: TestKey) -> None:
    e = build(database)
    _people(database, e)
    rita = token(key, "rita", "rssi")

    async def scenario(api: Api) -> None:
        body = {"name": "My apps", "description": "Mine", "widgets": [COUNT_APPS, BY_ORG]}
        made = ok(await api("POST", "/dashboards", token=rita, body=body), 201)
        assert made["code"] == "my-apps" and made["mine"] is True and made["may_change"] is True
        assert made["visibility"] == "private" and made["owner_name"] == "rita" and made["favourite"] is False
        assert [w["title"] for w in widgets(made)] == ["Applications", "By organization"]
        assert widgets(made)[1]["definition"] == BY_ORG
        # The same name again gets the next code; a name with no letter gets `dashboard`.
        assert ok(await api("POST", "/dashboards", token=rita, body={"name": "My apps"}), 201)["code"] == "my-apps-2"
        assert ok(await api("POST", "/dashboards", token=rita, body={"name": "!!!"}), 201)["code"] == "dashboard"
        # Change: the widgets move, with the row_version read.
        moved = ok(
            await api(
                "PATCH",
                "/dashboards/my-apps",
                token=rita,
                body={"name": "Apps of Retail", "widgets": [BY_ORG, COUNT_APPS], "row_version": made["row_version"]},
            )
        )
        assert moved["name"] == "Apps of Retail" and moved["code"] == "my-apps" and moved["row_version"] == 2
        assert [w["title"] for w in widgets(moved)] == ["By organization", "Applications"]
        stale = await api("PATCH", "/dashboards/my-apps", token=rita, body={"name": "x", "row_version": 1})
        assert stale.status == 409
        data = ok(await api("GET", "/dashboards/my-apps/data", token=rita))
        assert total(widgets(data)[1]) == 3  # alpha-app, alpha-app2, alpha-moved
        # A star: first in the list, and in the list of stars.
        assert ok(await api("PUT", "/dashboards/my-apps-2/favourite", token=rita)) == {"favourite": True}
        assert ok(await api("PUT", "/dashboards/my-apps-2/favourite", token=rita)) == {"favourite": True}
        listed = codes(await api("GET", "/dashboards", token=rita))
        assert listed[0] == "my-apps-2" and {"my-apps", "dashboard", "overview"} <= set(listed)
        assert codes(await api("GET", "/dashboards?favourites=true", token=rita)) == ["my-apps-2"]
        assert ok(await api("GET", "/dashboards/my-apps-2", token=rita))["favourite"] is True
        assert ok(await api("DELETE", "/dashboards/my-apps-2/favourite", token=rita)) == {"favourite": False}
        assert codes(await api("GET", "/dashboards?favourites=true", token=rita)) == []
        ok(await api("PUT", "/dashboards/my-apps-2/favourite", token=rita))
        # Delete: the stars go with it.
        assert (await api("DELETE", "/dashboards/my-apps-2", token=rita)).status == 204
        assert (await api("GET", "/dashboards/my-apps-2", token=rita)).status == 404
        assert codes(await api("GET", "/dashboards?favourites=true", token=rita)) == []

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select owner from reporting.dashboard where code = 'my-apps'") == "sub-rita"
    assert count(database, "select count(*) from reporting.favourite where kind = 'dashboard'") == 0
    # Private dashboards keep no versions.
    assert count(database, "select count(*) from reporting.history where kind = 'dashboard'") == 0


# --- AC: sharing and who changes what -------------------------------------------------------------------------------


def test_sharing_and_changes_follow_the_rules_of_saved_searches(database: str, key: TestKey) -> None:
    e = build(database)
    _people(database, e)
    rita = token(key, "rita", "rssi")
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")
    admin = token(key, "ada", "admin")
    retail = {"visibility": "organization", "organization_id": e.retail}
    health = {"visibility": "organization", "organization_id": e.health}

    async def scenario(api: Api) -> None:
        # A read-only role cannot share, at creation or later.
        for sharing in (retail, {"visibility": "everyone"}):
            refused = await api("POST", "/dashboards", token=rita, body={"name": "R", **sharing})
            assert refused.status == 403, refused.body
        ok(await api("POST", "/dashboards", token=rita, body={"name": "Rita own"}), 201)
        assert (await api("PATCH", "/dashboards/rita-own", token=rita, body=retail)).status == 403
        # A writer shares with an organization it writes, not with another one, and not with everyone.
        shared = ok(await api("POST", "/dashboards", token=alma, body={"name": "Retail apps", "widgets": [COUNT_APPS],
                                                                           **retail}), 201)  # fmt: skip
        assert as_dict(shared["organization"])["id"] == e.retail
        assert (await api("POST", "/dashboards", token=alma, body={"name": "H", **health})).status == 403
        assert (
            await api("POST", "/dashboards", token=alma, body={"name": "E", "visibility": "everyone"})
        ).status == 403
        # An administrator shares with everyone.
        ok(await api("POST", "/dashboards", token=admin, body={"name": "For all", "visibility": "everyone"}), 201)
        # Rita reads the one shared with Alpha Retail, stars it, and may not change or delete it.
        assert ok(await api("GET", "/dashboards/retail-apps", token=rita))["may_change"] is False
        assert ok(await api("PUT", "/dashboards/retail-apps/favourite", token=rita)) == {"favourite": True}
        for who in (rita, zelda):
            assert (await api("PATCH", "/dashboards/for-all", token=who, body={"name": "x"})).status == 403
            assert (await api("DELETE", "/dashboards/for-all", token=who)).status == 403
        assert (await api("PATCH", "/dashboards/retail-apps", token=rita, body={"name": "x"})).status == 403
        # A dashboard someone may not open answers 404 to every call, as one that does not exist.
        for method, path, body in (
            ("GET", "/dashboards/rita-own", None),
            ("PATCH", "/dashboards/rita-own", {"name": "Mine now"}),
            ("DELETE", "/dashboards/rita-own", None),
            ("PUT", "/dashboards/rita-own/favourite", None),
            ("DELETE", "/dashboards/rita-own/favourite", None),
            ("PATCH", "/dashboards/retail-apps", {"name": "x"}),
            ("PUT", "/dashboards/retail-apps/favourite", None),
            ("PATCH", "/dashboards/nothing-here", {"name": "x"}),
        ):
            reply = await api(method, path, token=zelda, body=body)
            assert reply.status == 404, (method, path, reply.body)
            assert_no_leak(e, f"{method} {path}", reply)
        # An administrator changes any dashboard, also the seeded Overview.
        ok(await api("PATCH", "/dashboards/rita-own", token=admin, body={"description": "checked"}))
        ok(await api("PATCH", "/dashboards/overview", token=admin, body={"description": "Our estate"}))
        # The owner stops sharing: Rita no longer sees it, nor her star.
        ok(await api("PATCH", "/dashboards/retail-apps", token=alma, body={"visibility": "private"}))
        assert "retail-apps" not in codes(await api("GET", "/dashboards", token=rita))
        assert codes(await api("GET", "/dashboards?favourites=true", token=rita)) == []
        assert (await api("DELETE", "/dashboards/retail-apps", token=alma)).status == 204

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select owner_name from reporting.dashboard where code = 'rita-own'") == "rita"
    assert scalar(database, "select description from reporting.dashboard where code = 'rita-own'") == "checked"
    # Shared dashboards keep versions: made shared, then shared no more (a private one keeps none).
    with psycopg.connect(database) as conn:
        ops = conn.execute(
            b"select op, visibility from reporting.history "
            b"where kind = 'dashboard' and code = 'retail-apps' order by id"
        ).fetchall()
    assert ops == [("insert", "organization"), ("update", "private")]


# --- AC: a widget that does not run is refused on save ---------------------------------------------------------------


def test_a_widget_that_does_not_run_is_refused_on_save_and_nothing_is_written(database: str) -> None:
    build(database, isolated=False)
    before = count(database, "select count(*) from reporting.dashboard")

    async def scenario(api: Api) -> None:
        bad_field = {"title": "By name", "kind": "groups", "query": {"v": 1}, "group_by": "name"}
        two = {"name": "Bad", "widgets": [COUNT_APPS, bad_field]}
        refused = await api("POST", "/dashboards", headers=ADMIN, body=two)
        assert refused.status == 422 and "widgets[1]" in str(refused.body), refused.body
        assert "name cannot be a group" in str(refused.body)
        gone = {"title": "Saved", "kind": "count", "saved_query": "not-there"}
        refused = await api("POST", "/dashboards", headers=ADMIN, body={"name": "Bad", "widgets": [gone]})
        assert refused.status == 422 and "saved search" in str(refused.body)
        # Keys that the kind does not have, and a list kind with group_by: refused by the database.
        extra = {"title": "Count", "kind": "count", "query": APPS, "rows": 3}
        assert (await api("POST", "/dashboards", headers=ADMIN, body={"name": "Bad", "widgets": [extra]})).status == 422
        # The shape is checked before: 13 widgets, a blank title, a kind that does not exist, SQL in a code.
        for widget_list in (
            [COUNT_APPS] * 13,
            [{**COUNT_APPS, "title": "  "}],
            [{**COUNT_APPS, "kind": "pie"}],
            [{"title": "S", "kind": "count", "saved_query": "x'; drop table reporting.dashboard; --"}],
            [{**COUNT_APPS, "title": "a\x00b"}],
        ):
            reply = await api("POST", "/dashboards", headers=ADMIN, body={"name": "Bad", "widgets": widget_list})
            assert reply.status == 422, (widget_list, reply.body)
        ok(await api("POST", "/dashboards", headers=ADMIN, body={"name": "Good", "widgets": [COUNT_APPS]}), 201)
        # A change with a widget that does not run is refused too, and the dashboard stays as it was.
        refused = await api("PATCH", "/dashboards/good", headers=ADMIN, body={"widgets": [COUNT_APPS, bad_field]})
        assert refused.status == 422
        assert len(widgets(ok(await api("GET", "/dashboards/good")))) == 1
        assert (await api("PATCH", "/dashboards/good", headers=ADMIN, body={"name": None})).status == 422

    run(Settings(database_url=database), scenario)
    assert count(database, "select count(*) from reporting.dashboard") == before + 1
    assert scalar(database, "select to_regclass('reporting.dashboard') is not null") is True


# --- AC: the preview computes as the caller and writes nothing -------------------------------------------------------


def test_the_preview_gives_each_unit_its_own_numbers_and_writes_nothing(database: str, key: TestKey) -> None:
    e = build(database)
    _people(database, e)
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")
    rita = token(key, "rita", "rssi")
    listed = {"title": "Apps", "kind": "list", "rows": 5, "query": {**APPS, "columns": ["name", "organization"]}}
    preview = {"widgets": [COUNT_APPS, BY_ORG, listed, {"title": "Quality", "kind": "quality"}]}

    async def scenario(api: Api) -> None:
        ok(await api("POST", "/saved-queries", token=zelda, body={"name": "Her private", "query": APPS}), 201)
        before = (
            count(database, "select count(*) from reporting.dashboard"),
            count(database, "select count(*) from reporting.history"),
        )
        a = ok(await api("POST", "/dashboards/preview", token=alma, body=preview))
        z = ok(await api("POST", "/dashboards/preview", token=zelda, body=preview))
        assert total(widgets(a)[0]) == 3 and total(widgets(z)[0]) == 1
        orgs = {as_dict(g)["key"] for g in as_dict(widgets(a)[1]["data"])["groups"]}  # type: ignore[attr-defined]
        assert orgs == {e.retail, e.it}
        assert [w["position"] for w in widgets(a)] == [0, 1, 2, 3]
        assert_no_leak(e, "POST /dashboards/preview", await api("POST", "/dashboards/preview", token=alma,
                                                                  body=preview))  # fmt: skip
        # A read-only role previews too.
        assert total(widgets(ok(await api("POST", "/dashboards/preview", token=rita, body=preview)))[0]) == 3
        # A widget that does not run gives its problem; the others still show. A private search of another person is
        # not read, and the answer does not tell whether it exists.
        mixed = {
            "widgets": [
                {"title": "By name", "kind": "groups", "query": {"v": 1}, "group_by": "name"},
                {"title": "Hers", "kind": "count", "saved_query": "her-private"},
                {"title": "Nothing", "kind": "count", "saved_query": "not-there"},
                COUNT_APPS,
            ]
        }
        found = widgets(ok(await api("POST", "/dashboards/preview", token=alma, body=mixed)))
        assert [w["needs_fix"] for w in found] == [True, True, True, False]
        assert found[1]["problem"] == found[2]["problem"] and "not shared with you" in str(found[1]["problem"])
        assert_no_leak(e, "POST /dashboards/preview", await api("POST", "/dashboards/preview", token=alma, body=mixed))
        assert total(widgets(ok(await api("POST", "/dashboards/preview", token=zelda, body=mixed)))[1]) == 1
        # The shape: one to 12 widgets.
        assert (await api("POST", "/dashboards/preview", token=alma, body={"widgets": []})).status == 422
        assert (await api("POST", "/dashboards/preview", token=alma, body={"widgets": [COUNT_APPS] * 13})).status == 422
        after = (
            count(database, "select count(*) from reporting.dashboard"),
            count(database, "select count(*) from reporting.history"),
        )
        assert after == before

    run(oidc(database), scenario, FakeIssuer([key]))

    # By SQL as cairn_scoped: the same function, the same scope.
    with psycopg.connect(database) as conn:
        _scoped(conn, "alma", "product-owner")
        row = conn.execute(
            b"select reporting.dashboard_preview_json(%s::jsonb, 'sub-alma')", (json.dumps(preview["widgets"]),)
        ).fetchone()
        assert row is not None
        text = json.dumps(row[0]).lower()
        for canary in e.canaries():
            assert canary.lower() not in text, canary
        with pytest.raises(psycopg.Error) as refused:
            conn.execute(b"select reporting.dashboard_preview_json('{}'::jsonb, 'sub-alma')")
        assert refused.value.sqlstate == "CMD01"


# --- AC: stars by SQL -----------------------------------------------------------------------------------------------


def test_stars_are_the_callers_own_and_only_on_dashboards_they_read(database: str, key: TestKey) -> None:
    build(database)
    zelda = token(key, "zelda", "product-owner")
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        ok(await api("POST", "/dashboards", token=zelda, body={"name": "Zeta board"}), 201)
        ok(await api("POST", "/dashboards", token=alma, body={"name": "Alpha board"}), 201)
        ok(await api("POST", "/saved-queries", token=alma, body={"name": "Alpha apps", "query": APPS}), 201)
        ok(await api("PUT", "/saved-queries/alpha-apps/favourite", token=alma))
        ok(await api("PUT", "/dashboards/alpha-board/favourite", token=alma))
        ok(await api("PUT", "/dashboards/overview/favourite", token=alma))
        # Stars of searches and of dashboards are two lists.
        assert [as_dict(x)["code"] for x in ok(await api("GET", "/saved-queries?favourites=true", token=alma))[
            "items"]] == ["alpha-apps"]  # type: ignore[union-attr]  # fmt: skip
        assert codes(await api("GET", "/dashboards?favourites=true", token=alma)) == ["alpha-board", "overview"]
        assert codes(await api("GET", "/dashboards?favourites=true", token=zelda)) == []

    run(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        zeta_id = conn.execute(b"select id from reporting.dashboard where code = 'zeta-board'").fetchone()
        alpha_id = conn.execute(b"select id from reporting.dashboard where code = 'alpha-board'").fetchone()
    assert zeta_id is not None and alpha_id is not None
    # A star on a dashboard Alma may not read is refused by row level security; the owner is always the caller.
    with psycopg.connect(database) as conn:
        _scoped(conn, "alma", "product-owner")
        with pytest.raises(psycopg.Error) as refused:
            conn.execute(
                b"insert into reporting.favourite (owner, kind, dashboard_id) values ('sub-zelda', 'dashboard', %s)",
                zeta_id,
            )
        assert refused.value.sqlstate == "42501"
    with psycopg.connect(database) as conn:
        _scoped(conn, "zelda", "product-owner")
        conn.execute(b"select reporting.set_dashboard_favourite('overview', 'sub-zelda', true)")
        # Alma's stars are not hers to read or remove; a star never moves.
        assert conn.execute(b"select count(*) from reporting.favourite").fetchone() == (1,)
        assert conn.execute(b"delete from reporting.favourite where owner = 'sub-alma'").rowcount == 0
    with psycopg.connect(database) as conn:
        _scoped(conn, "zelda", "product-owner")
        with pytest.raises(psycopg.Error) as moved:
            conn.execute(b"update reporting.favourite set dashboard_id = %s", zeta_id)
        assert moved.value.sqlstate == "CMD01"
    with psycopg.connect(database) as conn:
        _scoped(conn, "zelda", "product-owner")
        assert conn.execute(
            b"select reporting.set_dashboard_favourite('alpha-board', 'sub-zelda', true)"
        ).fetchone() == (None,)
    # A row is a star of a search or of a dashboard, as its kind says.
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('tester')")
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                b"insert into reporting.favourite (owner, kind, query_id, dashboard_id) "
                b"select '', 'dashboard', q.id, %s from reporting.saved_query q",
                alpha_id,
            )
    assert count(database, "select count(*) from reporting.favourite where owner = 'sub-zelda'") == 1
    assert count(database, "select count(*) from reporting.favourite where owner = 'sub-alma'") == 3


# --- The mark of the editor ------------------------------------------------------------------------------------------


def test_only_the_calls_of_the_editor_carry_the_mark_own_dashboard() -> None:
    """`x-cairn-own-dashboard` lets the read-only roles call a POST, PUT, PATCH or DELETE: pin the list, in the app and
    in the committed OpenAPI file."""
    from cairn.auth.api import is_own_dashboard

    def routes(items: list[object]) -> Iterator[object]:
        for item in items:
            inner = getattr(item, "original_router", None) or item
            if hasattr(inner, "routes"):
                yield from routes(list(inner.routes))
            else:
                yield item

    every = list(routes(list(create_app(Settings(database_url="postgresql://?host=/nonexistent")).routes)))
    marked = {(m, str(getattr(r, "path", ""))) for r in every if is_own_dashboard(r) for m in getattr(r, "methods", ())}
    expected = {
        ("POST", "/dashboards"),
        ("POST", "/dashboards/preview"),
        ("PATCH", "/dashboards/{code}"),
        ("DELETE", "/dashboards/{code}"),
        ("PUT", "/dashboards/{code}/favourite"),
        ("DELETE", "/dashboards/{code}/favourite"),
    }
    assert marked == expected
    spec = json.loads((Path(__file__).parent.parent / "openapi.json").read_text(encoding="utf-8"))
    in_spec = {
        (method.upper(), path)
        for path, item in spec["paths"].items()
        for method, operation in item.items()
        if isinstance(operation, dict) and operation.get("x-cairn-own-dashboard") is True
    }
    assert in_spec == expected
    assert not is_own_dashboard(None) and not is_own_dashboard(object())


# --- Review of step 12: the migration on stars that exist, and two changes at the same time --------------------------


@pytest.fixture
def before_0067(postgres: Postgres, tmp_path: Path) -> str:
    """A database migrated up to 0066 only: the stars of saved searches before this step."""
    name = f"dashedit_old_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    for version, path in migrate.discover():
        if version < "0067":
            (tmp_path / path.name).symlink_to(path)
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url, tmp_path)[-1] == "0066"
    return url


def test_the_migration_keeps_the_stars_of_saved_searches_and_they_still_work(before_0067: str) -> None:
    """Migration 0067 replaces the primary key of `reporting.favourite` on a table that has rows: the stars stay, each
    gets an id, and reporting.set_favourite (unchanged) still adds a star once and puts a new one last."""
    with psycopg.connect(before_0067) as conn:  # sign-in off: the stars of everybody (owner '')
        conn.execute(b"select cmdb.begin_change('admin', 'before 0067')")
        for name in ("Apps one", "Apps two", "Apps three"):
            conn.execute(b"select reporting.save_query(%s, null, '{\"v\": 1}'::jsonb, 'private', null)", (name,))
        conn.execute(b"select reporting.set_favourite('apps-two', null, true)")
        conn.execute(b"select reporting.set_favourite('apps-one', null, true)")
    assert "0067" in migrate.migrate(before_0067)
    with psycopg.connect(before_0067) as conn:
        rows = conn.execute(
            b"select q.code, f.kind, f.position, f.id is not null, f.dashboard_id from reporting.favourite f "
            b"join reporting.saved_query q on q.id = f.query_id order by f.position"
        ).fetchall()
        assert rows == [("apps-two", "query", 1, True, None), ("apps-one", "query", 2, True, None)]
        conn.execute(b"select cmdb.begin_change('admin', 'after 0067')")
        assert conn.execute(b"select reporting.set_favourite('apps-one', null, true)").fetchone() == (True,)
        assert conn.execute(b"select reporting.set_favourite('apps-three', null, true)").fetchone() == (True,)
        assert conn.execute(b"select reporting.set_dashboard_favourite('overview', null, true)").fetchone() == (True,)
        assert conn.execute(b"select reporting.set_dashboard_favourite('overview', null, true)").fetchone() == (True,)
        listed = conn.execute(b"select reporting.saved_queries_json(null, true, 10, 0)").fetchone()
        assert listed is not None
        assert [x["code"] for x in listed[0]["items"]] == ["apps-two", "apps-one", "apps-three"]
        assert conn.execute(
            b"select kind, count(*) from reporting.favourite group by kind order by kind"
        ).fetchall() == [
            ("dashboard", 1),
            ("query", 3),
        ]


def _wait_until_blocked(url: str, pid: int) -> bool:
    """True when backend `pid` waits for a lock (within 5 s)."""
    with psycopg.connect(url, autocommit=True) as watch:
        for _ in range(100):
            row = watch.execute(b"select wait_event_type from pg_stat_activity where pid = %s", (pid,)).fetchone()
            if row is not None and row[0] == "Lock":
                return True
            time.sleep(0.05)
    return False


def test_two_changes_from_the_same_row_version_at_the_same_time_give_one_stale(database: str) -> None:
    """Two editors read row_version 1 and save at the same time: the second waits for the first, then is refused as
    stale (409), and the first change stays. Without the check in the update itself, the second would overwrite it."""
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('admin', 'made')")
        conn.execute(b"select reporting.save_dashboard('Board', null, '[]'::jsonb, 'private', null, null)")
    answers: list[object] = []
    with psycopg.connect(database) as one, psycopg.connect(database) as two:
        one.execute(b"select cmdb.begin_change('admin', 'first')")
        first = one.execute(b"select reporting.update_dashboard('board', null, '{\"name\": \"One\"}'::jsonb, 1)")
        assert as_dict((first.fetchone() or [None])[0])["row_version"] == 2
        two.execute(b"select cmdb.begin_change('admin', 'second')")
        pid = two.info.backend_pid

        def second() -> None:
            row = two.execute(
                b"select reporting.update_dashboard('board', null, '{\"name\": \"Two\"}'::jsonb, 1)"
            ).fetchone()
            answers.append(None if row is None else row[0])
            two.commit()

        worker = threading.Thread(target=second)
        worker.start()
        blocked = _wait_until_blocked(database, pid)
        one.commit()
        worker.join(10)
        assert not worker.is_alive()
        assert blocked, "the second change did not wait for the first"
    assert answers == [{"stale": True}]
    assert scalar(database, "select name from reporting.dashboard where code = 'board'") == "One"
    assert count(database, "select row_version from reporting.dashboard where code = 'board'") == 2
