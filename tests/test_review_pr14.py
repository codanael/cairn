"""Tests added after the owner's review of PR #14 (intent 7): bounded labels, trace context, SQL spans, lock files."""

import asyncio
import json
import re
import shutil
import subprocess
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():  # the kit's default container has no runtime dependencies
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk", "opentelemetry.exporter.otlp.proto.http"):
        pytest.importorskip(_module)

import psycopg  # noqa: E402
from opentelemetry.sdk.metrics.export import HistogramDataPoint, InMemoryMetricReader  # noqa: E402
from opentelemetry.sdk.trace import ReadableSpan  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: E402
from starlette.types import Message  # noqa: E402

from asgi import running  # noqa: E402
from cairn import db, migrate  # noqa: E402
from cairn.app import create_app  # noqa: E402
from cairn.config import Settings  # noqa: E402
from cairn.telemetry import Telemetry  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DEAD_URL = "postgresql://nobody@127.0.0.1:1/none"
TRACE_ID = "0af7651916cd43dd8448eb211c80319c"
PARENT_ID = "b7ad6b7169203331"


def make_telemetry(settings: Settings) -> tuple[Telemetry, InMemorySpanExporter, InMemoryMetricReader]:
    spans, reader = InMemorySpanExporter(), InMemoryMetricReader()
    telemetry = Telemetry.create(settings, metric_readers=[reader])
    telemetry.tracer_provider.add_span_processor(SimpleSpanProcessor(spans))
    return telemetry, spans, reader


def request(settings: Settings, path: str, headers: list[tuple[bytes, bytes]] | None = None, db_url: str = DEAD_URL):
    """Serve one GET through the app; return (status, spans, metric data points)."""
    settings = Settings(database_url=db_url)
    telemetry, spans, reader = make_telemetry(settings)
    app = create_app(settings, telemetry)

    async def scenario() -> int:
        async with running(app) as a:
            sent: list[Message] = []

            async def receive() -> Message:
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message: Message) -> None:
                sent.append(message)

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
                "headers": headers or [],
                "client": ("127.0.0.1", 1),
                "server": ("testserver", 80),
                "app": a,
            }
            await a(scope, receive, send)  # type: ignore[arg-type]
            return int(next(m for m in sent if m["type"] == "http.response.start")["status"])

    try:
        status = asyncio.run(scenario())
    finally:
        telemetry.shutdown()
    points: list[HistogramDataPoint] = []
    data = reader.get_metrics_data()
    for rm in data.resource_metrics if data else []:
        for sm in rm.scope_metrics:
            for m in sm.metrics:
                if m.name == "http.server.request.duration":
                    points.extend(p for p in m.data.data_points if isinstance(p, HistogramDataPoint))
    return status, list(spans.get_finished_spans()), points


def test_ac3_unmatched_path_adds_no_route_label_and_no_path_in_span_name() -> None:
    status, spans, points = request(Settings(database_url=DEAD_URL), "/scan/abc123")
    assert status == 404
    (span,) = spans
    assert span.name == "GET"
    assert span.attributes is not None
    assert "http.route" not in span.attributes
    assert points
    assert all("http.route" not in p.attributes for p in points)
    assert all("abc123" not in str(p.attributes) for p in points)


def test_ac3_matched_route_keeps_its_template() -> None:
    _, spans, points = request(Settings(database_url=DEAD_URL), "/healthz")
    assert spans[0].name == "GET /healthz"
    assert {p.attributes["http.route"] for p in points} == {"/healthz"}


def test_ac3_incoming_w3c_trace_context_is_continued() -> None:
    headers = [(b"traceparent", f"00-{TRACE_ID}-{PARENT_ID}-01".encode()), (b"tracestate", b"vendor=abc")]
    _, spans, _ = request(Settings(database_url=DEAD_URL), "/healthz", headers)
    (span,) = spans
    assert span.context is not None and span.parent is not None
    assert format(span.context.trace_id, "032x") == TRACE_ID
    assert format(span.parent.span_id, "016x") == PARENT_ID
    assert span.context.trace_state.get("vendor") == "abc"


def test_ac3_without_trace_context_the_span_is_a_root() -> None:
    _, spans, _ = request(Settings(database_url=DEAD_URL), "/healthz")
    assert spans[0].parent is None


def sql_spans(spans: list[ReadableSpan]) -> list[ReadableSpan]:
    return [s for s in spans if s.name.startswith("postgresql")]


def test_ac3_readyz_ping_is_a_sql_span_under_the_request_span(postgres: Postgres) -> None:
    url = f"postgresql://?host={postgres.socket_dir}&dbname=postgres"
    # More time than the probe's 0.8 s: a new connection on a busy CI runner can take longer (see test_api_skeleton).
    status, spans, _ = request(Settings(database_url=url, ready_timeout_seconds=10.0), "/readyz", db_url=url)
    assert status == 200
    (ping,) = sql_spans(spans)
    (server,) = [s for s in spans if s.name == "GET /readyz"]
    assert ping.parent is not None and server.context is not None
    assert ping.parent.span_id == server.context.span_id
    assert ping.attributes is not None
    assert str(ping.attributes).find(str(postgres.socket_dir)) == -1  # no connection string in attributes


def test_ac3_failed_ping_marks_the_span_as_error() -> None:
    status, spans, _ = request(Settings(database_url=DEAD_URL), "/readyz")
    assert status == 503
    (ping,) = sql_spans(spans)
    assert not ping.status.is_ok
    assert ping.attributes is not None and "nobody" not in str(ping.attributes)


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    import time

    name = f"r_{time.monotonic_ns()}"
    with psycopg.connect(f"postgresql://?host={postgres.socket_dir}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"')
    yield f"postgresql://?host={postgres.socket_dir}&dbname={name}"


def test_ac4_each_migration_file_is_a_span_without_sql_text(database: str, tmp_path: Path) -> None:
    (tmp_path / "0001_a.sql").write_text("create table secret_table_name (n int);")
    (tmp_path / "0002_b.sql").write_text("create table other (n int);")
    spans = InMemorySpanExporter()
    telemetry = Telemetry.create(Settings(database_url=database))
    telemetry.tracer_provider.add_span_processor(SimpleSpanProcessor(spans))
    try:
        migrate.migrate(database, tmp_path, telemetry.tracer_provider.get_tracer("t"))
    finally:
        telemetry.shutdown()
    finished = sql_spans(list(spans.get_finished_spans()))
    assert [s.attributes["cairn.migration.file"] for s in finished if s.attributes] == ["0001_a.sql", "0002_b.sql"]
    assert "secret_table_name" not in str([s.attributes for s in finished])


def test_ac4_migrate_command_logs_json_through_the_api_formatter(
    database: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CAIRN_DATABASE_URL", database)
    assert migrate.main() == 0
    lines = [json.loads(x) for x in capsys.readouterr().err.splitlines() if x.strip()]
    assert any(rec["message"] == "applied migration 0001_baseline.sql" for rec in lines)
    done = [rec for rec in lines if rec["message"] == f"migrations applied: {len(migrate.discover())}"]
    assert done and "trace_id" in done[0]


def test_ac4_migrate_command_reports_bad_configuration_as_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("CAIRN_DATABASE_URL", raising=False)
    assert migrate.main() == 2
    (line,) = [x for x in capsys.readouterr().err.splitlines() if x.strip()]
    assert json.loads(line)["level"] == "ERROR"


def test_ac3_ping_signature_needs_a_tracer() -> None:
    assert "tracer" in db.ping.__annotations__


# --- the generated requirement files cannot drift from uv.lock ------------------------------------


def lock_packages() -> dict[str, tuple[str, set[str]]]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    out: dict[str, tuple[str, set[str]]] = {}
    for pkg in lock["package"]:
        hashes = {w["hash"].removeprefix("sha256:") for w in pkg.get("wheels", [])}
        if "sdist" in pkg:
            hashes.add(pkg["sdist"]["hash"].removeprefix("sha256:"))
        out[pkg["name"]] = (pkg["version"], hashes)
    return out


def pinned(path: Path) -> dict[str, tuple[str, set[str]]]:
    text = path.read_text(encoding="utf-8").replace("\\\n", " ")
    found: dict[str, tuple[str, set[str]]] = {}
    for line in text.splitlines():
        m = re.match(r"^([A-Za-z0-9_.-]+)==([^\s;]+)", line)
        if m:
            found[m.group(1).lower().replace("_", "-")] = (
                m.group(2),
                set(re.findall(r"--hash=sha256:([0-9a-f]+)", line)),
            )
    return found


@pytest.mark.parametrize("name", ["ci", "deploy"])
def test_requirements_files_match_uv_lock(name: str) -> None:
    locked = lock_packages()
    req = pinned(ROOT / name / "requirements.txt")
    assert req
    for package, (version, hashes) in req.items():
        assert package in locked, package
        assert locked[package][0] == version, package
        assert hashes and hashes <= locked[package][1], package
    assert "fastapi" in req


def test_deploy_requirements_are_the_runtime_subset_of_ci() -> None:
    assert set(pinned(ROOT / "deploy" / "requirements.txt")) < set(pinned(ROOT / "ci" / "requirements.txt"))


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is only on developer machines")
@pytest.mark.parametrize("name, flags", [("ci", []), ("deploy", ["--no-dev"])])
def test_requirements_files_equal_uv_export(name: str, flags: list[str]) -> None:
    out = subprocess.run(
        ["uv", "export", "--frozen", "--no-emit-project", *flags, "--format", "requirements-txt"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    body = lambda t: [x for x in t.splitlines() if not x.startswith("#")]  # noqa: E731
    assert body(out) == body((ROOT / name / "requirements.txt").read_text(encoding="utf-8"))
