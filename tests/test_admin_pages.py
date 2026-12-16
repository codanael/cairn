"""The Administration pages (UX plan step U17): two new filters of the API and their indexes (migration 0076).

- `GET /jobs?attention=true`: the jobs that failed or are late, the default of the Jobs page for an administrator.
  Each job says whether it is `late`.
- `GET /audit/calls?ci_id=`: the calls whose address names one item, for the link "API calls on this item".
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg
from psycopg.types.json import Jsonb

import test_api_log
import test_cmdb
from cairn.audit import store as audit_store
from cairn.jobs import store as jobs_store
from test_api_log import Client, logged, oidc, run_app, token
from test_auth import TestKey, as_dict
from test_cmdb import with_app
from test_jobs import Api, as_list, enqueue

database = test_cmdb.database  # a fresh database with every migration, for each test
key = test_api_log.key

NOW = datetime.now(UTC)


def _plan(url: str, statement: bytes, params: dict[str, object]) -> str:
    """The plan of `statement` as text, with sequential scans off: on a few rows the planner reads the table."""
    with psycopg.connect(url) as conn:
        conn.execute(b"set enable_seqscan = off")
        rows = conn.execute(b"explain " + statement, params).fetchall()
    return "\n".join(str(r[0]) for r in rows)


# --- Jobs: failed or late -------------------------------------------------------------------------------------------


def test_attention_lists_the_failed_and_late_jobs_newest_first(database: str) -> None:
    done = enqueue(database, "noop", state="done", finished_at=NOW, result=Jsonb({}))
    failed = enqueue(database, "test.boom", state="failed", attempts=3, error="ValueError: boom")
    late = enqueue(database, "noop", run_after=NOW - timedelta(minutes=30))
    waiting = enqueue(database, "noop", run_after=NOW + timedelta(minutes=5))
    stuck = enqueue(
        database, "noop", state="running", attempts=1, locked_by="w1", started_at=NOW - timedelta(minutes=20),
        heartbeat_at=NOW - timedelta(minutes=10),
    )  # fmt: skip
    alive = enqueue(
        database, "noop", state="running", attempts=1, locked_by="w2", started_at=NOW - timedelta(minutes=20),
        heartbeat_at=NOW,
    )  # fmt: skip

    async def scenario(api: Api) -> None:
        jobs = as_list(await api("GET", "/jobs", query="attention=true"))
        assert [j["id"] for j in jobs] == [stuck, late, failed]
        assert {j["id"]: j["late"] for j in jobs} == {stuck: True, late: True, failed: False}
        every = {j["id"]: j["late"] for j in as_list(await api("GET", "/jobs"))}
        assert every[done] is False and every[waiting] is False and every[alive] is False
        assert [j["id"] for j in as_list(await api("GET", "/jobs", query="attention=true&kind=test.boom"))] == [failed]
        # `state` is not used with `attention`.
        assert len(as_list(await api("GET", "/jobs", query="attention=true&state=done"))) == 3
        assert len(as_list(await api("GET", "/jobs", query="attention=true&limit=1"))) == 1

    with_app(database, scenario)


def test_attention_reads_only_the_jobs_that_are_not_done(database: str) -> None:
    plan = _plan(database, jobs_store.LIST_ATTENTION_JOBS.encode(), {"kind": None, "limit": 50})
    assert "job_attention_idx" in plan, plan


def test_a_run_now_job_is_not_late(database: str) -> None:
    async def scenario(api: Api) -> None:
        job = as_dict((await api("POST", "/jobs/schedules/cleanup_old_jobs/run")).body)
        assert job["late"] is False
        assert as_list(await api("GET", "/jobs", query="attention=true")) == []

    with_app(database, scenario)


# --- API log: the calls on one item ---------------------------------------------------------------------------------


def test_the_api_log_lists_the_calls_on_one_item(database: str, key: TestKey) -> None:
    ada = token(key, "admin", user="ada")
    owner = token(key, "product-owner", user="pat")
    rssi = token(key, "rssi", user="rosa")

    async def scenario(api: Client) -> tuple[str, str]:
        ids = []
        for name in ("log-one", "log-two"):
            reply = await api("POST", "/cis", token=ada, body={"class": "server", "name": name})
            assert reply.status == 201, reply.body
            ids.append(str(as_dict(reply.body)["id"]))
        one, two = ids
        assert (await api("PATCH", f"/cis/{one}", token=ada, body={"name": "log-one-b"})).status == 200
        assert (await api("PATCH", f"/cis/{two}", token=ada, body={"name": "log-two-b"})).status == 200
        assert (await api("DELETE", f"/cis/{one}", token=owner)).status == 403  # a refused call is kept too
        await api.flush()

        reply = await api("GET", f"/audit/calls?ci_id={one}", token=rssi)
        assert reply.status == 200, reply.body
        items = [as_dict(i) for i in as_dict(reply.body)["items"]]  # type: ignore[union-attr]
        assert [(i["method"], i["status"]) for i in items] == [("DELETE", 403), ("PATCH", 200)]
        assert all(as_dict(i["path_params"])["ci_id"] == one for i in items)
        # With the other filters.
        reply = await api("GET", f"/audit/calls?ci_id={one}&status=403", token=ada)
        assert [as_dict(i)["actor"] for i in as_dict(reply.body)["items"]] == ["pat"]  # type: ignore[union-attr]
        # Only the readers of the log.
        assert (await api("GET", f"/audit/calls?ci_id={one}", token=owner)).status == 403
        assert (await api("GET", "/audit/calls?ci_id=not-an-id", token=ada)).status == 422
        return one, two

    one, two = run_app(oidc(database), scenario, key)
    assert len(logged(database, f"path_params ->> 'ci_id' = '{two}'")) == 1


def test_the_calls_on_one_item_use_their_index(database: str) -> None:
    query, params = audit_store.list_calls(
        actor=None, statuses=None, route=None, ci_id="0193b6e0-0000-7000-8000-000000000001", since=None, until=None,
        limit=50, offset=0,
    )  # fmt: skip
    with psycopg.connect(database) as conn:
        statement = query.as_bytes(conn)
    plan = _plan(database, statement, params)
    assert "api_call_ci_idx" in plan, plan


# --- UI: the links to the Jobs page -------------------------------------------------------------------------------

UI_APP = Path(__file__).resolve().parent.parent / "ui" / "src" / "app"
JOBS_LINK = re.compile(r"""<a\b[^>]*routerLink="/jobs"[^>]*>""")


def test_every_link_to_the_jobs_page_names_its_state() -> None:
    """Jobs opens on "Failed or late" for an administrator and Data care when the address has no `state` (UX plan
    step U17). A link that means every job (the imports of a feed, the job a page added) would then hide the jobs that
    are done or waiting, so each link to the page names its state."""
    links = [
        (path.name, match.group(0))
        for path in sorted(UI_APP.glob("*.ts"))
        if not path.name.endswith(".spec.ts")
        for match in JOBS_LINK.finditer(path.read_text(encoding="utf-8"))
    ]
    assert len(links) >= 4, "the links to /jobs are not found: the pattern of this check is out of date"
    found = [f"ui/src/app/{name}: {text[:100]}" for name, text in links if "state:" not in text]
    assert not found, (
        "A link to /jobs with no state opens 'Failed or late' for an administrator: add "
        "[queryParams]=\"{ state: 'all' }\" (or `state: 'attention'`, `state: 'failed'`):\n" + "\n".join(found)
    )
