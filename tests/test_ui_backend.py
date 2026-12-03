"""Intent #25: the read API behind the web UI, the static serving of the UI, and the demo data."""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import psycopg
from starlette.types import Message

import test_cmdb
from cairn import demo
from cairn.app import create_app
from cairn.cmdb import store
from cairn.config import Settings
from cairn.telemetry import Telemetry
from http_client import Reply
from test_cmdb import as_dict, link, make, scalar, with_app

database = test_cmdb.database  # the fixture: a fresh database with every migration

ROOT = Path(__file__).resolve().parent.parent
Api = Callable[..., Awaitable[Reply]]


def items(reply: Reply) -> list[dict[str, object]]:
    assert reply.status == 200, reply.body
    found = as_dict(reply.body)["items"]
    assert isinstance(found, list)
    return [as_dict(x) for x in found]


def names(reply: Reply) -> list[object]:
    return [x["name"] for x in items(reply)]


# --- AC1: GET /cis ----------------------------------------------------------------------------


def test_ac1_list_is_sorted_by_name_pages_and_counts(database: str) -> None:
    async def scenario(api: Api) -> None:
        for n in ("charlie", "Alpha", "bravo", "delta", "echo"):
            await make(api, "server", n)
        everything = await api("GET", "/cis")
        assert names(everything) == ["Alpha", "bravo", "charlie", "delta", "echo"]
        assert as_dict(everything.body)["total"] == 5
        page = await api("GET", "/cis", query="limit=2&offset=1")
        assert names(page) == ["bravo", "charlie"]
        body = as_dict(page.body)
        assert (body["total"], body["limit"], body["offset"]) == (5, 2, 1)
        beyond = await api("GET", "/cis", query="offset=50")
        assert names(beyond) == [] and as_dict(beyond.body)["total"] == 5
        assert as_dict((await api("GET", "/cis")).body)["limit"] == 50

    with_app(database, scenario)


def test_ac1_limit_is_capped_at_200_and_offset_cannot_be_negative(database: str) -> None:
    async def scenario(api: Api) -> None:
        assert (await api("GET", "/cis", query="limit=200")).status == 200
        assert (await api("GET", "/cis", query="limit=201")).status == 422
        assert (await api("GET", "/cis", query="limit=0")).status == 422
        assert (await api("GET", "/cis", query="offset=-1")).status == 422

    with_app(database, scenario)


def test_ac1_search_by_part_of_name_ignores_case_and_wildcards(database: str) -> None:
    async def scenario(api: Api) -> None:
        for n in ("Billing-Web", "billing-db", "portal", "100%_done"):
            await make(api, "server", n)
        assert names(await api("GET", "/cis", query="q=BILLING")) == ["billing-db", "Billing-Web"]
        assert names(await api("GET", "/cis", query="q=ing-w")) == ["Billing-Web"]
        assert names(await api("GET", "/cis", query="q=%25")) == ["100%_done"]  # `%` is not a wildcard
        assert names(await api("GET", "/cis", query="q=_")) == ["100%_done"]
        found = as_dict((await api("GET", "/cis", query="q=bill")).body)
        assert found["total"] == 2

    with_app(database, scenario)


def test_ac1_class_filter_includes_subclasses_and_hides_deleted(database: str) -> None:
    async def scenario(api: Api) -> None:
        await make(api, "server", "s1")
        await make(api, "virtual_machine", "v1")
        await make(api, "application", "a1")
        gone = await make(api, "server", "s-gone")
        assert (await api("DELETE", f"/cis/{gone}")).status == 204
        assert names(await api("GET", "/cis", query="class=host")) == ["s1", "v1"]
        assert names(await api("GET", "/cis", query="class=server")) == ["s1"]
        assert names(await api("GET", "/cis")) == ["a1", "s1", "v1"]
        first = items(await api("GET", "/cis", query="class=server"))[0]
        assert first["class"] == "server" and first["lifecycle"] == "active"
        assert "updated_at" in first
        assert (await api("GET", "/cis", query="class=nope")).status == 422

    with_app(database, scenario)


def test_ac1_name_search_uses_an_index(database: str) -> None:
    sql = "explain " + store.LIST_CIS
    with psycopg.connect(database, autocommit=True) as conn:
        with conn.transaction():
            conn.execute("select cmdb.begin_change('test')")
            conn.execute(
                "insert into cmdb.ci (class_id, name, lifecycle) "
                "select (select id from cmdb.ci_class where code = 'server'), 'host-' || md5(g::text), 'active' "
                "from generate_series(1, 5000) g"
            )
        conn.execute("vacuum analyze cmdb.ci")  # merges the GIN pending list, as autovacuum does
        conn.execute("set enable_seqscan = off")  # a table this small is cheaper to scan; prove the index can serve it
        params = {"q": "a1b2", "class": None, "limit": 50, "offset": 0}
        plan = "\n".join(r[0] for r in conn.execute(sql.encode(), params).fetchall())
    assert "ci_name_trgm_idx" in plan, plan


# --- AC2: GET /cis/{id}/relationships ---------------------------------------------------------


def test_ac2_relationships_in_both_directions_without_deleted_ones(database: str) -> None:
    async def scenario(api: Api) -> None:
        server = await make(api, "server", "srv")
        dc = await make(api, "datacenter", "dc")
        vm = await make(api, "virtual_machine", "vm")
        vm2 = await make(api, "virtual_machine", "vm2")
        assert (await link(api, "located_in", server, dc)).status == 201
        assert (await link(api, "runs_on", vm, server)).status == 201
        dead = await link(api, "runs_on", vm2, server)
        assert (await api("DELETE", f"/relationships/{as_dict(dead.body)['id']}")).status == 204
        reply = await api("GET", f"/cis/{server}/relationships")
        assert reply.status == 200
        assert isinstance(reply.body, list)
        rels = [as_dict(r) for r in reply.body]
        assert len(rels) == 2
        by_dir = {r["direction"]: r for r in rels}
        out, inc = by_dir["outgoing"], by_dir["incoming"]
        assert out["rel_type"] == "located_in" and out["label"] == "is located in"
        assert as_dict(out["ci"]) == {"id": dc, "class": "datacenter", "name": "dc"}
        assert inc["rel_type"] == "runs_on" and inc["label"] == "hosts"
        assert as_dict(inc["ci"]) == {"id": vm, "class": "virtual_machine", "name": "vm"}

    with_app(database, scenario)


def test_ac2_unknown_ci_is_404(database: str) -> None:
    async def scenario(api: Api) -> None:
        reply = await api("GET", "/cis/019aaaaa-0000-7000-8000-000000000000/relationships")
        assert reply.status == 404

    with_app(database, scenario)


# --- AC3: GET /classes ------------------------------------------------------------------------


def test_ac3_classes_come_with_label_and_parent(database: str) -> None:
    async def scenario(api: Api) -> None:
        reply = await api("GET", "/classes")
        assert reply.status == 200
        assert isinstance(reply.body, list)
        by_code = {as_dict(c)["code"]: as_dict(c) for c in reply.body}
        assert by_code["server"]["label"] == "Server" and by_code["server"]["parent"] == "host"
        assert by_code["ci"]["parent"] is None
        codes = [as_dict(c)["code"] for c in reply.body]
        assert codes.index("host") < codes.index("server")  # parents first

    with_app(database, scenario)


def test_ac1_ac2_ac3_are_in_the_committed_openapi() -> None:
    import json

    doc = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    assert "get" in doc["paths"]["/cis"]
    assert "get" in doc["paths"]["/cis/{ci_id}/relationships"]
    assert "get" in doc["paths"]["/classes"]
    assert "/ui/{path}" not in doc["paths"]


# --- AC4, AC8, AC11: the UI is served by the API ----------------------------------------------


@dataclass(frozen=True)
class Raw:
    status: int
    headers: dict[str, str]
    body: bytes


def fetch(ui_dir: Path | None, path: str) -> Raw:
    settings = Settings(
        database_url="postgresql://nobody@127.0.0.1:1/none", ui_dir=None if ui_dir is None else str(ui_dir)
    )
    app = create_app(settings)
    # No lifespan: these routes never touch the database, so no connection pool is opened.
    app.state.settings = settings
    app.state.telemetry = Telemetry.create(settings)
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "scheme": "http",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
        "app": app,
    }
    sent: list[Message] = []

    request_sent = False

    async def receive() -> Message:
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()  # a file response listens for the client to leave: nobody does
        raise AssertionError("unreachable")

    async def send(message: Message) -> None:
        sent.append(message)

    try:
        asyncio.run(app(scope, receive, send))  # type: ignore[arg-type]
    finally:
        app.state.telemetry.shutdown()
    start = next(m for m in sent if m["type"] == "http.response.start")
    headers = {k.decode().lower(): v.decode() for k, v in start["headers"]}
    return Raw(
        int(start["status"]), headers, b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    )


@pytest.fixture
def ui_dir(tmp_path: Path) -> Path:
    (tmp_path / "index.html").write_text("<!doctype html><app-root></app-root>")
    (tmp_path / "main-ABCD1234.js").write_text("console.log(1)")
    (tmp_path / "styles-WXYZ5678.css").write_text("body{}")
    (tmp_path / "favicon.ico").write_bytes(b"\0\0")
    (tmp_path.parent / "secret.txt").write_text("secret")
    return tmp_path


def test_ac4_root_redirects_to_the_ui(ui_dir: Path) -> None:
    reply = fetch(ui_dir, "/")
    assert reply.status in (307, 308) and reply.headers["location"] == "/ui/"
    assert fetch(ui_dir, "/ui").headers["location"] == "/ui/"


def test_ac4_ac8_ui_pages_and_deep_links_return_index_html(ui_dir: Path) -> None:
    for path in ("/ui/", "/ui/cis/019aaaaa-0000-7000-8000-000000000000", "/ui/anything/else"):
        reply = fetch(ui_dir, path)
        assert reply.status == 200, path
        assert b"<app-root>" in reply.body
        assert reply.headers["content-type"].startswith("text/html")
        assert reply.headers["cache-control"] == "no-cache"


def test_ac11_assets_have_correct_types_and_hashed_ones_are_cached(ui_dir: Path) -> None:
    js = fetch(ui_dir, "/ui/main-ABCD1234.js")
    assert js.headers["content-type"].startswith("text/javascript")
    assert "immutable" in js.headers["cache-control"] and "max-age=31536000" in js.headers["cache-control"]
    css = fetch(ui_dir, "/ui/styles-WXYZ5678.css")
    assert css.headers["content-type"].startswith("text/css")
    ico = fetch(ui_dir, "/ui/favicon.ico")
    assert ico.status == 200 and ico.headers["cache-control"] == "no-cache"


def test_ac11_missing_asset_is_404_and_paths_cannot_leave_the_ui_directory(ui_dir: Path) -> None:
    assert fetch(ui_dir, "/ui/nothing-ABCD1234.js").status == 404
    assert fetch(ui_dir, "/ui/../secret.txt").status in (200, 404)
    assert b"secret" not in fetch(ui_dir, "/ui/%2e%2e/secret.txt").body
    assert b"secret" not in fetch(ui_dir, "/ui/../secret.txt").body


def test_ac11_without_a_ui_directory_the_ui_path_is_404() -> None:
    assert fetch(None, "/ui/").status == 404


def test_ac11_image_builds_the_ui_in_a_node_stage_and_the_runtime_has_no_node() -> None:
    text = (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
    froms = re.findall(r"^FROM\s+(\S+)(?:\s+AS\s+(\S+))?", text, re.M | re.I)
    assert any("/hi/nodejs" in image for image, _ in froms[:-1])
    runtime = froms[-1][0]
    assert "nodejs" not in runtime and "/hi/python" in runtime
    assert "CAIRN_UI_DIR" in text
    assert re.search(r"COPY --from=\S+ \S*/browser \S+", text)


# --- AC13: demo data --------------------------------------------------------------------------


def test_ac13_demo_data_loads_a_small_estate_and_runs_twice_without_duplicates(database: str) -> None:
    created = demo.load(database)
    assert 25 <= created <= 40
    again = demo.load(database)
    assert again == 0
    assert scalar(database, "select count(*) from cmdb.ci where name like 'demo-%'") == created
    dupes = scalar(
        database, "select count(*) from (select 1 from cmdb.ci group by class_id, name having count(*) > 1) d"
    )
    assert dupes == 0
    rels = scalar(database, "select count(*) from cmdb.ci_rel where deleted_at is null")
    demo.load(database)
    assert scalar(database, "select count(*) from cmdb.ci_rel where deleted_at is null") == rels
    classes = scalar(
        database,
        "select count(distinct k.code) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "
        "where c.name like 'demo-%'",
    )
    assert classes == 8  # datacenter, cluster, server, vm, database, application, instance, service
    assert scalar(database, "select count(*) from cmdb.ci where name = 'demo-app-billing'") == 1
    assert (
        scalar(
            database,
            "select count(*) from cmdb.ci where class_id = (select id from cmdb.ci_class where code = 'datacenter')",
        )
        == 2
    )


def test_ac13_demo_data_is_visible_through_the_api(database: str) -> None:
    demo.load(database)

    async def scenario(api: Api) -> None:
        found = await api("GET", "/cis", query="q=demo-app-billing&class=application")
        assert names(found) == ["demo-app-billing"]
        ci_id = str(items(found)[0]["id"])
        rels = await api("GET", f"/cis/{ci_id}/relationships")
        assert isinstance(rels.body, list) and len(rels.body) >= 2

    with_app(database, scenario)


def test_ac13_demo_data_refuses_a_database_with_real_cis(database: str) -> None:
    async def scenario(api: Api) -> None:
        await make(api, "application", "billing")

    with_app(database, scenario)
    with pytest.raises(demo.RealDataError):
        demo.load(database)
    assert scalar(database, "select count(*) from cmdb.ci where name like 'demo-%'") == 0


def test_ac13_helm_demo_job_is_off_by_default_and_runs_after_migrations() -> None:
    values = (ROOT / "deploy" / "helm" / "cairn" / "values.yaml").read_text(encoding="utf-8")
    assert re.search(r"^demoData:\s*\n(\s+#.*\n)*\s+enabled: false", values, re.M)
    job = (ROOT / "deploy" / "helm" / "cairn" / "templates" / "demo-data-job.yaml").read_text(encoding="utf-8")
    assert ".Values.demoData.enabled" in job
    assert "cairn.demo" in job
    assert "post-install,post-upgrade" in job
    deploy = (ROOT / "deploy" / "targets" / "openshift" / "deploy").read_text(encoding="utf-8")
    assert "demoData.enabled" in deploy
