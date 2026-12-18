"""The jobs refresh table statistics after a large change (migration 0089): which tables, how many rows, and when.

The database answers of the jobs are given by name (`FakeDb`): what is tested is what the job asks, and in which order.
- `vuln.match` analyzes the exposures and matches before it computes the reach, and the reach after it.
- `recon.run` analyzes after it records the end of the run, only for a run that is done, and the software lists too.
- A refresh that fails never fails the job.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator, Mapping

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import psycopg
from psycopg_pool import AsyncConnectionPool

import cairn.recon.jobs  # registers the job kinds
import cairn.vuln.jobs  # noqa: F401  registers vuln.match
from cairn.config import Settings
from cairn.jobs import store as jobs_store
from cairn.jobs.api import REGISTRY, JobContext
from cairn.telemetry import Telemetry
from test_tenancy_rls import _new_database

type Answer = object | Callable[[], object]


class FakeDb(jobs_store.Db):
    """Answers statements by name, and records every call; the refresh `analyze after` is recorded, never run."""

    def __init__(self, pool: AsyncConnectionPool, telemetry: Telemetry, answers: Mapping[str, Answer]) -> None:
        super().__init__(pool, telemetry)
        self.answers = answers
        self.calls: list[tuple[str, int, list[str]]] = []  # the refreshes: (name, rows, tables)
        self.names: list[str] = []

    async def run(
        self,
        conn: psycopg.AsyncConnection,
        name: str,
        sql: str,
        params: Mapping[str, object] | None = None,
        *,
        quiet: bool = False,
    ) -> object | None:
        self.names.append(name)
        if name == "analyze after":
            assert params is not None
            self.calls.append((name, int(str(params["rows"])), list(params["tables"])))  # type: ignore[call-overload]
            answer = self.answers[name]
            if callable(answer):
                return answer()
            return answer
        if name in self.answers:
            return self.answers[name]
        return await super().run(conn, name, sql, params, quiet=quiet)


def raises() -> object:
    raise psycopg.errors.InsufficientPrivilege("no")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "analyze_jobs")


def job(url: str, kind: str, payload: dict[str, object], answers: Mapping[str, Answer]) -> tuple[FakeDb, object]:
    async def main() -> tuple[FakeDb, object]:
        telemetry = Telemetry.create(Settings(database_url=url))
        try:
            async with AsyncConnectionPool(url, min_size=1, max_size=2, open=False) as pool:
                db = FakeDb(pool, telemetry, answers)
                ctx = JobContext(1, kind, 1, logging.getLogger("test"), db)
                handler: Callable[[JobContext, dict[str, object]], Awaitable[object]] = REGISTRY.get(kind)  # type: ignore[assignment]
                return db, await handler(ctx, payload)
        finally:
            telemetry.shutdown()

    return asyncio.run(main())


MATCH = {
    "vuln start match": None,
    "vuln run match": {"versions_changed": 1000, "opened": 6000, "closed": 0, "updated": 4000},
    "vuln refresh reach": 0,
    "analyze after": True,
}


def test_match_analyzes_exposures_before_the_reach_and_the_reach_after_it(database: str) -> None:
    db, _ = job(database, "vuln.match", {}, MATCH)
    assert db.calls == [
        ("analyze after", 11000, ["vuln.exposure", "vuln.version_match"]),
        ("analyze after", 11000, ["vuln.ci_reach"]),
    ]
    first, last = db.names.index("analyze after"), len(db.names) - 1 - db.names[::-1].index("analyze after")
    assert db.names.index("vuln refresh reach") in range(first + 1, last)


def test_a_refresh_that_fails_does_not_fail_the_job(database: str) -> None:
    db, result = job(database, "vuln.match", {}, {**MATCH, "analyze after": raises})
    assert isinstance(result, dict) and result["opened"] == 6000
    assert len(db.calls) == 2


def run_answers(counts: dict[str, int], state: str) -> dict[str, Answer]:
    return {
        "recon run identity": {"state": "applying", "source": "s", "roles": [], "subject": None},
        "recon party pending": False,
        "recon software pending": False,
        "recon apply info": {
            "state": "applying",
            "roles": [],
            "subject": None,
            "source": "s",
            "uid": "u",
            "applied_batch": 0,
            "batches": {},
        },  # fmt: skip
        "recon finish apply": {"state": state},
        "recon run counts": {"counts": counts},
        "analyze after": True,
    }


CI_TABLES = ["cmdb.ci", "cmdb.ci_rel", "cmdb.ci_identifier", "recon.ci_attr_claim"]
SOFTWARE = ["vuln.software_list", "vuln.software_item", "vuln.list_ci", "vuln.ci_package"]


def test_a_run_that_is_done_analyzes_its_items_and_its_software_lists_after_its_end(database: str) -> None:
    counts = {"create": 6000, "update": 5000, "software_created": 20, "software_unchanged": 900}
    db, result = job(database, "recon.run", {"run_id": 1}, run_answers(counts, "done"))
    assert isinstance(result, dict) and result["state"] == "done"
    # Many lists and few items: the software tables are refreshed on their own.
    assert [(rows, tables) for _, rows, tables in db.calls][0] == (11000, CI_TABLES)
    assert db.calls[1][2] == SOFTWARE and db.calls[1][1] >= 10000
    assert db.names.index("recon run counts") < db.names.index("analyze after")


def test_a_few_items_and_many_lists_still_refresh_the_software_tables(database: str) -> None:
    counts = {"create": 3, "software_created": 50}
    db, _ = job(database, "recon.run", {"run_id": 1}, run_answers(counts, "done"))
    assert [t for _, rows, t in db.calls if rows >= 10000] == [SOFTWARE]


def test_a_run_that_is_only_planned_analyzes_nothing(database: str) -> None:
    answers = run_answers({"create": 50000}, "planned")
    answers["recon run identity"] = {"state": "loaded", "source": "s", "roles": [], "subject": None}
    answers["recon apply slot"] = {"busy": False}
    answers["recon prepare"] = {"state": "planned"}
    db, result = job(database, "recon.run", {"run_id": 1}, answers)
    assert isinstance(result, dict) and result["state"] == "planned"
    assert db.calls == []


def test_a_refresh_that_fails_leaves_the_run_done(database: str) -> None:
    answers = run_answers({"create": 50000}, "done")
    answers["analyze after"] = raises
    db, result = job(database, "recon.run", {"run_id": 1}, answers)
    assert isinstance(result, dict) and result["state"] == "done"
    assert len(db.calls) == 2
