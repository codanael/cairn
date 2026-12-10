"""Reconciliation, step 9: the connector toolkit (roadmap 4.5, ADR 0035, migration 0040).

- A sample connector of about 20 lines runs with both sinks: `HttpSink` (the push API, as a script outside Cairn) and
  `DbSink` (the job `recon.collect` in the worker), and its records become items and people.
- `run_connector` sends batches of 5,000, counts by type, completes, and aborts the run on any error; it never logs a
  payload.
- `dry_run` runs a connector in mode review and reads the plan.
- A connector source with a `schedule` setting has one row of jobs.job_schedule; secrets are read by name only.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import logging
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool", "uvicorn"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.config import Settings
from cairn.recon import collect, sdk
from cairn.recon.sdk import Config, Record
from test_auth import Api, run
from test_recon_bundle import server  # noqa: F401  (the API on a free port, for HttpSink)
from test_recon_match import get_run, new_org, ok, process, scalar

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "recon sdk test"}


# --- The sample connector: about 20 lines --------------------------------------------------------------------------


class Sample:
    """Hosts and the people who run them, from a small made-up system."""

    name = "sample"
    record_types = ("host", "person")
    mapping = ({"record_type": "host", "target": "identity", "may_create": True},)

    def collect(self, config: Config) -> Iterator[Record]:
        for n in range(int(str(config.settings.get("hosts", 2)))):
            yield Record(
                "host",
                f"h{n}",
                {"class": "server", "name": f"sdk-host-{n}", "lifecycle": "active",
                 "identifiers": {"serial_number": f"SDK-{n}"}},
            )  # fmt: skip
        yield Record("person", "u1", {"name": "Sam Sample", "username": "ssample"})


# --- Fixtures and helpers ------------------------------------------------------------------------------------------


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_sdk_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def rows(url: str, sql: str, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode(), params).fetchall()


async def approve_and_finish(api: Api, url: str, rid: int) -> dict[str, object]:
    await process(url)
    found = await get_run(api, rid)
    if found["state"] == "planned":
        ok(await api("POST", f"/sync-runs/approve?run_id={rid}", headers=ACTOR))
        await process(url)
        found = await get_run(api, rid)
    return found


class FakeSink:
    """Keeps what a sink was asked to do."""

    def __init__(self, fail_at: str = "") -> None:
        self.calls: list[tuple[str, object]] = []
        self.fail_at = fail_at

    def open(self, source: str, *, full: bool, record_types: Sequence[str], mode: str) -> int:
        self.calls.append(("open", (source, full, list(record_types), mode)))
        return 7

    def send(self, source: str, run_id: int, records: Sequence[Record], first: int) -> None:
        if self.fail_at == "send":
            raise sdk.SinkError("send records: Cairn answered 403: no")
        self.calls.append(("send", (first, len(records))))

    def complete(self, source: str, run_id: int, counts: Mapping[str, int]) -> dict[str, object]:
        self.calls.append(("complete", dict(counts)))
        return {"id": run_id, "state": "loaded"}

    def abort(self, source: str, run_id: int) -> None:
        self.calls.append(("abort", run_id))


# --- run_connector, without a database -------------------------------------------------------------------------------


def test_run_connector_sends_batches_of_5000_counts_and_completes(caplog: pytest.LogCaptureFixture) -> None:
    records = [Record("vm", f"vm-{n}", {"name": f"canary-{n}"}) for n in range(12_001)]
    records.append(Record("host", "h", {"name": "canary-host"}))
    sink = FakeSink()
    with caplog.at_level(logging.DEBUG, logger="cairn.recon.sdk"):
        done = sdk.run_connector(sdk.ListConnector(records, ("vm",)), sink, Config(source="s"))
    assert done.run_id == 7 and done.state == "loaded" and done.counts == {"vm": 12_001, "host": 1}
    assert sink.calls[0] == ("open", ("s", True, ["vm"], "auto"))
    assert [c[1] for c in sink.calls if c[0] == "send"] == [(1, 5000), (5001, 5000), (10_001, 2002)]
    assert sink.calls[-1] == ("complete", {"vm": 12_001, "host": 1})
    # Only counts are logged, never a payload.
    logged = " ".join(r.getMessage() + json.dumps(r.__dict__, default=str) for r in caplog.records)
    assert "canary" not in logged and "12002" in logged.replace(" ", "")


def test_run_connector_aborts_the_run_on_any_error() -> None:
    def broken(config: Config) -> Iterator[Record]:
        yield Record("vm", "a", {})
        raise ConnectionError("the system is away")

    class Broken(sdk.ListConnector):
        def collect(self, config: Config) -> Iterator[Record]:
            return broken(config)

    sink = FakeSink()
    with pytest.raises(ConnectionError):
        sdk.run_connector(Broken([]), sink, Config(source="s"))
    assert sink.calls[-1] == ("abort", 7)

    # The same key twice would fail the counts at `complete`: refused before.
    sink = FakeSink()
    twice = [Record("vm", "a", {}), Record("vm", "a", {"x": 1})]
    with pytest.raises(sdk.ConnectorError, match="twice"):
        sdk.run_connector(sdk.ListConnector(twice), sink, Config(source="s"))
    assert sink.calls[-1] == ("abort", 7)
    with pytest.raises(sdk.ConnectorError, match="bad record type"):
        sdk.run_connector(sdk.ListConnector([Record("VM", "a", {})]), FakeSink(), Config(source="s"))

    # Cairn refuses a batch: the run is aborted, the refusal raised.
    sink = FakeSink("send")
    with pytest.raises(sdk.SinkError, match="403"):
        sdk.run_connector(sdk.ListConnector([Record("vm", "a", {})]), sink, Config(source="s"))
    assert sink.calls[-1] == ("abort", 7)


def test_secrets_are_read_by_name_and_never_shown(tmp_path: Path) -> None:
    assert sdk.read_secret("ldap-bind", {"CAIRN_SECRET_LDAP_BIND": "s3cret"}) == "s3cret"
    (tmp_path / "vc.token").write_text("t0ken\n", encoding="utf-8")
    assert sdk.read_secret("vc.token", {}, str(tmp_path)) == "t0ken"
    with pytest.raises(KeyError) as missing:
        sdk.read_secret("nope", {}, str(tmp_path))
    assert "nope" in str(missing.value)
    with pytest.raises(KeyError):
        sdk.read_secret("..", {}, str(tmp_path))
    assert "s3cret" not in repr(Config(source="s", settings={}, secret="s3cret"))  # noqa: S106 (a made-up secret)
    assert "tok" not in repr(sdk.HttpSink.connect("http://127.0.0.1:9", "tok"))
    with pytest.raises(ValueError, match="http or https"):
        sdk.HttpSink.connect("file:///etc/passwd", "tok")


def test_the_sdk_uses_the_standard_library_only() -> None:
    import subprocess
    import sys

    root = Path(__file__).resolve().parent.parent
    code = "import sys, cairn.recon.sdk; print(','.join(sorted(m for m in sys.modules if m.split('.')[0] in "
    code += "('fastapi', 'pydantic', 'psycopg', 'starlette', 'httpx', 'requests'))))"
    done = subprocess.run(  # noqa: S603 (this interpreter, a module of the project)
        [sys.executable, "-c", code], env={"PYTHONPATH": str(root / "src")}, capture_output=True, text=True, check=True
    )
    assert done.stdout.strip() == ""


# --- Acceptance: the sample connector with both sinks ----------------------------------------------------------------


async def sample_source(api: Api, code: str, kind: str = "push", **extra: object) -> str:
    org = await new_org(api, f"Org of {code}")
    body: dict[str, object] = {"code": code, "label": code, "kind": kind, "organization_id": org,
                               "subject": f"sub-{code}", **extra}  # fmt: skip
    ok(await api("POST", "/sources", body=body, headers=ACTOR), 201)
    return org


def test_ac_the_sample_connector_runs_with_the_http_sink(database: str, server: str) -> None:  # noqa: F811
    async def setup(api: Api) -> None:
        await sample_source(api, "sample-http")
        ok(await api("PUT", "/sources/sample-http/mapping", body={"rows": list(Sample.mapping)}, headers=ACTOR))

    run(open_mode(database), setup)
    sink = sdk.HttpSink.connect(server, None, {"X-Actor": "sample script"})
    done = sdk.run_connector(Sample(), sink, Config(source="sample-http", settings={"hosts": 3}))
    assert done.state == "loaded" and done.counts == {"host": 3, "person": 1}

    async def finish(api: Api) -> None:
        found = await approve_and_finish(api, database, done.run_id)
        assert found["state"] == "done", found

    run(open_mode(database), finish)
    assert rows(database, "select name from cmdb.ci order by name") == [
        ("sdk-host-0",),
        ("sdk-host-1",),
        ("sdk-host-2",),
    ]
    assert rows(database, "select name, external_id from party.party where kind = 'person'") == [("Sam Sample", "u1")]

    # The test helper: the same connector in mode review; the plan is read, nothing is written.
    plan = sdk.dry_run(
        Sample(), sink, Config(source="sample-http", settings={"hosts": 4}), wait=lambda: asyncio.run(process(database))
    )
    assert plan.state == "planned"
    assert plan.actions()["h3"] == "create"
    assert plan.actions().get("h0", "unchanged") == "unchanged"
    assert scalar(database, "select count(*) from cmdb.ci") == 3


def test_ac_the_sample_connector_runs_with_the_db_sink_in_the_worker(
    database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str | None] = []

    class Watched(Sample):
        def collect(self, config: Config) -> Iterator[Record]:
            seen.append(config.secret)
            yield from super().collect(config)

    collect.register_connector("ldap", Watched)
    monkeypatch.setenv("CAIRN_SECRET_SAMPLE_TOKEN", "the-secret-value")
    try:

        async def scenario(api: Api) -> None:
            config = {"settings": {"hosts": 2, "schedule": "0 2 * * *"}, "secret_name": "sample-token"}
            await sample_source(api, "sample-db", "connector", connector="ldap", config=config)
            # One schedule row per scheduled source: the Jobs page shows it and runs it now.
            schedule = rows(database, "select kind, payload, cron from jobs.job_schedule where name = %s",
                            "recon_collect_sample_db")  # fmt: skip
            assert schedule == [("recon.collect", {"source": "sample-db"}, "0 2 * * *")]
            job = ok(await api("POST", "/jobs/schedules/recon_collect_sample_db/run", headers=ACTOR), 201)
            await process(database)
            result = scalar(database, "select result from jobs.job where id = %s", job["id"])
            assert isinstance(result, dict) and result["state"] == "loaded", result
            assert result["records"] == {"host": 2, "person": 1}
            # The job result and error hold no secret and no payload.
            text = json.dumps(rows(database, "select result, error from jobs.job"))
            assert "the-secret-value" not in text and "Sam Sample" not in text and "sdk-host" not in text
            rid = int(result["run_id"])
            found = await approve_and_finish(api, database, rid)
            assert found["state"] == "done", found
            # The default mapping of the connector was given to the source, which had none.
            mapping = ok(await api("GET", "/sources/sample-db/mapping"))
            assert mapping["rows"][0]["target"] == "identity"  # type: ignore[index]
            # Written as the source, with change sets of origin sync.
            assert rows(
                database,
                "select distinct s.origin, s.actor from cmdb.ci_history h "
                "join cmdb.change_set s on s.id = h.change_set_id",
            ) == [("sync", "source:sample-db")]
            assert rows(database, "select started_by from recon.run where id = %s", rid) == [("source:sample-db",)]

            # Clearing the schedule deletes its row.
            ok(await api("PATCH", "/sources/sample-db", body={"config": {"settings": {"hosts": 2}}}, headers=ACTOR))
            assert scalar(database, "select count(*) from jobs.job_schedule where kind = 'recon.collect'") == 0

        run(open_mode(database), scenario)
    finally:
        collect.unregister_connector("ldap")
    assert seen == ["the-secret-value"]
    assert rows(database, "select name from cmdb.ci order by name") == [("sdk-host-0",), ("sdk-host-1",)]
    assert rows(database, "select name from party.party where kind = 'person'") == [("Sam Sample",)]


def test_a_connector_that_fails_aborts_its_run_and_the_job_names_no_data(database: str) -> None:
    class Failing(Sample):
        def collect(self, config: Config) -> Iterator[Record]:
            yield Record("host", "h0", {"name": "x"})
            raise RuntimeError("cn=Secret Person,ou=people: connection lost")

    collect.register_connector("ldap", Failing)
    try:

        async def scenario(api: Api) -> None:
            await sample_source(api, "sample-fail", "connector", connector="ldap")
            with psycopg.connect(database) as conn:
                conn.execute(b"insert into jobs.job (kind, payload, created_by, max_attempts) "
                             b"values ('recon.collect', '{\"source\": \"sample-fail\"}', 'test', 1)")  # fmt: skip
            await process(database)
            assert rows(database, "select state from recon.run") == [("cancelled",)]
            error = scalar(database, "select error from jobs.job where kind = 'recon.collect'")
            assert "the connector ldap failed (RuntimeError)" in str(error)
            assert "Secret Person" not in str(error)

            # A source turned off collects nothing; a schedule on a source that is not a connector is refused.
            ok(await api("PATCH", "/sources/sample-fail", body={"enabled": False}, headers=ACTOR))
            with psycopg.connect(database) as conn:
                conn.execute(b"insert into jobs.job (kind, payload, created_by) "
                             b"values ('recon.collect', '{\"source\": \"sample-fail\"}', 'test')")  # fmt: skip
            await process(database)
            assert scalar(database, "select result from jobs.job where kind = 'recon.collect' and state = 'done'") == {
                "source": "sample-fail", "state": "off"}  # fmt: skip
            await sample_source(api, "plain-push")
            reply = await api("PATCH", "/sources/plain-push",
                              body={"config": {"settings": {"schedule": "0 2 * * *"}}}, headers=ACTOR)  # fmt: skip
            assert reply.status == 422 and "only a connector source" in json.dumps(reply.body)

        run(open_mode(database), scenario)
    finally:
        collect.unregister_connector("ldap")
