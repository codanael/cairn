"""End-to-end UI tests of approving and cancelling runs on the page of a source (roadmap 4.1, part 3, ADR 0031).

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. The tests run in order: a client sends the first run of a new source, the worker plans it
and it waits; a person approves it on the page of the source and the worker applies it; then a person cancels a run
of the same source that waits for review. The worker runs inside the test (the e2e server has none).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Locator, Page, expect

import test_e2e_ui
from test_recon_match import process

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


def _call(base: str, method: str, path: str, body: object) -> tuple[int, dict[str, object]]:
    """A call of the API, as a script would make it (sign-in off: no token)."""
    request = urllib.request.Request(  # noqa: S310 (the test server on 127.0.0.1)
        base + path,
        data=json.dumps(body).encode(),
        method=method,
        headers={"Content-Type": "application/json", "X-Actor": "e2e-feeder"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:  # noqa: S310
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def _send(base: str, records: list[dict[str, object]], **run: object) -> int:
    code, opened = _call(base, "POST", "/sources/e2e-apply/runs", run)
    assert code == 201, opened
    rid = opened["id"]
    assert isinstance(rid, int)
    assert _call(base, "POST", f"/sources/e2e-apply/runs/{rid}/records", {"records": records})[0] == 200
    assert _call(base, "POST", f"/sources/e2e-apply/runs/{rid}/complete", {"counts": {"host": len(records)}})[0] == 200
    return rid


def _work(url: str) -> None:
    # The browser's event loop runs in this thread: the worker gets its own.
    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(asyncio.run, process(url)).result() >= 1


def _row(page: Page, rid: int) -> Locator:
    return page.locator("#runs tr", has=page.get_by_role("rowheader", name=str(rid), exact=True))


def _host(key: str, name: str) -> dict[str, object]:
    payload = {"class": "server", "name": name, "lifecycle": "active", "identifiers": {"serial_number": key.upper()}}
    return {"type": "host", "key": key, "payload": payload}


def test_e2e_a_person_approves_the_first_run_of_a_source(page: Page, base_url: str, demo_database: str) -> None:
    org = str(_scalar(demo_database, "select id from party.party where kind = 'organization' and name = 'Demo IT'"))
    code, made = _call(base_url, "POST", "/sources", {"code": "e2e-apply", "label": "E2E apply", "kind": "push",
                                                      "organization_id": org})  # fmt: skip
    assert code == 201, made
    rows = [{"record_type": "host", "target": "identity", "may_create": True}]
    assert _call(base_url, "PUT", "/sources/e2e-apply/mapping", {"rows": rows})[0] == 200
    rid = _send(base_url, [_host("e2e-h1", "e2e-apply-1"), _host("e2e-h2", "e2e-apply-2")])
    _work(demo_database)
    assert _scalar(demo_database, "select state from recon.run where id = %s", rid) == "planned"

    page.goto("/ui/sources/e2e-apply")
    runs = page.locator("#runs")
    expect(runs).to_contain_text("the first run of a source waits for an administrator")
    runs.get_by_role("button", name=f"Approve run {rid}").click()
    expect(page.get_by_role("status")).to_contain_text(f"Run {rid} is approved")
    assert _scalar(demo_database, "select state from recon.run where id = %s", rid) == "loaded"
    _work(demo_database)
    page.reload()
    expect(_row(page, rid)).to_contain_text("Done")
    assert _scalar(demo_database, "select count(*) from cmdb.ci where name like 'e2e-apply-%%'") == 2
    assert _scalar(demo_database, "select first_run_approved from recon.source where code = 'e2e-apply'") is True


def test_e2e_a_person_cancels_a_run_that_waits_for_review(page: Page, base_url: str, demo_database: str) -> None:
    rid = _send(base_url, [_host("e2e-h1", "e2e-apply-1-renamed")], mode="review")
    _work(demo_database)
    assert _scalar(demo_database, "select state from recon.run where id = %s", rid) == "planned"

    page.goto("/ui/sources/e2e-apply")
    runs = page.locator("#runs")
    expect(runs).to_contain_text("the run is in mode review")
    runs.get_by_role("button", name=f"Cancel run {rid}").click()
    runs.get_by_role("button", name="Cancel the run").click()
    expect(page.get_by_role("status")).to_contain_text(f"Run {rid} is cancelled")
    expect(_row(page, rid)).to_contain_text("Cancelled")
    assert _scalar(demo_database, "select state from recon.run where id = %s", rid) == "cancelled"
    assert _scalar(demo_database, "select count(*) from cmdb.ci where name = 'e2e-apply-1-renamed'") == 0
