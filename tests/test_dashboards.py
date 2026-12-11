"""Phase 6, step 11: dashboards, the data and the view (roadmap 6.6, ADR 0059, migration 0066).

- The widgets give the right counts on the demo estate: the seeded "Overview" and a dashboard with every kind of
  widget; the groups add up to the count of the same query.
- A shared dashboard gives two units different numbers and nothing of the other unit, through the API and by SQL as
  `cairn_scoped`; a group by organization gives a scoped caller only their organizations.
- The rights of sharing are in the triggers of the database, also for a direct SQL write.
- A widget whose query breaks (a deleted attribute, a saved search that is gone) shows "needs a fix" and the others
  still show; nothing answers 500.
- Hostile stored widgets are safe: refused on save, and harmless when stored past the trigger.
- The numbers of the Overview stay well under the time limit on the large seed, as the owner and as a scoped caller.
- The showcase of the demo adds the dashboard `demo-estate`: every widget runs, and a second load adds nothing.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from psycopg.types.json import Jsonb

import test_demo_showcase
from cairn import demo
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_saved_queries import _people, _scoped
from test_tenancy_rls import _new_database, assert_no_leak, build, scalar, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "dashboards test"}
APPS = {"v": 1, "class": "application"}
# The showcase of the demo (tests/test_demo_showcase.py), loaded once more in a database of this file.
showcase = test_demo_showcase.showcase
LIVE = "c.deleted_at is null and c.lifecycle not in (select code from cmdb.lifecycle_state where is_obsolete)"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("dashboards-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "dashboards")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def widgets(body: dict[str, object]) -> list[dict[str, object]]:
    found = body["widgets"]
    assert isinstance(found, list)
    return [as_dict(w) for w in found]


def data(widget: dict[str, object]) -> dict[str, object]:
    assert widget["needs_fix"] is False and widget["problem"] is None, widget
    return as_dict(widget["data"])


def groups(widget: dict[str, object]) -> dict[str | None, int]:
    """key -> count of a widget of kind groups; checks that the groups add up to the total."""
    d = data(widget)
    found = d["groups"]
    assert isinstance(found, list)
    out = {as_dict(g)["key"]: as_dict(g)["count"] for g in found}
    assert sum(int(str(n)) for n in out.values()) + int(str(d["other"])) == d["total"], d
    return {None if k is None else str(k): int(str(n)) for k, n in out.items()}


def labels(widget: dict[str, object]) -> dict[str | None, str | None]:
    found = data(widget)["groups"]
    assert isinstance(found, list)
    out: dict[str | None, str | None] = {}
    for g in map(as_dict, found):
        out[None if g["key"] is None else str(g["key"])] = None if g["label"] is None else str(g["label"])
    return out


def add_dashboard(
    url: str, code: str, items: list[dict[str, object]], visibility: str = "private", org: str | None = None
) -> None:
    """A dashboard written by SQL with sign-in off (no roles: every sharing is allowed); the owner is `tester`."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('tester')")
        conn.execute(
            b"insert into reporting.dashboard (code, name, widgets, owner, owner_name, visibility, org_id, updated_by) "
            b"values (%s, %s, %s, '?', '', %s, %s, '')",
            (code, code.replace("-", " ").capitalize(), Jsonb(items), visibility, org),
        )


def rows(url: str, sql: str) -> dict[str | None, int]:
    with psycopg.connect(url) as conn:
        return {None if k is None else str(k): int(n) for k, n in conn.execute(sql.encode()).fetchall()}


# --- AC: the widgets give the right counts on the demo estate --------------------------------------------------------


def test_the_widgets_give_the_right_counts_on_the_demo_estate(database: str) -> None:
    assert demo.load(database) > 20

    async def setup(api: Api) -> None:
        ok(await api("POST", "/saved-queries", body={"name": "All apps", "query": APPS}, headers=ADMIN), 201)

    run(Settings(database_url=database), setup)
    add_dashboard(
        database,
        "every-kind",
        [
            {"title": "Applications", "kind": "count", "query": APPS},
            {"title": "Servers by OS family", "kind": "groups", "query": {"v": 1, "class": "server"},
             "group_by": "attr:os_family"},
            {"title": "Two largest classes", "kind": "groups", "query": {"v": 1}, "group_by": "class", "top": 2},
            {"title": "First applications", "kind": "list", "rows": 2,
             "query": {**APPS, "columns": ["name"], "sort": [{"field": "name", "dir": "desc"}]}},
            {"title": "Saved", "kind": "count", "saved_query": "all-apps"},
            {"title": "Quality", "kind": "quality"},
        ],
    )  # fmt: skip

    async def scenario(api: Api) -> tuple[dict[str, object], dict[str, object]]:
        listed = ok(await api("GET", "/dashboards"))
        codes = {as_dict(x)["code"] for x in listed["items"]}  # type: ignore[attr-defined]
        assert {"overview", "every-kind"} <= codes
        overview = ok(await api("GET", "/dashboards/overview/data"))
        mine = ok(await api("GET", "/dashboards/every-kind/data"))
        definition = ok(await api("GET", "/dashboards/overview"))
        assert [w["kind"] for w in widgets(definition)][:2] == ["count", "groups"]
        assert definition["owner_name"] == "Cairn" and definition["visibility"] == "everyone"
        return overview, mine

    overview, mine = run(Settings(database_url=database), scenario)
    live = int(str(scalar(database, f"select count(*) from cmdb.ci c where {LIVE}")))  # noqa: S608 (constants)
    w = {str(x["title"]): x for x in widgets(overview)}
    assert data(w["Items"])["total"] == live
    by_class = rows(
        database,
        f"select k.code, count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id where {LIVE} group by 1",  # noqa: S608
    )
    assert groups(w["Items by class"]) == by_class and data(w["Items by class"])["total"] == live
    by_org = rows(database, f"select c.org_id, count(*) from cmdb.ci c where {LIVE} group by 1")  # noqa: S608
    assert groups(w["Items by organization"]) == by_org
    names = rows(database, "select o.name, 0 from party.organization_info o where o.id in (select org_id from cmdb.ci)")
    assert set(labels(w["Items by organization"]).values()) == set(names)
    by_crit = rows(database, f"select c.criticality, count(*) from cmdb.ci c where {LIVE} group by 1")  # noqa: S608
    assert groups(w["Items by criticality"]) == by_crit
    everything = "c.deleted_at is null"
    by_state = rows(database, f"select c.lifecycle, count(*) from cmdb.ci c where {everything} group by 1")  # noqa: S608
    assert groups(w["Items by lifecycle state"]) == by_state
    assert labels(w["Items by lifecycle state"]).get("active") == "Active"
    months = rows(
        database,
        f"select to_char(c.created_at at time zone 'UTC', 'YYYY-MM'), count(*) from cmdb.ci c where {everything} "  # noqa: S608
        "group by 1",
    )
    assert groups(w["Items added per month"]) == months and data(w["Items added per month"])["by"] == "month"
    eol = groups(w["Items by end-of-support status"])
    assert sum(eol.values()) == live and set(eol) <= {"ended", "ending_soon", "supported", "unknown"}
    quality = data(w["Data quality errors by rule"])
    assert quality["day"] is None and len(quality["rules"]) >= 6  # type: ignore[arg-type]

    m = {str(x["title"]): x for x in widgets(mine)}
    apps = int(str(scalar(database, f"select count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "  # noqa: S608
                                    f"where k.code = 'application' and {LIVE}")))  # fmt: skip
    assert data(m["Applications"])["total"] == apps == data(m["Saved"])["total"]
    os_family = rows(
        database,
        f"select c.attrs ->> 'os_family', count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "  # noqa: S608
        f"where k.code = 'server' and {LIVE} group by 1",
    )
    assert groups(m["Servers by OS family"]) == os_family
    top = data(m["Two largest classes"])
    assert len(top["groups"]) == 2 and top["top"] == 2  # type: ignore[arg-type]
    assert int(str(top["other"])) == live - sum(groups(m["Two largest classes"]).values())
    assert int(str(top["other_groups"])) == len(by_class) - 2
    first = data(m["First applications"])
    app_names = sorted(
        rows(database, "select c.name, 0 from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "  # noqa: S608
                       f"where k.code = 'application' and {LIVE}"),
        reverse=True,
    )  # fmt: skip
    listed = [str(as_dict(as_dict(i)["cells"])["name"]) for i in first["items"]]  # type: ignore[union-attr]
    assert first["total"] == apps and listed == app_names[:2] and first["columns"] == ["name"]


# --- AC: a shared dashboard gives two units different numbers, and no leak -------------------------------------------


def test_a_shared_dashboard_gives_two_units_different_numbers_and_nothing_of_the_other_unit(
    database: str, key: TestKey
) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")
    olga = token(key, "olga", "product-owner")
    admin = token(key, "ada", "admin")
    add_dashboard(
        database,
        "shared-apps",
        [
            {"title": "Applications", "kind": "count", "query": APPS},
            {"title": "By organization", "kind": "groups", "query": {"v": 1}, "group_by": "organization"},
            {"title": "By class", "kind": "groups", "query": {"v": 1}, "group_by": "class"},
            {"title": "Apps", "kind": "list", "query": {**APPS, "columns": ["name", "organization"]}},
            {"title": "Quality", "kind": "quality"},
        ],
        visibility="everyone",
    )
    add_dashboard(database, "zeta-secret-omega", [{"title": "Zeta omega", "kind": "count", "query": APPS}])
    with psycopg.connect(database) as conn:
        # Zelda's own (private) dashboard: the owner is set past the trigger, as only the change set may set it.
        conn.execute(b"set session_replication_role = replica")
        conn.execute(b"update reporting.dashboard set owner = 'sub-zelda' where code = 'zeta-secret-omega'")
    add_dashboard(
        database,
        "retail-only",
        [{"title": "Retail", "kind": "count", "query": {"v": 1}}],
        visibility="organization",
        org=e.retail,
    )

    async def scenario(api: Api) -> None:
        a = {str(w["title"]): w for w in widgets(ok(await api("GET", "/dashboards/shared-apps/data", token=alma)))}
        z = {str(w["title"]): w for w in widgets(ok(await api("GET", "/dashboards/shared-apps/data", token=zelda)))}
        o = {str(w["title"]): w for w in widgets(ok(await api("GET", "/dashboards/shared-apps/data", token=olga)))}
        everything = {str(w["title"]): w for w in widgets(ok(await api("GET", "/dashboards/shared-apps/data",
                                                                             token=admin)))}  # fmt: skip
        # alpha-app, alpha-app2, alpha-moved; zeta-app.
        assert data(a["Applications"])["total"] == 3 and data(z["Applications"])["total"] == 1
        assert data(o["Applications"])["total"] == 4 == data(everything["Applications"])["total"]
        # A group by organization: only the organizations of the caller's items, with their own totals.
        assert set(groups(a["By organization"])) == {e.retail, e.it}
        assert set(groups(z["By organization"])) == {e.health, e.it}
        assert set(labels(a["By organization"]).values()) == {"Alpha Retail", "IT Shared"}
        assert data(a["By organization"])["total"] != data(z["By organization"])["total"]
        assert set(groups(everything["By organization"])) == {e.retail, e.health, e.it}
        listed = data(a["Apps"])["items"]
        assert {as_dict(as_dict(i)["cells"])["name"] for i in listed} == {  # type: ignore[union-attr]
            "alpha-app", "alpha-app2", "alpha-moved"
        }  # fmt: skip
        # Nothing of unit B reaches unit A: not in the list, the definitions or the numbers.
        for path in (
            "/dashboards",
            "/dashboards/shared-apps",
            "/dashboards/shared-apps/data",
            "/dashboards/overview/data",
            "/dashboards/zeta-secret-omega",
            "/dashboards/zeta-secret-omega/data",
            "/dashboards/retail-only/data",
        ):
            assert_no_leak(e, f"GET {path}", await api("GET", path, token=alma))
        for path in ("/dashboards/zeta-secret-omega", "/dashboards/zeta-secret-omega/data"):
            assert (await api("GET", path, token=alma)).status == 404
        listed_codes = {as_dict(x)["code"] for x in ok(await api("GET", "/dashboards", token=alma))["items"]}  # type: ignore[attr-defined]
        assert {"overview", "shared-apps", "retail-only"} <= listed_codes and "zeta-secret-omega" not in listed_codes
        assert (await api("GET", "/dashboards/retail-only/data", token=zelda)).status == 404
        zelda_codes = {as_dict(x)["code"] for x in ok(await api("GET", "/dashboards", token=zelda))["items"]}  # type: ignore[attr-defined]
        assert "zeta-secret-omega" in zelda_codes and "retail-only" not in zelda_codes
        # An administrator opens any dashboard.
        ok(await api("GET", "/dashboards/zeta-secret-omega/data", token=admin))

    run(oidc(database), scenario, FakeIssuer([key]))

    # By SQL as cairn_scoped: the same statement, the same answer, and nothing of unit B.
    with psycopg.connect(database) as conn:
        _scoped(conn, "alma", "product-owner")
        for sql in (
            b"select reporting.dashboard_data_json('shared-apps', 'sub-alma')",
            b"select reporting.dashboard_data_json('overview', 'sub-alma')",
            b"select reporting.dashboards_json('sub-alma', 100, 0)",
            b"select cmdb.search_groups('{\"v\": 1}', 'organization', 50)",
            b"select count(*) from reporting.dashboard",
        ):
            row = conn.execute(sql).fetchone()
            assert row is not None
            text = json.dumps(row[0]).lower()
            for canary in e.canaries():
                assert canary.lower() not in text, (sql, canary)
        assert conn.execute(b"select reporting.dashboard_data_json('zeta-secret-omega', 'sub-alma')").fetchone() == (
            None,
        )
        assert conn.execute(
            b"select count(*) from reporting.dashboard where code = 'zeta-secret-omega'"
        ).fetchone() == (0,)


# --- AC: the rights of sharing are in the database --------------------------------------------------------------------


def _insert(conn: psycopg.Connection[tuple[object, ...]], code: str, visibility: str, org: str | None) -> None:
    conn.execute(
        b"insert into reporting.dashboard (code, name, widgets, owner, owner_name, visibility, org_id, updated_by) "
        b"values (%s, 'D', %s, 'sub-someone', 'someone', %s, %s, 'x')",
        (code, Jsonb([{"title": "Items", "kind": "count", "query": {"v": 1}}]), visibility, org),
    )


def _refused(url: str, user: str, role: str, code: str, visibility: str, org: str | None) -> str | None:
    with psycopg.connect(url) as conn:
        _scoped(conn, user, role)
        try:
            _insert(conn, code, visibility, org)
        except psycopg.Error as caught:
            return caught.sqlstate
    return None


def test_the_rights_of_sharing_are_checked_by_the_database_also_for_direct_sql(database: str, key: TestKey) -> None:
    e = build(database)
    _people(database, e)
    retail, health = e.retail, e.health
    # A read-only role makes a private dashboard; the owner comes from the change set, whatever is given.
    assert _refused(database, "rita", "rssi", "rita-own", "private", None) is None
    assert scalar(database, "select owner || '/' || owner_name from reporting.dashboard where code = 'rita-own'") == (
        "sub-rita/rita"
    )
    # It cannot share, with an organization or with everyone.
    assert _refused(database, "rita", "rssi", "rita-org", "organization", retail) == "CMD03"
    assert _refused(database, "rita", "rssi", "rita-all", "everyone", None) == "CMD03"
    # A writer shares with an organization it writes, not with another one, and not with everyone.
    assert _refused(database, "alma", "product-owner", "alma-org", "organization", retail) is None
    assert _refused(database, "alma", "product-owner", "alma-health", "organization", health) == "CMD03"
    assert _refused(database, "alma", "product-owner", "alma-all", "everyone", None) == "CMD03"
    # An administrator shares with everyone (an administrator runs as the owner of the tables).
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('ada', null, null, null, 'api', 'sub-ada', %s::text[])", (["admin"],))
        _insert(conn, "ada-all", "everyone", None)
    # Shared dashboards keep versions; private ones do not.
    with psycopg.connect(database) as conn:
        kinds = conn.execute(b"select code, op from reporting.history where kind = 'dashboard' order by id").fetchall()
    assert ("alma-org", "insert") in kinds and ("ada-all", "insert") in kinds
    assert all(code != "rita-own" for code, _ in kinds)
    with psycopg.connect(database) as conn:
        _scoped(conn, "rita", "rssi")
        # Changing the sharing of an own dashboard is refused too.
        with pytest.raises(psycopg.Error) as refused:
            conn.execute(b"update reporting.dashboard set visibility = 'everyone' where code = 'rita-own'")
        assert refused.value.sqlstate == "CMD03"
    with psycopg.connect(database) as conn:
        _scoped(conn, "rita", "rssi")
        # A dashboard of another person cannot be changed or deleted: row level security hides it from the write.
        assert conn.execute(b"update reporting.dashboard set name = 'x' where code = 'alma-org'").rowcount == 0
        assert conn.execute(b"delete from reporting.dashboard where code = 'ada-all'").rowcount == 0
        # A widget that does not run is refused on save.
        with pytest.raises(psycopg.Error) as invalid:
            conn.execute(
                b"update reporting.dashboard set widgets = %s where code = 'rita-own'",
                (Jsonb([{"title": "x", "kind": "groups", "query": {"v": 1}, "group_by": "name"}]),),
            )
        assert invalid.value.sqlstate == "CMD01" and "name cannot be a group" in str(invalid.value)
    # A writer may not change the dashboard of another writer even when it is shared with it (the trigger, as the
    # owner of the tables would see it: read isolation off).
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('ada', null, null, null, 'api', 'sub-ada', %s::text[])", (["admin"],))
        conn.execute(b"update reporting.dashboard set name = 'Changed by an administrator' where code = 'alma-org'")

    async def scenario(api: Api) -> None:
        rita = token(key, "rita", "rssi")
        codes = {as_dict(x)["code"] for x in ok(await api("GET", "/dashboards", token=rita))["items"]}  # type: ignore[attr-defined]
        # Her own, the one shared with Alpha Retail (she reads it), and those shared with everyone.
        assert {"rita-own", "alma-org", "ada-all", "overview"} <= codes
        mine = ok(await api("GET", "/dashboards/rita-own", token=rita))
        assert mine["mine"] is True and mine["may_change"] is True
        other = ok(await api("GET", "/dashboards/alma-org", token=rita))
        assert other["mine"] is False and other["may_change"] is False
        assert as_dict(other["organization"])["id"] == retail

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC: a widget whose query breaks needs a fix, and does not answer 500 --------------------------------------------


def test_a_widget_whose_query_breaks_needs_a_fix_and_the_others_still_show(database: str) -> None:
    build(database, isolated=False)

    async def setup(api: Api) -> None:
        attribute = {"code": "on_call", "label": "On call", "data_type": "bool"}
        ok(await api("POST", "/metamodel/classes/server/attributes", body=attribute, headers=ADMIN), 201)
        ok(await api("POST", "/saved-queries", body={"name": "Gone soon", "query": APPS}, headers=ADMIN), 201)

    run(Settings(database_url=database), setup)
    add_dashboard(
        database,
        "breaks",
        [
            {"title": "Servers on call", "kind": "groups", "query": {"v": 1, "class": "server"},
             "group_by": "attr:on_call"},
            {"title": "Filter on call", "kind": "count",
             "query": {"v": 1, "class": "server", "where": {"field": "attr:on_call", "op": "eq", "value": True}}},
            {"title": "Saved", "kind": "count", "saved_query": "gone-soon"},
            {"title": "Applications", "kind": "count", "query": APPS},
        ],
    )  # fmt: skip
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga')")
        conn.execute(b"delete from cmdb.attr_def where code = 'on_call'")
        conn.execute(b"delete from reporting.saved_query where code = 'gone-soon'")

    async def scenario(api: Api) -> None:
        body = ok(await api("GET", "/dashboards/breaks/data"))
        w = {str(x["title"]): x for x in widgets(body)}
        for title in ("Servers on call", "Filter on call"):
            assert w[title]["needs_fix"] is True and w[title]["data"] is None
            assert "on_call" in str(w[title]["problem"]), w[title]
        assert w["Saved"]["needs_fix"] is True and "saved search" in str(w["Saved"]["problem"])
        assert data(w["Applications"])["total"] == 4
        listed = ok(await api("GET", "/dashboards"))
        row = next(as_dict(x) for x in listed["items"] if as_dict(x)["code"] == "breaks")  # type: ignore[attr-defined]
        assert row["needs_fix"] is True
        definition = ok(await api("GET", "/dashboards/breaks"))
        assert [x["needs_fix"] for x in widgets(definition)] == [True, True, True, False]
        overview = ok(await api("GET", "/dashboards"))
        row = next(as_dict(x) for x in overview["items"] if as_dict(x)["code"] == "overview")  # type: ignore[attr-defined]
        assert row["needs_fix"] is False

    run(Settings(database_url=database), scenario)


# --- AC: hostile stored widgets are safe ----------------------------------------------------------------------------

HOSTILE: list[object] = [
    "not an object",
    [1, 2],
    {"title": "k", "kind": "count'; drop table reporting.dashboard; --", "query": {"v": 1}},
    {"title": "g", "kind": "groups", "query": {"v": 1}, "group_by": "class; drop table cmdb.ci; --"},
    {"title": "g", "kind": "groups", "query": {"v": 1}, "group_by": "attr:x') or true; --"},
    {"title": "g", "kind": "groups", "query": {"v": 1}, "group_by": "organization", "top": "1; select pg_sleep(9)"},
    {"title": "g", "kind": "groups", "query": {"v": 1}, "group_by": "organization", "top": 1e9},
    {"title": "g", "kind": "groups", "query": {"v": 1}, "group_by": "organization", "chart": "pie"},
    {"title": "q", "kind": "count", "query": "select 1"},
    {"title": "s", "kind": "count", "saved_query": "x'; drop table reporting.saved_query; --"},
    {"title": "b", "kind": "count", "query": {"v": 1}, "saved_query": "all"},
    {"title": "x" * 5000, "kind": "count", "query": {"v": 1}},
    {"title": "l", "kind": "list", "query": {"v": 1}, "rows": -1},
    {"title": "e", "kind": "count", "query": {"v": 1}, "extra": "$1"},
    {"title": "c", "kind": "quality", "category": {"$1": "x"}},
    {"title": "t", "kind": "groups", "query": {"v": 1}, "group_by": "name"},
]


def test_hostile_stored_widgets_are_refused_on_save_and_harmless_when_stored(database: str) -> None:
    build(database, isolated=False)
    # On save, the trigger refuses each one with a plain message (CMD01), never another error.
    for i, widget in enumerate(HOSTILE):
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('tester')")
            with pytest.raises(psycopg.Error) as refused:
                conn.execute(
                    b"insert into reporting.dashboard (code, name, widgets, owner, owner_name, updated_by) "
                    b"values (%s, 'h', %s, '?', '', '')",
                    (f"hostile-{i}", Jsonb([widget])),
                )
            assert refused.value.sqlstate == "CMD01", (widget, refused.value)
    # A value with SQL in it is only a value of the parameter: it is saved, runs and finds nothing.
    value = {"field": "name", "op": "eq", "value": "'); drop table reporting.dashboard; --"}
    add_dashboard(database, "hostile-value", [{"title": "v", "kind": "count", "query": {"v": 1, "where": value}}])
    # Stored past the trigger (as a restore of a dump could), with one widget that runs.
    good = {"title": "Applications", "kind": "count", "query": APPS}
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('tester')")
        conn.execute(b"set local session_replication_role = replica")
        conn.execute(
            b"insert into reporting.dashboard (code, name, widgets, owner, owner_name, updated_by) "
            b"values ('hostile', 'Hostile', %s, 'tester', 'tester', 'tester')",
            (Jsonb([*HOSTILE, good][-12:]),),
        )
        conn.execute(
            b"insert into reporting.dashboard (code, name, widgets, owner, owner_name, updated_by) "
            b"values ('hostile-2', 'Hostile 2', %s, 'tester', 'tester', 'tester')",
            (Jsonb([*HOSTILE[:6], good]),),
        )

    async def scenario(api: Api) -> None:
        for code in ("hostile", "hostile-2"):
            body = ok(await api("GET", f"/dashboards/{code}/data"))
            found = widgets(body)
            assert all(w["needs_fix"] is True for w in found[:-1]), found
            assert data(found[-1])["total"] == 4
            ok(await api("GET", f"/dashboards/{code}"))
        assert data(widgets(ok(await api("GET", "/dashboards/hostile-value/data")))[0])["total"] == 0
        assert ok(await api("GET", "/dashboards"))["total"] == 4

    run(Settings(database_url=database), scenario)
    # Nothing ran: the tables are there, and the statement of a group holds nothing of the input.
    for table in ("reporting.dashboard", "reporting.saved_query", "cmdb.ci"):
        assert scalar(database, f"select to_regclass('{table}') is not null") is True
    with psycopg.connect(database) as conn:
        text = conn.execute(
            b"select cmdb.filter_group_sql(%s, 'organization')",
            (Jsonb({"v": 1, "where": {"field": "name", "op": "eq", "value": "zz'); drop --"}}),),
        ).fetchone()
        assert text is not None and "drop" not in str(text[0]) and "zz" not in str(text[0])
        with pytest.raises(psycopg.Error) as bad_top:
            conn.execute(b"select cmdb.search_groups('{\"v\": 1}', 'class', 0)")
        assert bad_top.value.sqlstate == "CMD01"


# --- The numbers of the Overview on the large seed (docs/data-access.md rule 7) -------------------------------------

DASHBOARD_MS = 5_000  # well under the time limit of a dashboard (15 s)


def test_the_overview_on_the_large_seed_as_the_owner_and_as_a_scoped_caller(postgres: Postgres) -> None:
    """Set CAIRN_DASHBOARD_TIMES to a file name to keep the times and the plan of the slowest group."""
    url = _new_database(postgres, "dashboards_large")
    assert demo.load(url, large=True) >= 5_000
    times: list[str] = []
    with psycopg.connect(url) as conn:
        orgs = conn.execute(
            b"select array_agg(id)::text from party.party where kind = 'organization' "
            b"and (external_id = 'demo-org-finance' or shared_read)"
        ).fetchone()
        assert orgs is not None
        totals: dict[str, object] = {}
        for who in ("owner", "scoped"):
            with conn.transaction():
                if who == "scoped":
                    conn.execute(b"select set_config('cairn.read_orgs', %s, true)", (orgs[0],))
                    conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
                    conn.execute(b"set local role cairn_scoped")
                sql = b"select reporting.dashboard_data_json('overview', null)"
                conn.execute(sql).fetchone()  # warm
                start = time.perf_counter()
                row = conn.execute(sql).fetchone()
                elapsed_ms = (time.perf_counter() - start) * 1000
                assert row is not None
                found = widgets(as_dict(row[0]))
                assert not any(w["needs_fix"] for w in found), found
                totals[who] = data(found[0])["total"]
                times.append(f"overview as {who}: {elapsed_ms:.0f} ms, {totals[who]} items")
                assert elapsed_ms < DASHBOARD_MS, (who, elapsed_ms)
                plan_sql = conn.execute(b"select cmdb.filter_group_sql('{\"v\": 1}', 'eol_status')").fetchone()
                assert plan_sql is not None
                conn.execute(f"prepare g(jsonb, int) as {plan_sql[0]}".encode())
                plan = conn.execute(b"explain (analyze, buffers) execute g('{\"v\": 1}', 10)").fetchall()
                conn.execute(b"deallocate g")
                times.append("\n".join(str(r[0]) for r in plan))
        assert int(str(totals["owner"])) > int(str(totals["scoped"])) > 0

    # Through the API, with its time limit, as the owner (sign-in off).
    async def scenario(api: Api) -> float:
        ok(await api("GET", "/dashboards/overview/data"))
        start = time.perf_counter()
        ok(await api("GET", "/dashboards/overview/data"))
        return (time.perf_counter() - start) * 1000

    api_ms = run(Settings(database_url=url), scenario)
    times.append(f"GET /dashboards/overview/data: {api_ms:.0f} ms")
    assert api_ms < DASHBOARD_MS
    out = os.environ.get("CAIRN_DASHBOARD_TIMES")
    if out:
        Path(out).write_text("\n".join(times) + "\n", encoding="utf-8")


def test_the_showcase_adds_a_demo_dashboard_whose_widgets_all_run_once(showcase: str) -> None:
    with psycopg.connect(showcase) as conn:
        row = conn.execute(b"select reporting.dashboard_data_json('demo-estate', null)").fetchone()
        assert row is not None and row[0] is not None
        found = widgets(as_dict(row[0]))
        assert len(found) == 8
        assert not any(w["needs_fix"] for w in found), [w["problem"] for w in found]
        servers_ended = conn.execute(
            b"select count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "
            b"where k.code = 'server' and cmdb.eol_status(cmdb.ci_end_of_support(c.product_model_id, c.os_model_id)) "
            b"= 'ended' and " + LIVE.encode()
        ).fetchone()
        assert servers_ended is not None and int(servers_ended[0]) > 0
        assert data(found[0])["total"] == servers_ended[0]
        assert groups(found[1]), found[1]
        first = data(found[5])["items"]
        assert isinstance(first, list) and 0 < len(first) <= 5
        visibility = conn.execute(b"select visibility, owner from reporting.dashboard where code = 'demo-estate'")
        assert visibility.fetchone() == ("everyone", "demo-data")
    demo.load(showcase, showcase=True)
    assert scalar(showcase, "select count(*) from reporting.dashboard where code like 'demo-%%'") == 1
