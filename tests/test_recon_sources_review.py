"""Reconciliation, step 1, after review (ADR 0028, migration 0032): limits and races of the push API.

- A batch body over 10 MiB gets 413, by its Content-Length or while it streams (chunked); the caller is authenticated
  before the body is read.
- A loaded run blocks the next run of its source; two `open` at the same time get the same 422 as one after the other.
- A batch that comes after `complete` is refused; `complete` waits for a batch in flight. `complete` sent again after
  a success returns the run. A failed run leaves the latest state of the records alone.
- Settings: no secret by key name or in a URL; `token_url` and the like are allowed. A change of the settings alone
  moves the source's row_version. A run never writes as `admin`. The organization of a source does not change while a
  run is open or loaded.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg
from starlette.types import Message

from cairn import migrate
from cairn.app import create_app
from cairn.config import Settings
from cairn.recon.api import MAX_BYTES
from test_auth import DEAD_URL, Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "recon review test"}
MIB = 1024 * 1024


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("recon-review-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_review_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def refused(reply: Answer, code: int, *words: str) -> None:
    assert reply.status == code, (reply.status, reply.body)
    text = json.dumps(reply.body)
    for word in words:
        assert word in text, (word, text)


def scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return row[0]


def records(kind: str, *keys: str) -> dict[str, object]:
    return {"records": [{"type": kind, "key": k, "payload": {"name": k}} for k in keys]}


async def new_source(api: Api, code: str, **more: object) -> str:
    """A push source of a new organization; returns the organization's id."""
    org = as_dict((await api("POST", "/organizations", body={"name": f"Org {code}"}, headers=ACTOR)).body)["id"]
    body = {"code": code, "label": code, "kind": "push", "organization_id": org, **more}
    ok(await api("POST", "/sources", body=body, headers=ACTOR), 201)
    return str(org)


# --- The size of a batch ---------------------------------------------------------------------------------------------


async def raw_call(
    settings: Settings, issuer: FakeIssuer, chunks: list[bytes], head: list[tuple[bytes, bytes]]
) -> tuple[int, int, object]:
    """POST a batch made of `chunks` (more_body between them) with the headers `head`. Returns the status, how many
    chunks the app read and the answer."""
    app = create_app(settings, http_get=issuer.get)
    path = "/sources/vc/runs/1/records"
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "scheme": "http",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json"), *head],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
        "app": app,
    }
    read = 0
    sent: list[Message] = []

    async def receive() -> Message:
        nonlocal read
        if read >= len(chunks):
            return {"type": "http.disconnect"}
        read += 1
        return {"type": "http.request", "body": chunks[read - 1], "more_body": read < len(chunks)}

    async def send(message: Message) -> None:
        sent.append(message)

    async with app.router.lifespan_context(app):
        await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    data = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return int(start["status"]), read, json.loads(data) if data else None


def test_a_batch_over_the_limit_by_its_content_length_gets_413_before_it_is_read(key: TestKey) -> None:
    token = mint(key, claims(realm_access={"roles": ["importer"]}, sub="sub-feeder"))
    head = [(b"content-length", str(MAX_BYTES + 1).encode()), (b"authorization", f"Bearer {token}".encode())]
    status, read, body = asyncio.run(raw_call(oidc(), FakeIssuer([key]), [b"{}"], head))
    assert status == 413, body
    assert read == 0
    assert "too large" in json.dumps(body)


def test_a_chunked_batch_over_the_limit_gets_413_while_it_streams(key: TestKey) -> None:
    token = mint(key, claims(realm_access={"roles": ["importer"]}, sub="sub-feeder"))
    chunks = [b"{" + b" " * (MIB - 1)] + [b" " * MIB] * 20  # 21 MiB, no Content-Length
    head = [(b"transfer-encoding", b"chunked"), (b"authorization", f"Bearer {token}".encode())]
    status, read, body = asyncio.run(raw_call(oidc(), FakeIssuer([key]), chunks, head))
    assert status == 413, body
    # It stopped soon after the limit, not at the end of the body.
    assert read <= MAX_BYTES // MIB + 1 < len(chunks)


def test_the_caller_is_authenticated_before_the_body_is_read(key: TestKey) -> None:
    chunks = [b" " * MIB] * 12
    status, read, _ = asyncio.run(raw_call(oidc(), FakeIssuer([key]), chunks, [(b"transfer-encoding", b"chunked")]))
    assert status == 401
    assert read == 0


def test_a_bad_batch_gets_422_with_the_place_of_the_error_and_no_data() -> None:
    settings = Settings(database_url=DEAD_URL)
    status, _, body = asyncio.run(raw_call(settings, FakeIssuer([]), [b'{"records": [{"type": "vm"}]}'], []))
    assert status == 422, body
    detail = as_dict(body)["detail"]
    assert isinstance(detail, list)
    assert ["body", "records", 0, "key"] in [as_dict(d)["loc"] for d in detail]
    status, _, body = asyncio.run(raw_call(settings, FakeIssuer([]), [b'{"records": [{"type": "vm", "secret-x'], []))
    assert status == 422, body
    assert "secret-x" not in json.dumps(body)


def test_the_openapi_document_keeps_the_schema_of_a_batch() -> None:
    op = create_app().openapi()["paths"]["/sources/{code}/runs/{run_id}/records"]["post"]
    schema = op["requestBody"]["content"]["application/json"]["schema"]
    assert schema["required"] == ["records"]
    assert "payload" in schema["properties"]["records"]["items"]["properties"]
    assert "413" in op["responses"]
    assert "OrganizationRef" in create_app().openapi()["components"]["schemas"]


# --- Runs ------------------------------------------------------------------------------------------------------------


def test_a_loaded_run_blocks_the_next_run_and_complete_may_be_sent_again(database: str) -> None:
    async def scenario(api: Api) -> None:
        await new_source(api, "vc")
        rid = ok(await api("POST", "/sources/vc/runs", body={"full": True}, headers=ACTOR), 201)["id"]
        ok(await api("POST", f"/sources/vc/runs/{rid}/records", body=records("vm", "a", "b"), headers=ACTOR))
        done = ok(await api("POST", f"/sources/vc/runs/{rid}/complete", body={"counts": {"vm": 2}}, headers=ACTOR))
        assert done["state"] == "loaded"
        # A retry of complete (the answer was lost): the same run, nothing changes.
        again = ok(await api("POST", f"/sources/vc/runs/{rid}/complete", body={"counts": {"vm": 2}}, headers=ACTOR))
        assert again == done
        # Other counts on a loaded run: refused, the run stays loaded.
        refused(
            await api("POST", f"/sources/vc/runs/{rid}/complete", body={"counts": {"vm": 3}}, headers=ACTOR),
            422,
            "the run is loaded",
        )
        # A second open while the run is loaded: refused, and it names the run.
        refused(await api("POST", "/sources/vc/runs", body={}, headers=ACTOR), 422, f"run {rid}, loaded")
        ok(await api("POST", f"/sources/vc/runs/{rid}/abort", headers=ACTOR))
        nxt = ok(await api("POST", "/sources/vc/runs", body={}, headers=ACTOR), 201)["id"]
        # A failed run leaves the latest state of the records alone.
        body = {"records": [{"type": "vm", "key": "a", "payload": {"name": "changed"}}]}
        ok(await api("POST", f"/sources/vc/runs/{nxt}/records", body=body, headers=ACTOR))
        refused(
            await api("POST", f"/sources/vc/runs/{nxt}/complete", body={"counts": {"vm": 5}}, headers=ACTOR),
            409,
            "vm: 5 sent, 1 arrived",
        )
        # So does a cancelled one.
        third = ok(await api("POST", "/sources/vc/runs", body={}, headers=ACTOR), 201)["id"]
        ok(await api("POST", f"/sources/vc/runs/{third}/records", body=body, headers=ACTOR))
        ok(await api("POST", f"/sources/vc/runs/{third}/abort", headers=ACTOR))

    run(Settings(database_url=database), scenario)
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select external_key, payload ->> 'name', last_seen_run from recon.source_record order by 1"
        ).fetchall()
        assert [(k, n) for k, n, _ in rows] == [("a", "a"), ("b", "b")]
        assert conn.execute(b"select count(*) from recon.run_record").fetchone() == (0,)


def _wait_blocked(url: str, pid: int) -> None:
    """Wait until the backend `pid` waits for a lock."""
    for _ in range(200):
        if scalar(url, "select wait_event_type from pg_stat_activity where pid = %s", pid) == "Lock":
            return
        time.sleep(0.05)
    raise AssertionError("the second call never waited for the first")


Call = tuple[str, tuple[object, ...]]


def _race(url: str, first: Call, second: Call) -> tuple[object, psycopg.Error | None]:
    """Run `first` in a transaction, then `second` in another one that waits for it; commit the first. Returns the
    result of the second, or its error."""
    with psycopg.connect(url) as one, psycopg.connect(url) as two, ThreadPoolExecutor(1) as pool:
        one.execute(first[0].encode(), first[1])

        def go() -> object:
            with two.transaction():
                row = two.execute(second[0].encode(), second[1]).fetchone()
            return None if row is None else row[0]

        future = pool.submit(go)
        _wait_blocked(url, two.info.backend_pid)
        one.commit()
        try:
            return future.result(timeout=30), None
        except psycopg.Error as exc:
            return None, exc


def _prepare(database: str, code: str) -> int:
    """A source `code` with an open run that holds the record `vm a`; returns the run."""

    async def scenario(api: Api) -> int:
        await new_source(api, code)
        rid = ok(await api("POST", f"/sources/{code}/runs", body={}, headers=ACTOR), 201)["id"]
        ok(await api("POST", f"/sources/{code}/runs/{rid}/records", body=records("vm", "a"), headers=ACTOR))
        assert isinstance(rid, int)
        return rid

    return run(Settings(database_url=database), scenario)


def test_a_batch_that_races_complete_is_refused_and_complete_waits_for_a_batch_in_flight(database: str) -> None:
    rid = _prepare(database, "vc")
    batch_b = json.dumps(records("vm", "b")["records"])
    # complete first: the batch waits for the lock of the run, then finds it loaded.
    result, error = _race(
        database,
        ("select recon.complete_run('vc', %s, %s::jsonb)", (rid, '{"vm": 1}')),
        ("select recon.send_records('vc', %s, %s::jsonb)", (rid, batch_b)),
    )
    assert result is None and isinstance(error, psycopg.Error)
    assert error.sqlstate == "CMD01" and "the run is loaded" in str(error)
    assert scalar(database, "select string_agg(external_key, ',') from recon.source_record") == "a"
    assert scalar(database, "select received from recon.run where id = %s", rid) == {"vm": 1}

    # A batch first: complete waits for it and counts it.
    with psycopg.connect(database) as conn:
        conn.execute(b"select recon.abort_run('vc', %s)", (rid,))
        nxt = conn.execute(b"select (recon.open_run('vc', false, '{}', 'auto') ->> 'id')::bigint").fetchone()
    assert nxt is not None
    result, error = _race(
        database,
        ("select recon.send_records('vc', %s, %s::jsonb)", (nxt[0], batch_b)),
        ("select recon.complete_run('vc', %s, %s::jsonb)", (nxt[0], '{"vm": 1}')),
    )
    assert error is None, error
    done = as_dict(result)
    assert done["state"] == "loaded" and done["received"] == {"vm": 1}


def test_two_opens_at_the_same_time_get_the_answer_of_one_after_the_other(database: str) -> None:
    async def scenario(api: Api) -> None:
        await new_source(api, "vc")

    run(Settings(database_url=database), scenario)
    open_sql: Call = ("select recon.open_run('vc', false, '{}', 'auto')", ())
    result, error = _race(database, open_sql, open_sql)
    assert result is None and isinstance(error, psycopg.Error)
    first = scalar(database, "select id from recon.run")
    assert error.sqlstate == "CMD01", error.sqlstate
    assert f"run {first}, open" in str(error)
    assert scalar(database, "select count(*) from recon.run") == 1


# --- Sources ---------------------------------------------------------------------------------------------------------


def test_settings_hold_no_secret_by_key_or_in_a_url(database: str) -> None:
    refused_settings = [
        {"admin_password": "x"},
        {"adminPassword": "x"},
        {"bind": {"passphrase": "x"}},
        {"apiKey": "x"},
        {"api-key": "x"},
        {"client_secret": "x"},
        {"credentials": "x"},
        {"bearer": "x"},
        {"auth": [{"token": "x"}]},
        {"private_key": "x"},
        {"url": "ldaps://cn=admin:hunter2@ldap.example.test"},
        {"hosts": ["https://ok.example.test", "https://u:p@vc.example.test/sdk"]},
    ]
    allowed_settings = [
        {"token_url": "https://kc.example.test/token"},
        {"token_file": "/var/run/secrets/token"},
        {"password_attribute": "userPassword"},
        {"secret_name": "the secret"},
        {"url": "https://vc.example.test:443/sdk", "user": "svc-cairn"},
        {"mail": "mailto:ops@example.test", "base_dn": "dc=example,dc=test"},
        {"key": "vm", "keys": ["a"]},
    ]
    with psycopg.connect(database) as conn:
        for settings in refused_settings:
            row = conn.execute(b"select recon.secret_setting(%s::jsonb)", (json.dumps(settings),)).fetchone()
            assert row is not None and row[0] is not None, settings
        for settings in allowed_settings:
            row = conn.execute(b"select recon.secret_setting(%s::jsonb)", (json.dumps(settings),)).fetchone()
            assert row == (None,), settings

    async def scenario(api: Api) -> None:
        await new_source(api, "ldap", kind="connector", connector="ldap")
        bad = {"config": {"settings": {"url": "ldaps://cn=admin:hunter2@ldap.example.test"}}}
        refused(await api("PATCH", "/sources/ldap", body=bad, headers=ACTOR), 422, "no password")
        good = {"config": {"settings": {"token_url": "https://kc/token"}, "secret_name": "ldap"}}
        ok(await api("PATCH", "/sources/ldap", body=good, headers=ACTOR))

    run(Settings(database_url=database), scenario)
    assert "hunter2" not in json.dumps(scalar(database, "select jsonb_agg(diff) from recon.config_history"))


def test_a_change_of_the_settings_alone_moves_the_row_version(database: str) -> None:
    async def scenario(api: Api) -> None:
        await new_source(api, "vc", kind="connector", connector="vcenter", config={"settings": {"url": "https://a"}})
        v = ok(await api("GET", "/sources/vc"))["row_version"]
        assert isinstance(v, int)
        changed = ok(
            await api(
                "PATCH",
                "/sources/vc",
                body={"config": {"settings": {"url": "https://b"}}, "row_version": v},
                headers=ACTOR,
            )
        )
        assert changed["row_version"] == v + 1
        # A second administrator who read the old version gets 409.
        stale = {"config": {"settings": {"url": "https://c"}}, "row_version": v}
        refused(await api("PATCH", "/sources/vc", body=stale, headers=ACTOR), 409)
        # The same settings again change nothing.
        same = ok(await api("PATCH", "/sources/vc", body={"config": {"settings": {"url": "https://b"}}}, headers=ACTOR))
        assert same["row_version"] == v + 1
        # A change of the source and of its settings together: one version more, not two.
        both = {"label": "VC", "config": {"settings": {"url": "https://d"}}, "row_version": v + 1}
        assert ok(await api("PATCH", "/sources/vc", body=both, headers=ACTOR))["row_version"] == v + 2

    run(Settings(database_url=database), scenario)


def test_a_run_never_writes_as_an_administrator(database: str) -> None:
    async def scenario(api: Api) -> None:
        await new_source(api, "vc")
        refused(await api("PATCH", "/sources/vc", body={"roles": ["importer", "admin"]}, headers=ACTOR), 422)

    run(Settings(database_url=database), scenario)
    with psycopg.connect(database) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(b"update recon.source set roles = '{importer,admin}' where code = 'vc'")


def test_the_organization_of_a_source_does_not_change_while_a_run_is_open_or_loaded(database: str) -> None:
    async def scenario(api: Api) -> None:
        await new_source(api, "vc")
        other = as_dict((await api("POST", "/organizations", body={"name": "Other"}, headers=ACTOR)).body)["id"]
        rid = ok(await api("POST", "/sources/vc/runs", body={}, headers=ACTOR), 201)["id"]
        move = {"organization_id": other}
        refused(await api("PATCH", "/sources/vc", body=move, headers=ACTOR), 422, "while a run of it is open")
        ok(await api("POST", f"/sources/vc/runs/{rid}/complete", body={"counts": {}}, headers=ACTOR))
        refused(await api("PATCH", "/sources/vc", body=move, headers=ACTOR), 422, "open or loaded")
        ok(await api("POST", f"/sources/vc/runs/{rid}/abort", headers=ACTOR))
        moved = ok(await api("PATCH", "/sources/vc", body=move, headers=ACTOR))
        assert as_dict(moved["organization"])["id"] == other

    run(Settings(database_url=database), scenario)
