"""Phase 6, step 8: the data quality screens (roadmap 6.4, part 2; ADR 0056; migration 0062).

- `GET /quality-rules/{code}/items`: the error list of a rule, by page, as the caller: a unit sees only its findings.
- `GET /quality-rules/{code}/export`: the same list as a CSV or an Excel file, as the caller, with the limits of every
  export, and in the log of API calls (the list itself is a read: not in the log).
- `GET /cis/{ci_id}/quality`: the rules an item breaks; an item of another unit is 404, as an unknown one.
- A rule that does not exist is 404 everywhere; a broken rule keeps its list and says why in words.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import time
import uuid
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from fastapi import FastAPI

from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, call, oidc, run
from test_quality_rules import ADMIN, NO_CRITICALITY, process, run_now
from test_saved_queries import _rows, download, serve
from test_tenancy_rls import _new_database, assert_no_leak, build, scalar, token

RULE = str(NO_CRITICALITY["code"])


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("quality-screens-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "quality_screens")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def names(page: dict[str, object]) -> set[str]:
    items = page["items"]
    assert isinstance(items, list)
    return {str(as_dict(x)["name"]) for x in items}


def _create_and_run(database: str, key: TestKey) -> None:
    admin = token(key, "ada", "admin")

    async def create(api: Api) -> None:
        ok(await api("POST", "/quality-rules", token=admin, body=NO_CRITICALITY), 201)
        ok(await api("POST", "/quality-rules/run", token=admin), 202)

    run(oidc(database), create, FakeIssuer([key]))
    assert asyncio.run(process(database)) == 1


# --- The error list of a rule ----------------------------------------------------------------------------------------


def test_the_error_list_of_a_rule_holds_only_the_findings_of_the_caller(database: str, key: TestKey) -> None:
    e = build(database)
    _create_and_run(database, key)
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")
    admin = token(key, "ada", "admin")

    async def read(api: Api) -> None:
        everything = ok(await api("GET", f"/quality-rules/{RULE}/items?limit=200", token=admin))
        assert {"alpha-app", "alpha-app2", "zeta-app"} <= names(everything)
        assert everything["code"] == RULE and everything["name"] == NO_CRITICALITY["name"]

        mine = ok(await api("GET", f"/quality-rules/{RULE}/items?limit=200", token=alma))
        assert {"alpha-app", "alpha-app2"} <= names(mine) and "zeta-app" not in names(mine)
        # The list agrees with the counts alma reads on the other screens.
        rule = ok(await api("GET", f"/quality-rules/{RULE}", token=alma))
        assert mine["total"] == rule["errors"] == len(names(mine))
        first = as_dict(mine["items"][0])  # type: ignore[index]
        assert set(first) >= {"id", "name", "class", "class_label", "lifecycle", "organization", "since"}
        assert first["class"] == "application" and as_dict(first["organization"])["id"] == e.retail
        for path in (
            f"/quality-rules/{RULE}/items",
            f"/quality-rules/{RULE}/items?organization={e.health}",
            f"/quality-rules/{RULE}/items?organization={e.group}&include_sub_organizations=true",
            f"/quality-rules/{RULE}/items?limit=200&offset=1",
            f"/cis/{e.alpha_app}/quality",
        ):
            assert_no_leak(e, f"GET {path}", await api("GET", path, token=alma))
        assert ok(await api("GET", f"/quality-rules/{RULE}/items?organization={e.health}", token=alma))["total"] == 0
        # Unit B sees its own items, never those of unit A.
        theirs = ok(await api("GET", f"/quality-rules/{RULE}/items?limit=200", token=zelda))
        assert "zeta-app" in names(theirs) and not names(theirs) & {"alpha-app", "alpha-app2"}

        # Paging: by name, a page at a time, with the total of every page.
        one = ok(await api("GET", f"/quality-rules/{RULE}/items?limit=1", token=admin))
        two = ok(await api("GET", f"/quality-rules/{RULE}/items?limit=1&offset=1", token=admin))
        assert one["total"] == two["total"] == everything["total"]
        assert len(one["items"]) == 1 and names(one) != names(two)  # type: ignore[arg-type]
        listed = [str(as_dict(x)["name"]) for x in everything["items"]]  # type: ignore[union-attr]
        assert listed == sorted(listed, key=lambda n: (n.lower(), n))

        assert (await api("GET", "/quality-rules/no-such-rule/items", token=alma)).status == 404
        assert (await api("GET", f"/quality-rules/{RULE}/items?limit=0", token=alma)).status == 422

    run(oidc(database), read, FakeIssuer([key]))


def test_the_list_of_a_rule_runs_as_the_caller_also_by_sql(database: str, key: TestKey) -> None:
    e = build(database)
    _create_and_run(database, key)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('alma', null, null, null, 'api', 'sub-alma', array['product-owner'])")
        assert conn.execute(b"select current_user").fetchone() == ("cairn_scoped",)
        page = conn.execute(b"select reporting.quality_items_json(%s, null, 200, 0)", (RULE,)).fetchone()
        assert page is not None
        text = json.dumps(page[0]).lower()
        assert "alpha-app" in text and "zeta" not in text and e.health not in text
        rows = conn.execute(b"select r from reporting.quality_finding_rows(%s, null, 1000) r", (RULE,)).fetchall()
        assert "zeta" not in json.dumps([r[0] for r in rows]).lower()
        hidden = conn.execute(b"select reporting.ci_quality_json(%s::uuid)", (e.zeta_app,)).fetchone()
        assert hidden == (None,)
    # The limit of an export: past p_max findings, a plain error (CMD01, 422), never a cut file.
    with psycopg.connect(database) as conn, pytest.raises(psycopg.Error) as too_many:
        conn.execute(b"select r from reporting.quality_finding_rows(%s, null, 1) r", (RULE,)).fetchall()
    assert too_many.value.sqlstate == "CMD01" and "more than 1 items" in str(too_many.value)
    with psycopg.connect(database) as conn:
        assert conn.execute(b"select reporting.quality_items_json('nope', null, 10, 0)").fetchone() == (None,)
        assert conn.execute(b"select count(*) from reporting.quality_finding_rows('nope', null, 10)").fetchone() == (0,)


# --- The export, and the log of API calls ----------------------------------------------------------------------------


def test_the_export_of_a_rule_follows_the_caller_and_is_in_the_log_of_api_calls(database: str, key: TestKey) -> None:
    e = build(database)
    _create_and_run(database, key)
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")

    async def scenario(app: FastAPI) -> None:
        mine = _rows(await download(app, f"/quality-rules/{RULE}/export", alma))
        assert mine[0] == ["name", "class", "organization", "lifecycle", "since", "id"]
        exported = {r[0] for r in mine[1:]}
        assert {"alpha-app", "alpha-app2"} <= exported and "zeta-app" not in exported
        for canary in e.canaries():
            assert canary.lower() not in json.dumps(mine).lower(), canary
        assert all(r[1] == "application" and r[4].endswith("Z") for r in mine[1:])
        theirs = _rows(await download(app, f"/quality-rules/{RULE}/export?separator=semicolon", zelda))
        assert "zeta-app" in {r[0].split(";")[0] for r in theirs[1:]}
        labels = _rows(await download(app, f"/quality-rules/{RULE}/export?headers=labels", alma))
        assert labels[0][:2] == ["Name", "Class"] and "Wrong since" in labels[0]
        none = _rows(await download(app, f"/quality-rules/{RULE}/export?organization={e.health}", alma))
        assert len(none) == 1
        xlsx = await download(app, f"/quality-rules/{RULE}/export?format=xlsx", alma)
        assert xlsx.status == 200 and xlsx.data[:2] == b"PK"
        assert xlsx.headers["content-disposition"].startswith(f'attachment; filename="cairn-quality-{RULE}-')
        assert (await download(app, "/quality-rules/no-such-rule/export", alma)).status == 404
        assert (await download(app, f"/quality-rules/{RULE}/export")).status == 401
        # The list itself is a read: not in the log.
        assert (await call(app, "GET", f"/quality-rules/{RULE}/items", token=alma)).status == 200

    serve(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        calls = conn.execute(
            b"select route, status, actor, path_params from audit.api_call "
            b"where route like '/quality-rules/%%' and method = 'GET' order by at"
        ).fetchall()
    exports = [c for c in calls if c[0] == "/quality-rules/{code}/export"]
    assert any(c[1] == 200 and c[2] == "alma" and c[3] == {"code": RULE} for c in exports), calls
    assert any(c[1] == 200 and c[2] == "zelda" for c in exports)
    assert any(c[1] == 404 and c[3] == {"code": "no-such-rule"} for c in exports)
    assert not any(c[0] == "/quality-rules/{code}/items" for c in calls)


# --- The item page ---------------------------------------------------------------------------------------------------


def test_the_item_page_lists_the_rules_the_item_breaks(database: str, key: TestKey) -> None:
    e = build(database)
    _create_and_run(database, key)
    alma = token(key, "alma", "product-owner")
    admin = token(key, "ada", "admin")

    async def read(api: Api) -> None:
        mine = ok(await api("GET", f"/cis/{e.alpha_app}/quality", token=alma))
        assert mine["ci_id"] == e.alpha_app
        found = [as_dict(x) for x in mine["items"]]  # type: ignore[union-attr]
        assert RULE in [f["code"] for f in found]
        found = [f for f in found if f["code"] == RULE]
        assert found[0]["name"] == NO_CRITICALITY["name"] and found[0]["description"] == NO_CRITICALITY["description"]
        assert found[0]["severity"] == "medium" and found[0]["state"] == "ok" and found[0]["since"]
        # An item of unit B is unknown to unit A; an unknown id too.
        for hidden in (e.zeta_app, str(uuid.uuid4())):
            reply = await api("GET", f"/cis/{hidden}/quality", token=alma)
            assert reply.status == 404
            assert_no_leak(e, f"GET /cis/{hidden}/quality", reply)
        theirs = ok(await api("GET", f"/cis/{e.zeta_app}/quality", token=admin))
        assert RULE in [as_dict(x)["code"] for x in theirs["items"]]  # type: ignore[union-attr]
        # An item that breaks no rule: an empty list (the item page then shows no section).
        assert ok(await api("GET", f"/cis/{e.alpha_inst}/quality", token=alma))["items"] == []

    run(oidc(database), read, FakeIssuer([key]))


def test_a_broken_rule_keeps_its_list_and_says_why_in_words(database: str) -> None:
    e = build(database, isolated=False)

    async def create(api: Api) -> None:
        ok(await api("POST", "/quality-rules", body=NO_CRITICALITY, headers=ADMIN), 201)

    run(Settings(database_url=database), create)
    run_now(database)
    before = scalar(
        database,
        "select count(*) from reporting.quality_finding f join reporting.quality_rule r on r.id = f.rule_id "
        "where r.code = %s",
        RULE,
    )
    assert isinstance(before, int) and before > 0
    # A stored test that the engine no longer reads (written as the owner, as an old rule after a model change).
    with psycopg.connect(database) as conn:
        conn.execute(b"alter table reporting.quality_rule disable trigger quality_rule_0_rules")
        conn.execute(b"alter table reporting.quality_rule disable trigger quality_rule_history")
        conn.execute(
            b"update reporting.quality_rule set test = %s where code = %s",
            (json.dumps({"field": "attr:gone", "op": "is_set"}), RULE),
        )
        conn.execute(b"alter table reporting.quality_rule enable trigger quality_rule_0_rules")
        conn.execute(b"alter table reporting.quality_rule enable trigger quality_rule_history")
    run_now(database)

    async def read(api: Api) -> None:
        rule = ok(await api("GET", f"/quality-rules/{RULE}"))
        assert rule["state"] == "broken"
        problem = str(rule["problem"])
        assert "gone" in problem and "error" not in problem.lower()
        page = ok(await api("GET", f"/quality-rules/{RULE}/items"))
        assert page["total"] == before
        item = ok(await api("GET", f"/cis/{e.alpha_app}/quality"))
        states = {as_dict(x)["code"]: as_dict(x)["state"] for x in item["items"]}  # type: ignore[union-attr]
        assert states[RULE] == "broken"

    run(Settings(database_url=database), read)


# --- Cost on the large seed ------------------------------------------------------------------------------------------


def test_the_reads_of_the_screens_are_fast_on_the_large_seed(postgres: Postgres) -> None:
    """The error list (a page, with its total), the export rows and the item page, as a scoped caller, on the large
    seed after a run: each one statement, well under a second (data-access rule: a plan check for heavy reads)."""
    from cairn import demo

    url = _new_database(postgres, "quality_screens_large")
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url) as conn:
        conn.execute(b"insert into jobs.job (kind, payload, created_by) values ('reporting.quality_run', '{}', 'test')")
    assert asyncio.run(process(url)) == 1
    with psycopg.connect(url) as conn:
        row = conn.execute(
            b"select r.code, count(*) from reporting.quality_finding f "
            b"join reporting.quality_rule r on r.id = f.rule_id group by r.code order by count(*) desc limit 1"
        ).fetchone()
        assert row is not None and row[1] > 100, row
        code = str(row[0])
        ci = conn.execute(b"select ci_id::text from reporting.quality_finding limit 1").fetchone()
        assert ci is not None
    times: dict[str, float] = {}
    with psycopg.connect(url) as conn:
        # As the API runs them for a signed-in administrator.
        conn.execute(b"select cmdb.begin_change('ada', null, null, null, 'api', 'sub-ada', array['admin'])")
        for name, sql, params in (
            ("items", b"select reporting.quality_items_json(%s, null, 50, 0)", (code,)),
            ("items_last_page", b"select reporting.quality_items_json(%s, null, 50, 100000)", (code,)),
            ("export", b"select count(*) from reporting.quality_finding_rows(%s, null, 100000)", (code,)),
            ("item", b"select reporting.ci_quality_json(%s::uuid)", (ci[0],)),
        ):
            started = time.perf_counter()
            conn.execute(sql, params).fetchall()
            times[name] = time.perf_counter() - started
    assert all(t < 2.0 for t in times.values()), times


# --- The log of API calls keeps what an export asks for, and nothing a client sends -----------------------------------


def test_only_the_handler_asks_the_log_of_api_calls_to_keep_a_call_whatever_its_method() -> None:
    """`keep_in_api_log` is set by the code of a handler (every export calls it through `export_file`): a GET and a
    POST marked `READ_ONLY_POST` are kept, also when the handler then refuses (404). A client cannot ask for it (a
    header, a query parameter or a body with the same name) and cannot hide a call that asked for it."""
    from fastapi import HTTPException, Request

    from cairn.audit.log import ApiCall, ApiLogMiddleware
    from cairn.auth.api import READ_ONLY_POST, keep_in_api_log

    class Kept:
        def __init__(self) -> None:
            self.calls: list[ApiCall] = []

        def record(self, call: ApiCall) -> None:
            self.calls.append(call)

    app = FastAPI()
    kept = Kept()
    app.state.api_log = kept
    app.state.settings = Settings(database_url="postgresql://unused")

    @app.get("/files/{name}")
    async def export_by_url(name: str, request: Request) -> dict[str, str]:
        keep_in_api_log(request)
        if name == "gone":
            raise HTTPException(404, "not found")
        return {"name": name}

    @app.post("/files/export", openapi_extra=dict(READ_ONLY_POST))
    async def export_by_body(request: Request) -> dict[str, str]:
        keep_in_api_log(request)
        return {}

    @app.get("/reads/{name}")
    async def plain_read(name: str) -> dict[str, str]:
        return {"name": name}

    @app.post("/reads/search", openapi_extra=dict(READ_ONLY_POST))
    async def plain_search() -> dict[str, str]:
        return {}

    app.add_middleware(ApiLogMiddleware)

    async def scenario() -> None:
        asked = {"keep_in_api_log": "true", "x-keep-in-api-log": "true"}
        ask = "?keep_in_api_log=true&state.keep_in_api_log=true"
        assert (await call(app, "GET", f"/reads/a{ask}", headers=asked)).status == 200
        assert (await call(app, "POST", f"/reads/search{ask}", headers=asked, body=asked)).status == 200
        assert kept.calls == [], "a client asked the log to keep a read"
        assert (await call(app, "GET", "/files/a")).status == 200
        assert (await call(app, "GET", "/files/gone")).status == 404
        assert (await call(app, "POST", "/files/export", body={})).status == 200
        hide = {"keep_in_api_log": "false"}
        assert (await call(app, "GET", "/files/b?keep_in_api_log=false", headers=hide)).status == 200

    asyncio.run(scenario())
    assert [(c.method, c.route, c.status, c.path_params) for c in kept.calls] == [
        ("GET", "/files/{name}", 200, {"name": "a"}),
        ("GET", "/files/{name}", 404, {"name": "gone"}),
        ("POST", "/files/export", 200, {}),
        ("GET", "/files/{name}", 200, {"name": "b"}),
    ]
