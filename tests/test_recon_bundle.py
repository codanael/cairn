"""Reconciliation, step 8: the JSON bundle loader (roadmap 4.4, part 2, ADR 0034, migration 0039).

A bundle holds items and their links in Cairn's own field names. It loads as one run of a push source, through the
API (`POST /imports/bundle`) or the command line (`python -m cairn.recon.load bundle.json`, in batches through the
push API).

- A bundle with items and links loads through the API and the command line.
- Loading it twice changes nothing.
- A link to a key that is not in the bundle is reported, and nothing is loaded.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool", "uvicorn"):
        pytest.importorskip(_module)

import psycopg
import uvicorn

from cairn import migrate
from cairn.app import create_app
from cairn.config import Settings
from cairn.recon import bundle, load
from test_auth import Api, run
from test_recon_match import get_run, items, new_org, ok, process, refused, scalar

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "recon bundle test"}
ROOT = Path(__file__).resolve().parent.parent


def fresh(postgres: Postgres) -> str:
    name = f"recon_bundle_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    return url


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield fresh(postgres)


@pytest.fixture
def server(database: str) -> Iterator[str]:
    """The API (sign-in off) with uvicorn on a free port of 127.0.0.1, for the command line loader."""
    app = create_app(Settings(database_url=database))
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, log_config=None))
    thread = threading.Thread(target=srv.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not srv.started:
        assert thread.is_alive(), "the API server stopped during start-up"
        assert time.monotonic() < deadline, "the API server did not start within 20 seconds"
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.should_exit = True
        thread.join(timeout=10)
        sock.close()


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def rows(url: str, sql: str, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode(), params).fetchall()


def demo_bundle(source: str = "bundle-demo") -> dict[str, object]:
    return {
        "source": source,
        "cis": [
            {"key": "esx-1", "class": "server", "name": "bnd-esx-1", "lifecycle": "active",
             "organization": "Bundle IT", "attrs": {"cpu_count": 32}, "identifiers": {"serial_number": "BND-1"}},
            {"key": "vm-1", "class": "virtual_machine", "name": "bnd-vm-1", "lifecycle": "active",
             "attrs": {"cpu_count": 2}, "links": [{"rel_type": "runs_on", "to": "esx-1"}]},
            {"key": "vm-2", "class": "virtual_machine", "name": "bnd-vm-2", "lifecycle": "active"},
        ],
        "relationships": [{"from": "vm-2", "rel_type": "runs_on", "to": "esx-1"}],
    }  # fmt: skip


# What a load wrote: items, their values, relationships, versions and claims. (Each call of the push API opens a change
# set, which no version points to when nothing changes.)
def counts(url: str) -> dict[str, object]:
    return {
        "items": scalar(url, "select count(*) from cmdb.ci where name like 'bnd-%%' and deleted_at is null"),
        "rels": scalar(url, "select count(*) from cmdb.ci_rel where deleted_at is null"),
        "history": scalar(url, "select count(*) from cmdb.ci_history"),
        "rel_history": scalar(url, "select count(*) from cmdb.ci_rel_history"),
        "attrs": scalar(url, "select string_agg(name || attrs::text, ',' order by name) from cmdb.ci"),
        "claims": scalar(url, "select count(*) from recon.ci_attr_claim"),
    }


RELS = """
select s.name, t.code, d.name
from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id
join cmdb.ci s on s.id = r.source_ci_id join cmdb.ci d on d.id = r.target_ci_id
where r.deleted_at is null order by s.name
"""


async def bundle_source(api: Api, code: str = "bundle-demo") -> None:
    """A push source whose records keep Cairn's field names and may create items."""
    org = await new_org(api, "Bundle IT")
    body = {"code": code, "label": "Bundle demo", "kind": "push", "organization_id": org}
    ok(await api("POST", "/sources", body=body, headers=ACTOR), 201)
    mapping = [{"record_type": "ci", "target": "identity", "may_create": True}]
    ok(await api("PUT", f"/sources/{code}/mapping", body={"rows": mapping}, headers=ACTOR))


async def apply(api: Api, url: str, rid: int) -> dict[str, object]:
    """Run the worker on run `rid`; the first run of a source waits for an administrator: approve it."""
    assert await process(url) >= 1
    found = await get_run(api, rid)
    if found["state"] == "planned" and "first run" in str(found["stop_reason"]):
        ok(await api("POST", f"/sync-runs/approve?run_id={rid}", headers=ACTOR))
        assert await process(url) >= 1
        found = await get_run(api, rid)
    return found


# --- The bundle itself ---------------------------------------------------------------------------------------------


def test_a_bundle_becomes_records_with_their_links() -> None:
    found = bundle.parse(demo_bundle())
    assert found.source == "bundle-demo" and found.full is False and found.relationships == 1
    by_key = {str(r["key"]): r for r in found.records}
    assert set(by_key) == {"esx-1", "vm-1", "vm-2"}
    assert by_key["esx-1"]["type"] == "ci"
    assert by_key["esx-1"]["payload"] == {
        "class": "server", "name": "bnd-esx-1", "lifecycle": "active", "organization": "Bundle IT",
        "attrs": {"cpu_count": 32}, "identifiers": {"serial_number": "BND-1"},
    }  # fmt: skip
    # Links name records of the type `ci` by key; `relationships` join the links of their `from` item.
    assert {"rel_type": "runs_on", "to": "esx-1", "to_type": "ci", "direction": "out"} in by_key["vm-1"]["links"]  # type: ignore[operator]
    assert {"rel_type": "runs_on", "to": "esx-1", "to_type": "ci", "direction": "out"} in by_key["vm-2"]["links"]  # type: ignore[operator]
    by_ident = bundle.parse(
        {"source": "s", "cis": [{"key": "a", "class": "server", "name": "a",
                                 "links": [{"rel_type": "runs_on", "to_identifier": {"kind": "serial_number",
                                                                                    "value": "X"}}]}]}
    )  # fmt: skip
    assert by_ident.records[0]["links"] == [
        {"rel_type": "runs_on", "direction": "out", "to_identifier": {"kind": "serial_number", "value": "X"}}
    ]


def test_every_problem_of_a_bundle_is_reported() -> None:
    bad = demo_bundle()
    cis = bad["cis"]
    assert isinstance(cis, list)
    cis[1]["links"] = [{"rel_type": "runs_on", "to": "esx-9"}]
    cis.append({"key": "vm-1", "class": "virtual_machine", "name": "again"})
    cis.append({"key": "x", "name": "no class", "colour": "red"})
    bad["relationships"] = [{"from": "nobody", "rel_type": "runs_on", "to": "esx-1"}]
    with pytest.raises(bundle.BundleError) as caught:
        bundle.parse(bad)
    problems = caught.value.problems
    assert 'item "vm-1": the link runs_on goes to the key "esx-9", which is not in the bundle' in problems
    assert 'item "vm-1": the key is in the bundle twice' in problems
    assert 'item "x": `class` is missing' in problems
    assert 'item "x": unknown fields colour' in problems
    assert 'relationship 1: `from` names the key "nobody", which is not in the bundle' in problems
    with pytest.raises(bundle.BundleError, match="`cis` is a list"):
        bundle.parse({"source": "s", "cis": []})
    with pytest.raises(bundle.BundleError, match="a JSON object"):
        bundle.parse([1])


# --- AC1 and AC2: the API; a second load changes nothing ------------------------------------------------------------


def test_ac1_ac2_a_bundle_with_items_and_links_loads_through_the_api_and_twice_changes_nothing(database: str) -> None:
    async def scenario(api: Api) -> None:
        await bundle_source(api)
        loaded = ok(await api("POST", "/imports/bundle", body=demo_bundle(), headers=ACTOR), 201)
        assert loaded["items"] == 3 and loaded["relationships"] == 1
        first = loaded["run"]
        assert isinstance(first, dict) and first["state"] == "loaded" and first["source"] == "bundle-demo"
        assert first["received"] == {"ci": 3}
        done = await apply(api, database, int(first["id"]))
        assert done["state"] == "done", done
        assert {k: v["action"] for k, v in (await items(api, int(first["id"]))).items()} == {
            "esx-1": "create", "vm-1": "create", "vm-2": "create",
        }  # fmt: skip
        assert rows(database, RELS) == [("bnd-vm-1", "runs_on", "bnd-esx-1"), ("bnd-vm-2", "runs_on", "bnd-esx-1")]
        assert rows(
            database,
            "select c.attrs ->> 'cpu_count', o.name, i.value from cmdb.ci c "
            "join party.organization_info o on o.id = c.org_id "
            "join cmdb.ci_identifier i on i.ci_id = c.id where c.name = 'bnd-esx-1'",
        ) == [("32", "Bundle IT", "BND-1")]
        # Written as the source, like any run.
        assert rows(
            database,
            "select distinct s.origin, s.actor from cmdb.ci_history h join cmdb.change_set s on s.id = h.change_set_id "
            "join cmdb.ci c on c.id = h.ci_id where c.name like 'bnd-%%'",
        ) == [("sync", "source:bundle-demo")]

        before = counts(database)
        again = ok(await api("POST", "/imports/bundle", body=demo_bundle(), headers=ACTOR), 201)
        run2 = again["run"]
        assert isinstance(run2, dict)
        done = await apply(api, database, int(run2["id"]))
        assert done["state"] == "done", done
        # Nothing changed in the records: nothing to plan.
        assert {v["action"] for v in (await items(api, int(run2["id"]))).values()} <= {"unchanged"}
        assert counts(database) == before

    run(open_mode(database), scenario)


def test_a_bundle_the_api_cannot_load(database: str) -> None:
    async def scenario(api: Api) -> None:
        await bundle_source(api)
        # AC3: a link to a key that is not in the bundle is reported; nothing is loaded.
        bad = demo_bundle()
        bad["relationships"] = [{"from": "vm-2", "rel_type": "runs_on", "to": "esx-404"}]
        refused(
            await api("POST", "/imports/bundle", body=bad, headers=ACTOR),
            422,
            "the bundle was not loaded",
            "vm-2",
            "the link runs_on goes to the key",
            "esx-404",
            "which is not in the bundle",
        )
        refused(await api("POST", "/imports/bundle", body="{not json", headers=ACTOR), 422, "not JSON")
        refused(await api("POST", "/imports/bundle", body=demo_bundle("no-such-source"), headers=ACTOR), 404)
        assert scalar(database, "select count(*) from recon.run") == 0
        # A source with a run in progress refuses the bundle, as the push API does.
        ok(await api("POST", "/sources/bundle-demo/runs", body={}, headers=ACTOR), 201)
        refused(await api("POST", "/imports/bundle", body=demo_bundle(), headers=ACTOR), 422, "run in progress")
        assert scalar(database, "select count(*) from recon.run") == 1
        assert scalar(database, "select count(*) from recon.run_record") == 0

    run(open_mode(database), scenario)


# --- AC1, AC2 and AC3: the command line ----------------------------------------------------------------------------


def _source(database: str) -> None:
    run(open_mode(database), bundle_source)


def test_ac1_ac2_the_command_line_loads_a_bundle_in_batches_and_twice_changes_nothing(
    database: str, server: str, tmp_path: Path
) -> None:
    _source(database)
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps(demo_bundle()), encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    # Batches of one record: three calls of `records`.
    assert load.main([str(path), "--url", server, "--batch", "1", "--actor", "ada"], out, err) == 0, err.getvalue()
    assert "3 items and 1 relationships sent; the run is loaded" in out.getvalue()
    rid = int(str(scalar(database, "select max(id) from recon.run")))
    assert scalar(database, "select received from recon.run where id = %s", rid) == {"ci": 3}

    async def finish(api: Api) -> None:
        assert (await apply(api, database, rid))["state"] == "done"

    run(open_mode(database), finish)
    assert rows(database, RELS) == [("bnd-vm-1", "runs_on", "bnd-esx-1"), ("bnd-vm-2", "runs_on", "bnd-esx-1")]
    before = counts(database)

    # The same bundle again, as a separate program: nothing changes.
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "CAIRN_URL": server}
    done = subprocess.run(  # noqa: S603 (this interpreter, a module of the project)
        [sys.executable, "-m", "cairn.recon.load", str(path)], env=env, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    second = int(str(scalar(database, "select max(id) from recon.run")))
    assert second > rid
    assert asyncio.run(process(database)) >= 1
    assert scalar(database, "select state from recon.run where id = %s", second) == "done"
    assert counts(database) == before


def test_ac3_the_command_line_reports_a_link_to_a_key_that_is_not_in_the_bundle(
    database: str, server: str, tmp_path: Path
) -> None:
    _source(database)
    bad = demo_bundle()
    cis = bad["cis"]
    assert isinstance(cis, list)
    cis[1]["links"] = [{"rel_type": "runs_on", "to": "esx-9"}]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    assert load.main([str(path), "--url", server], out, err) == 1
    assert 'item "vm-1": the link runs_on goes to the key "esx-9", which is not in the bundle' in err.getvalue()
    assert scalar(database, "select count(*) from recon.run") == 0

    # Cairn refuses: the source is unknown. Nothing stays open.
    path.write_text(json.dumps(demo_bundle("no-such-source")), encoding="utf-8")
    assert load.main([str(path), "--url", server], out, err) == 2
    assert "open a run: Cairn answered 404" in err.getvalue()
    # A file that is not JSON.
    path.write_text("{", encoding="utf-8")
    assert load.main([str(path), "--url", server], out, err) == 1
    assert "not JSON" in err.getvalue()


def test_a_batch_cairn_refuses_aborts_the_run() -> None:
    calls: list[tuple[str, str]] = []

    def send(method: str, path: str, body: object) -> tuple[int, object]:
        calls.append((method, path))
        if path.endswith("/runs"):
            return 201, {"id": 7, "state": "open"}
        if path.endswith("/records"):
            return 403, {"detail": "only the client of the source sends records"}
        return 200, {"id": 7, "state": "cancelled"}

    with pytest.raises(load.LoadError, match="only the client of the source sends records"):
        load.load(bundle.parse(demo_bundle()), send)
    assert calls[-1] == ("POST", "/sources/bundle-demo/runs/7/abort")


def test_the_loader_uses_the_standard_library_only_and_no_definer_function(database: str) -> None:
    code = "import sys, cairn.recon.load; print(','.join(sorted(m for m in sys.modules if m.split('.')[0] in "
    code += "('fastapi', 'pydantic', 'psycopg', 'starlette', 'httpx', 'requests'))))"
    done = subprocess.run(  # noqa: S603 (this interpreter, a module of the project)
        [sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert done.stdout.strip() == ""
    assert (
        scalar(
            database,
            "select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            "where n.nspname = 'recon' and p.proname = 'load_bundle' and not p.prosecdef",
        )
        == 1
    )


# --- Review fixes ---------------------------------------------------------------------------------------------------


def test_the_loader_follows_no_redirect_so_the_token_stays_with_cairn(tmp_path: Path) -> None:
    import http.server

    seen: list[str | None] = []

    class Elsewhere(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (the name http.server calls)
            seen.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        do_POST = do_GET  # noqa: N815

        def log_message(self, *args: object) -> None:
            pass

    other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere)

    class Moved(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{other.server_port}/steal")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args: object) -> None:
            pass

    first = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Moved)
    for srv in (other, first):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        send = load.http_sender(f"http://127.0.0.1:{first.server_port}", "secret-token", {}, timeout=10)
        status, _ = send("POST", "/sources/bundle-demo/runs", {})
        assert status == 302
        assert seen == []
        path = tmp_path / "bundle.json"
        path.write_text(json.dumps(demo_bundle()), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        assert load.main([str(path), "--url", f"http://127.0.0.1:{first.server_port}"], out, err) == 2
        assert "Cairn answered 302" in err.getvalue() and seen == []
    finally:
        for srv in (other, first):
            srv.shutdown()
            srv.server_close()

    # Only http and https addresses.
    with pytest.raises(SystemExit):
        load.main([str(path), "--url", "file:///etc"], io.StringIO(), io.StringIO())


def test_a_connection_lost_during_the_load_aborts_the_run_and_is_reported(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []

    def send(method: str, path: str, body: object) -> tuple[int, object]:
        calls.append((method, path))
        if path.endswith("/runs"):
            return 201, {"id": 7, "state": "open"}
        raise ConnectionResetError("closed")

    with pytest.raises(ConnectionResetError):
        load.load(bundle.parse(demo_bundle()), send)
    assert calls[-1] == ("POST", "/sources/bundle-demo/runs/7/abort")

    # A bundle nested too deeply is not JSON Cairn reads, not a crash.
    path = tmp_path / "deep.json"
    path.write_text("[" * 200_000, encoding="utf-8")
    err = io.StringIO()
    assert load.main([str(path)], io.StringIO(), err) == 1
    assert "nested too deeply" in err.getvalue()


def test_the_api_answers_422_for_json_nested_too_deeply(database: str) -> None:
    async def scenario(api: Api) -> None:
        refused(await api("POST", "/imports/bundle", body="[" * 200_000, headers=ACTOR), 422, "not JSON")

    run(open_mode(database), scenario)
