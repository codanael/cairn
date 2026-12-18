"""`cairn.sync.runs` counts every ended sync run by source code and final state (docs/monitoring.md)."""
# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("psycopg", "psycopg_pool", "opentelemetry.sdk.metrics"):
        pytest.importorskip(_module)

import psycopg
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from psycopg_pool import AsyncConnectionPool

import test_recon_apply as apply
from cairn.config import Settings
from cairn.jobs import worker
from cairn.jobs.registry import REGISTRY
from cairn.recon import jobs as recon_jobs
from cairn.telemetry import Telemetry
from test_auth import Api, FakeIssuer, TestKey, run
from test_recon_apply import database as database  # the fixture
from test_recon_apply import first_run, host, new_org, new_source, open_mode
from test_recon_match import allow_create, rec, send


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("recon-metric-key-1")


def _points(reader: InMemoryMetricReader) -> dict[tuple[str, str], int]:
    data = reader.get_metrics_data()
    found: dict[tuple[str, str], int] = {}
    for r in data.resource_metrics if data else []:
        for sm in r.scope_metrics:
            for m in sm.metrics:
                if m.name == "cairn.sync.runs":
                    for p in m.data.data_points:  # type: ignore[attr-defined]
                        a = p.attributes or {}
                        found[(str(a["cairn.source.code"]), str(a["cairn.run.state"]))] = int(p.value)
    return found


def test_a_done_run_and_a_run_refused_by_the_database_are_counted(
    database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[tuple[str, str], int] = {}  # a reader belongs to one telemetry: add up what each worker counted

    async def process(url: str) -> int:
        reader = InMemoryMetricReader()
        telemetry = Telemetry.create(Settings(database_url=url), metric_readers=[reader])
        ran = 0
        try:
            async with AsyncConnectionPool(url, min_size=1, max_size=4, open=False) as pool:
                w = worker.Worker(pool, telemetry, REGISTRY, "recon-metric-worker")
                while await w.run_once():
                    ran += 1
            for point, count in _points(reader).items():
                seen[point] = seen.get(point, 0) + count
            return ran
        finally:
            telemetry.shutdown()

    monkeypatch.setattr(apply, "process", process)

    async def scenario(api: Api) -> None:
        org = await new_org(api, "IT")
        await new_source(api, org, "good")
        await allow_create(api, "good", "host")
        await first_run(api, database, [host("a", "esx-a", "SN-A")], "good")
        assert seen.get(("good", "done")) == 1
        # The database refuses the run: the job ends `done`, the run `failed`, and the counter says so.
        await new_source(api, org, "bad")

        async def refuse(*_: object, **__: object) -> str:
            raise psycopg.errors.CheckViolation("refused")

        monkeypatch.setattr(recon_jobs, "_plan", refuse)
        await send(api, "bad", [rec("b", {"class": "host", "name": "esx-b"})])
        await process(database)
        assert seen.get(("bad", "failed")) == 1

    run(open_mode(database), scenario, FakeIssuer([key]))
