"""Log of API calls (roadmap 1.4, ADR 0014): every write call and every refused call is kept, after the response.

Each call is written by a background writer in its own transaction, never in the transaction of the request. Tests
wait for it with `ApiLog.flush()`. A failure to write the log never fails the request, and it is counted and logged.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import replace

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg
from fastapi import FastAPI
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from psycopg_pool import AsyncConnectionPool

from cairn import migrate
from cairn.app import create_app
from cairn.audit.api import ApiLog
from cairn.audit.log import ApiCall
from cairn.config import Settings
from cairn.jobs import worker
from cairn.jobs.api import REGISTRY
from cairn.telemetry import Telemetry
from test_auth import AUDIENCE, Answer, FakeIssuer, TestKey, as_dict, call, claims, mint, oidc

worker.load_handlers()  # the job kinds of every module, `audit.cleanup_api_log` among them


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("api-log-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"api_log_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def token(key: TestKey, *roles: str, user: str = "ana") -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


class Client:
    """The app in its lifespan, and a way to wait for the log."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app

    async def __call__(self, method: str, path: str, **kwargs: object) -> Answer:
        return await call(self.app, method, path, **kwargs)  # type: ignore[arg-type]

    async def flush(self) -> None:
        api_log: ApiLog = self.app.state.api_log
        await api_log.flush()


def run_app[T](
    settings: Settings,
    scenario: Callable[[Client], Awaitable[T]],
    key: TestKey | None = None,
    telemetry: Telemetry | None = None,
) -> T:
    app = create_app(settings, telemetry, http_get=FakeIssuer([key] if key else []).get)

    async def go() -> T:
        async with app.router.lifespan_context(app):
            return await scenario(Client(app))

    return asyncio.run(go())


def logged(url: str, where: str = "true") -> list[dict[str, object]]:
    """The rows of the log, oldest first, as JSON."""
    with psycopg.connect(url) as conn:
        found = conn.execute(
            f"select to_jsonb(c) from audit.api_call c where {where} order by c.id".encode()  # noqa: S608 (test SQL)
        ).fetchall()
    return [as_dict(r[0]) for r in found]


def scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return row[0]


def open_mode(url: str, **extra: int) -> Settings:
    return Settings(database_url=url, **extra)  # type: ignore[arg-type]


# --- AC1: writes are logged ------------------------------------------------------------------------------------------


def test_ac1_a_write_is_logged_with_actor_route_status_and_change_set(database: str, key: TestKey) -> None:
    admin = token(key, "admin", user="ada")

    async def scenario(api: Client) -> str:
        created = await api(
            "POST",
            "/cis",
            token=admin,
            body={"class": "server", "name": "log-srv-1"},
            headers={"X-Cairn-Origin": "ui", "X-Change-Reason": "racked"},
        )
        assert created.status == 201, created.body
        ci = str(as_dict(created.body)["id"])
        changed = await api("PATCH", f"/cis/{ci}", token=admin, body={"name": "log-srv-2"})
        assert changed.status == 200, changed.body
        await api.flush()
        return ci

    ci = run_app(oidc(database), scenario, key)
    rows = logged(database)
    post = next(r for r in rows if r["method"] == "POST")
    assert post["route"] == "/cis" and post["status"] == 201 and post["path_params"] == {}
    assert post["actor"] == "ada" and post["actor_subject"] == "sub-ada"
    assert post["roles"] == ["admin"] and post["client_id"] == "cairn-ui" and post["origin"] == "ui"
    assert isinstance(post["duration_ms"], int) and post["duration_ms"] >= 0
    assert isinstance(post["trace_id"], str) and len(post["trace_id"]) == 32
    # The change set of the call: the same request id, the one the call wrote.
    change_set = scalar(database, "select id from cmdb.change_set where request_id = %s::uuid", post["request_id"])
    assert post["change_set_id"] == change_set
    assert scalar(database, "select reason from cmdb.change_set where id = %s", change_set) == "racked"
    patch = next(r for r in rows if r["method"] == "PATCH")
    assert patch["route"] == "/cis/{ci_id}" and patch["path_params"] == {"ci_id": ci}
    assert patch["status"] == 200 and patch["origin"] == "api" and patch["change_set_id"] not in (None, change_set)


def test_ac1_writes_of_other_modules_and_failed_writes_are_logged_too(database: str, key: TestKey) -> None:
    admin = token(key, "admin")

    async def scenario(api: Client) -> None:
        assert (await api("POST", "/jobs/schedules/cleanup_api_log/run", token=admin)).status == 201
        missing = "00000000-0000-0000-0000-000000000001"
        assert (await api("DELETE", f"/cis/{missing}", token=admin)).status == 404
        await api.flush()

    run_app(oidc(database), scenario, key)
    rows = logged(database)
    run = next(r for r in rows if r["route"] == "/jobs/schedules/{name}/run")
    assert run["status"] == 201 and run["path_params"] == {"name": "cleanup_api_log"} and run["change_set_id"] is None
    gone = next(r for r in rows if r["method"] == "DELETE")
    assert gone["status"] == 404 and gone["route"] == "/cis/{ci_id}"
    # A failed write committed nothing: no change set is named.
    assert gone["change_set_id"] is None


def test_ac1_sign_in_off_keeps_the_declared_actor(database: str) -> None:
    async def scenario(api: Client) -> None:
        reply = await api("POST", "/cis", body={"class": "server", "name": "x1"}, headers={"X-Actor": "%C5%81ukasz"})
        assert reply.status == 201
        await api.flush()

    run_app(open_mode(database), scenario)
    (row,) = logged(database)
    assert row["actor"] == "Łukasz" and row["actor_subject"] is None and row["roles"] == []
    assert row["client_id"] is None and row["change_set_id"] is not None


# --- AC2: refused calls are logged, reads are not --------------------------------------------------------------------


def test_ac2_a_refused_call_is_logged(database: str, key: TestKey) -> None:
    reader = token(key, "risk-manager", user="rita")
    nobody = token(key, user="nora")

    async def scenario(api: Client) -> None:
        assert (await api("POST", "/cis", token=reader, body={"class": "server", "name": "x"})).status == 403
        assert (await api("GET", "/cis", token=nobody)).status == 403
        assert (await api("DELETE", "/relationships/00000000-0000-0000-0000-000000000001")).status == 401
        assert (await api("GET", "/cis", token="not-a-token")).status == 401  # noqa: S106
        await api.flush()

    run_app(oidc(database), scenario, key)
    rows = logged(database)
    write = next(r for r in rows if r["method"] == "POST")
    assert write["status"] == 403 and write["actor"] == "rita" and write["roles"] == ["risk-manager"]
    assert write["change_set_id"] is None
    read = next(r for r in rows if r["method"] == "GET" and r["status"] == 403)
    assert read["actor"] == "nora" and read["roles"] == [] and read["route"] == "/cis"
    no_token = next(r for r in rows if r["method"] == "DELETE")
    assert no_token["status"] == 401 and no_token["actor"] is None and no_token["actor_subject"] is None
    assert no_token["path_params"] == {"rel_id": "00000000-0000-0000-0000-000000000001"}
    bad = next(r for r in rows if r["method"] == "GET" and r["status"] == 401)
    assert bad["actor"] is None and bad["roles"] == []


def test_ac2_a_403_of_the_database_rights_is_logged(database: str, key: TestKey) -> None:
    owner = token(key, "importer", user="pat")  # creates servers, may not delete them (ADR 0066: not a product owner)

    async def scenario(api: Client) -> None:
        created = await api("POST", "/cis", token=owner, body={"class": "server", "name": "srv-po"})
        assert created.status == 201
        ci = as_dict(created.body)["id"]
        assert (await api("DELETE", f"/cis/{ci}", token=owner)).status == 403  # CMD03: not on servers
        await api.flush()

    run_app(oidc(database), scenario, key)
    (refused,) = logged(database, "method = 'DELETE'")
    assert refused["status"] == 403 and refused["actor"] == "pat" and refused["change_set_id"] is None


def test_ac2_reads_are_not_logged(database: str, key: TestKey) -> None:
    reader = token(key, "rssi", user="rosa")

    async def scenario(api: Client) -> None:
        for path in ("/cis", "/classes", "/jobs", "/rights", "/me", "/config", "/healthz", "/audit/calls"):
            assert (await api("GET", path, token=reader)).status == 200, path
        assert (await api("GET", "/cis/00000000-0000-0000-0000-000000000001", token=reader)).status == 404
        assert (await api("POST", "/no/such/route", token=reader)).status in (404, 405)
        await api.flush()

    run_app(oidc(database), scenario, key)
    assert logged(database) == []


# --- AC3: no body, no token, no query string -------------------------------------------------------------------------


def test_ac3_no_token_body_or_query_string_is_stored(database: str, key: TestKey) -> None:
    importer = token(key, "importer", user="ivan")
    marker = "secret-body-marker-7f3a"

    async def scenario(api: Client) -> None:
        reply = await api("POST", "/imports/cis?apply=true", token=importer, body=f"class,name\nserver,{marker}\n")
        assert reply.status == 200, reply.body
        created = await api("POST", "/cis", token=importer, body={"class": "server", "name": f"{marker}-2"})
        assert created.status == 201
        await api.flush()

    run_app(oidc(database), scenario, key)
    rows = logged(database)
    assert {r["route"] for r in rows} >= {"/imports/cis", "/cis"}
    text = json.dumps(rows)
    assert marker not in text
    assert importer not in text and importer.split(".")[1] not in text
    assert "apply" not in text
    columns = scalar(
        database,
        "select string_agg(column_name, ',') from information_schema.columns "
        "where table_schema = 'audit' and table_name = 'api_call'",
    )
    for forbidden in ("body", "token", "query", "header", "authorization"):
        assert forbidden not in str(columns), forbidden


# --- AC4: a failure to log never fails the request, and it is visible ------------------------------------------------


def _dropped(reader: InMemoryMetricReader) -> dict[str, int]:
    data = reader.get_metrics_data()
    found: dict[str, int] = {}
    for rm in data.resource_metrics if data else []:
        for sm in rm.scope_metrics:
            for metric in sm.metrics:
                if metric.name == "cairn.api_log.dropped":
                    for point in metric.data.data_points:  # type: ignore[union-attr]
                        reason = str((point.attributes or {}).get("reason"))
                        found[reason] = found.get(reason, 0) + int(point.value)  # type: ignore[union-attr]
    return found


def test_ac4_a_failure_to_write_the_log_does_not_fail_the_request(
    database: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with psycopg.connect(database) as conn:
        conn.execute(b"alter table audit.api_call rename to api_call_away")
    reader = InMemoryMetricReader()
    settings = open_mode(database)
    telemetry = Telemetry.create(settings, metric_readers=[reader])

    async def scenario(api: Client) -> None:
        reply = await api("POST", "/cis", body={"class": "server", "name": "still-works"})
        assert reply.status == 201, reply.body
        await api.flush()

    try:
        run_app(settings, scenario, telemetry=telemetry)
        assert _dropped(reader).get("error") == 1
    finally:
        telemetry.shutdown()
    assert scalar(database, "select count(*) from cmdb.ci where name = 'still-works'") == 1
    lines = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.startswith("{")]
    lost = [r for r in lines if r["message"] == "api log entries lost"]
    assert lost and lost[0]["api_log_reason"] == "error" and lost[0]["level"] == "ERROR"
    assert lost[0]["api_log_count"] == 1 and "error_type" in lost[0]


def test_ac4_a_full_queue_drops_and_counts_without_waiting() -> None:
    reader = InMemoryMetricReader()
    telemetry = Telemetry.create(Settings(database_url="postgresql://nobody@127.0.0.1:1/none"), metric_readers=[reader])

    async def scenario() -> None:
        pool = AsyncConnectionPool("postgresql://nobody@127.0.0.1:1/none", open=False)
        api_log = ApiLog(pool, telemetry, capacity=2)  # not started: nothing takes calls out of the queue
        call_ = ApiCall(
            at="2026-12-08T10:00:00+00:00",
            method="POST",
            route="/cis",
            status=201,
            request_id="00000000-0000-0000-0000-000000000001",
            duration_ms=1,
            actor="ada",  # a known caller: anonymous calls are dropped earlier, see the test below
        )
        for _ in range(5):
            api_log.record(call_)  # never raises, never waits

    try:
        asyncio.run(scenario())
        assert _dropped(reader).get("full") == 3
    finally:
        telemetry.shutdown()


def test_ac4_the_buffer_size_is_a_setting() -> None:
    env = {"CAIRN_DATABASE_URL": "postgresql://x/y"}
    assert Settings.from_env(env).api_log_buffer == 10_000
    assert Settings.from_env({**env, "CAIRN_API_LOG_BUFFER": "500"}).api_log_buffer == 500


# --- AC5: retention --------------------------------------------------------------------------------------------------


def _insert_call(url: str, days_ago: int) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(
            b"insert into audit.api_call (at, method, route, status, origin, request_id, duration_ms) "
            b"values (now() - make_interval(days => %s), 'POST', '/cis', 201, 'api', gen_random_uuid(), 1)",
            (days_ago,),
        )


def test_ac5_a_daily_job_deletes_old_entries(database: str) -> None:
    schedule = scalar(
        database,
        "select jsonb_build_object('kind', kind, 'cron', cron, 'payload', payload, 'enabled', enabled) "
        "from jobs.job_schedule where name = 'cleanup_api_log'",
    )
    assert schedule == {
        "kind": "audit.cleanup_api_log",
        "cron": "30 3 * * *",
        "payload": {"days": 365},
        "enabled": True,
    }
    assert "audit.cleanup_api_log" in REGISTRY.kinds()
    for days in (400, 366, 364, 1):
        _insert_call(database, days)
    with psycopg.connect(database) as conn:
        row = conn.execute(
            b"insert into jobs.job (kind, payload, schedule_name, created_by) "
            b"select kind, payload, name, 'test' from jobs.job_schedule where name = 'cleanup_api_log' returning id"
        ).fetchone()
    assert row is not None
    job_id = row[0]

    async def scenario() -> None:
        telemetry = Telemetry.create(Settings(database_url=database))
        try:
            async with AsyncConnectionPool(database, min_size=1, max_size=2, open=False) as pool:
                assert await worker.Worker(pool, telemetry, REGISTRY, "test-worker").run_once()
        finally:
            telemetry.shutdown()

    asyncio.run(scenario())
    job = scalar(
        database, "select jsonb_build_object('state', state, 'result', result) from jobs.job where id = %s", job_id
    )
    assert job == {"state": "done", "result": {"deleted": 2}}
    assert scalar(database, "select count(*) from audit.api_call") == 2

    # Another number of days, from the payload.
    with psycopg.connect(database) as conn:
        conn.execute(
            b"insert into jobs.job (kind, payload, created_by) values ('audit.cleanup_api_log', '{\"days\": 2}', 't')"
        )
    asyncio.run(scenario())
    assert scalar(database, "select count(*) from audit.api_call") == 1


# --- AC6: GET /audit/calls -------------------------------------------------------------------------------------------


def test_ac6_only_admin_and_rssi_read_the_log(database: str, key: TestKey) -> None:
    async def scenario(api: Client) -> None:
        for role in ("admin", "rssi"):
            reply = await api("GET", "/audit/calls", token=token(key, role))
            assert reply.status == 200, role
        for role in ("product-owner", "importer", "risk-manager", "it-manager"):
            reply = await api("GET", "/audit/calls", token=token(key, role))
            assert reply.status == 403, role
            assert "only an administrator or the RSSI" in str(as_dict(reply.body)["detail"])
        assert (await api("GET", "/audit/calls")).status == 401
        await api.flush()

    run_app(oidc(database), scenario, key)
    # The refusals are in the log too.
    assert len(logged(database, "route = '/audit/calls' and status = 403")) == 4


def test_ac6_sign_in_off_reads_the_log(database: str) -> None:
    async def scenario(api: Client) -> None:
        assert (await api("POST", "/cis", body={"class": "server", "name": "o1"})).status == 201
        await api.flush()
        page = as_dict((await api("GET", "/audit/calls")).body)
        assert page["more"] is False and page["limit"] == 50 and page["offset"] == 0
        items = page["items"]
        assert isinstance(items, list) and len(items) == 1
        item = as_dict(items[0])
        expected = {
            "method",
            "route",
            "path_params",
            "status",
            "actor",
            "actor_subject",
            "roles",
            "origin",
            "client_id",
            "request_id",
            "trace_id",
            "duration_ms",
            "change_set_id",
            "at",
            "id",
        }
        assert expected <= set(item)

    run_app(open_mode(database), scenario)


def test_ac6_filters_and_pages(database: str, key: TestKey) -> None:
    ada, rita = token(key, "admin", user="ada"), token(key, "risk-manager", user="rita")

    async def scenario(api: Client) -> None:
        for n in range(3):
            assert (await api("POST", "/cis", token=ada, body={"class": "server", "name": f"f{n}"})).status == 201
        assert (await api("POST", "/cis", token=rita, body={"class": "server", "name": "no"})).status == 403
        assert (await api("PATCH", "/jobs/schedules/cleanup_api_log", token=ada, body={"enabled": True})).status == 200
        assert (await api("GET", "/cis")).status == 401
        await api.flush()

        async def page(query: str) -> dict[str, object]:
            reply = await api("GET", f"/audit/calls?{query}", token=ada)
            assert reply.status == 200, (query, reply.body)
            return as_dict(reply.body)

        def items(p: dict[str, object]) -> list[dict[str, object]]:
            found = p["items"]
            assert isinstance(found, list)
            return [as_dict(i) for i in found]

        everything = items(await page(""))
        assert len(everything) == 6
        assert [i["id"] for i in everything] == sorted((i["id"] for i in everything), reverse=True)  # newest first
        assert {i["actor"] for i in items(await page("actor=rita"))} == {"rita"}
        refused = items(await page("status=401&status=403"))
        assert sorted(int(str(i["status"])) for i in refused) == [401, 403]
        assert len(items(await page("status=201"))) == 3
        assert {i["route"] for i in items(await page("route=/jobs/schedules/%7Bname%7D"))} == {"/jobs/schedules/{name}"}
        first = await page("limit=2")
        assert len(items(first)) == 2 and first["more"] is True
        last = await page("limit=2&offset=4")
        assert len(items(last)) == 2 and last["more"] is False
        at = str(everything[2]["at"]).replace("+", "%2B")
        newer = items(await page(f"from={at}"))
        older = items(await page(f"to={at}"))
        assert len(newer) + len(older) == 6 and everything[2]["id"] in [i["id"] for i in newer]
        assert items(await page("from=2000-01-01T00:00:00Z&to=2000-01-02T00:00:00Z")) == []
        # Times need a time zone; a bad status is refused.
        assert (await api("GET", "/audit/calls?from=2026-01-01T00:00:00", token=ada)).status == 422
        assert (await api("GET", "/audit/calls?status=99", token=ada)).status == 422

    run_app(oidc(database), scenario, key)


def test_ac1_a_machine_client_is_logged_with_its_client_id(database: str, key: TestKey) -> None:
    """A token of the client credentials flow: the client id comes from `azp`."""
    machine = mint(
        key,
        claims(
            azp=AUDIENCE,
            client_id=AUDIENCE,
            preferred_username="service-account-cairn",
            realm_access={"roles": ["importer"]},
            sub="sub-machine",
        ),
    )

    async def scenario(api: Client) -> None:
        assert (await api("POST", "/cis", token=machine, body={"class": "server", "name": "m1"})).status == 201
        await api.flush()

    run_app(oidc(database), scenario, key)
    (row,) = logged(database)
    assert row["client_id"] == AUDIENCE and row["actor"] == "service-account-cairn"


# --- Review fixes: bad values, partial matches, floods, shutdown -----------------------------------------------------


def _calls(n: int, **fields: object) -> list[ApiCall]:
    base: dict[str, object] = {"at": "2026-12-08T10:00:00+00:00", "method": "POST", "route": "/cis", "status": 201}
    base.update(fields)
    return [
        ApiCall(request_id=f"00000000-0000-0000-0000-{i:012d}", duration_ms=i, **base)  # type: ignore[arg-type]
        for i in range(n)
    ]


def _written(reader: InMemoryMetricReader) -> int:
    data = reader.get_metrics_data()
    return sum(
        int(point.value)  # type: ignore[union-attr]
        for rm in (data.resource_metrics if data else [])
        for sm in rm.scope_metrics
        for metric in sm.metrics
        if metric.name == "cairn.api_log.written"
        for point in metric.data.data_points
    )


def run_log[T](url: str, scenario: Callable[[ApiLog], Awaitable[T]], **log_args: int) -> tuple[T, dict[str, int], int]:
    """An `ApiLog` on its own pool (connected), not started: the scenario starts it. Returns what was dropped, by
    reason, and how many calls were written."""
    reader = InMemoryMetricReader()
    telemetry = Telemetry.create(Settings(database_url=url), metric_readers=[reader])

    async def go() -> T:
        async with AsyncConnectionPool(url, min_size=1, max_size=2, open=False) as pool:
            await pool.wait()
            return await scenario(ApiLog(pool, telemetry, **log_args))

    try:
        result = asyncio.run(go())
        return result, _dropped(reader), _written(reader)
    finally:
        telemetry.shutdown()


def test_control_characters_in_a_path_parameter_or_x_actor_are_stored_as_replacement_characters(database: str) -> None:
    """A NUL cannot be stored in jsonb or text: it must not cost the entry, nor the other entries of its batch."""

    async def scenario(api: Client) -> None:
        assert (await api("POST", "/cis", body={"class": "server", "name": "fine"})).status == 201
        bad = await api("PATCH", "/cis/a\x00b\x1bc", body={"name": "x"}, headers={"X-Actor": "%00bob%1Bx"})
        assert bad.status == 422
        await api.flush()

    run_app(open_mode(database), scenario)
    rows = logged(database)
    assert len(rows) == 2
    bad_row = next(r for r in rows if r["method"] == "PATCH")
    assert bad_row["path_params"] == {"ci_id": "a\ufffdb\ufffdc"} and bad_row["actor"] == "\ufffdbob\ufffdx"


def test_a_batch_the_database_refuses_is_split_so_one_bad_call_costs_one_entry(database: str) -> None:
    good = _calls(7)
    bad_uuid = replace(good[0], request_id="not-a-uuid")  # DataError
    bad_trace = replace(good[1], trace_id="not-hex")  # IntegrityError (check constraint)
    batch = [*good[:3], bad_uuid, *good[3:], bad_trace]

    async def scenario(api_log: ApiLog) -> None:
        for call_ in batch:
            api_log.record(call_)
        api_log.start()  # after the records: one batch
        await api_log.flush()
        await api_log.stop()

    _, dropped, written = run_log(database, scenario)
    assert dropped == {"error": 2} and written == 7
    assert sorted(int(str(r["duration_ms"])) for r in logged(database)) == list(range(7))


def test_a_wrong_method_on_a_known_path_is_not_logged(database: str, key: TestKey) -> None:
    """`POST /ui/x` matches `/ui/{path:path}` only by its path; the answer is 405 and nothing was routed."""
    admin = token(key, "admin")

    async def scenario(api: Client) -> None:
        for who in (admin, None):
            for path in ("/ui/x", "/ui/anything/goes", "/healthz", "/config", "/readyz"):
                assert (await api("POST", path, token=who)).status == 405, path
            assert (await api("PUT", "/cis", token=who)).status == 405
        assert (await api("POST", "/cis", token=admin, body={"class": "server", "name": "real"})).status == 201
        await api.flush()

    run_app(oidc(database), scenario, key)
    assert [(r["method"], r["route"], r["status"]) for r in logged(database)] == [("POST", "/cis", 201)]


def test_anonymous_calls_are_dropped_first_once_the_queue_is_half_full() -> None:
    reader = InMemoryMetricReader()
    url = "postgresql://nobody@127.0.0.1:1/none"
    telemetry = Telemetry.create(Settings(database_url=url), metric_readers=[reader])
    (anonymous,) = _calls(1, status=401)
    (known,) = _calls(1, actor="ada")

    async def scenario() -> int:
        api_log = ApiLog(AsyncConnectionPool(url, open=False), telemetry, capacity=4)  # not started
        api_log.record(anonymous)
        api_log.record(anonymous)  # half full now
        api_log.record(anonymous)  # dropped: room is kept for known callers
        api_log.record(known)
        api_log.record(known)  # full
        api_log.record(known)  # dropped: full
        return api_log._queue.qsize()  # noqa: SLF001

    try:
        assert asyncio.run(scenario()) == 4
        assert _dropped(reader) == {"full_anonymous": 1, "full": 1}
    finally:
        telemetry.shutdown()


def test_stop_writes_what_is_queued(database: str) -> None:
    async def scenario(api_log: ApiLog) -> None:
        api_log.start()
        for call_ in _calls(450):  # more than two batches
            api_log.record(call_)
        await api_log.stop()  # no flush before: stop writes the queue
        api_log.record(_calls(1)[0])  # after stop: dropped and counted

    _, dropped, written = run_log(database, scenario)
    assert written == 450 and dropped == {"shutdown": 1}
    assert scalar(database, "select count(*) from audit.api_call") == 450


def test_stop_counts_what_it_cannot_write_in_time(database: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("cairn.audit.log.STOP_SECONDS", 0.5)
    with psycopg.connect(database) as lock:
        lock.execute(b"lock table audit.api_call in access exclusive mode")  # the writer waits on it

        async def scenario(api_log: ApiLog) -> float:
            api_log.start()
            for call_ in _calls(250):  # one batch in flight, the rest in the queue
                api_log.record(call_)
            began = time.monotonic()
            # The lock is held until the test ends, so a stop that waits for the write would never return. The outer
            # limit only catches that hang: how long the cancel of the blocked write takes depends on the machine.
            await asyncio.wait_for(api_log.stop(), 30)
            return time.monotonic() - began

        took, dropped, written = run_log(database, scenario)
        lock.rollback()
    assert took >= 0.5  # it waited STOP_SECONDS for the write
    assert dropped == {"shutdown": 250} and written == 0
    assert scalar(database, "select count(*) from audit.api_call") == 0


def test_stop_does_not_wait_when_the_database_was_never_reached() -> None:
    url = "postgresql://nobody@127.0.0.1:1/none?connect_timeout=1"
    reader = InMemoryMetricReader()
    telemetry = Telemetry.create(Settings(database_url=url), metric_readers=[reader])

    async def scenario() -> float:
        async with AsyncConnectionPool(url, min_size=1, open=False) as pool:
            api_log = ApiLog(pool, telemetry)
            api_log.start()
            api_log.record(_calls(1)[0])
            await asyncio.sleep(0.2)  # the writer is waiting for a connection
            began = time.monotonic()
            await api_log.stop()
            return time.monotonic() - began

    try:
        assert asyncio.run(scenario()) < 0.5
        assert _dropped(reader) == {"shutdown": 1}
    finally:
        telemetry.shutdown()
