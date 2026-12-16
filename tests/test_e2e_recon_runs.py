"""End-to-end UI tests of the Sync runs page (roadmap 4.8, step 13 of phase 4).

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. A client sends a first run with two new hosts and one record of an unknown class: the run
waits for approval. A person finds it on the Sync runs page (filtered by source and state), opens it, reads its
records and the error alone, approves it; the worker applies it, and the page shows what it created and the change set
it wrote, with a link to the item and its history. The worker runs inside the test (the e2e server has none).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_ui
from test_recon_match import process

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

CODE = "e2e-runs"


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


def _host(key: str, name: str, cls: str = "server") -> dict[str, object]:
    payload = {"class": cls, "name": name, "lifecycle": "active", "identifiers": {"serial_number": key}}
    return {"type": "host", "key": key, "payload": payload}


def _send(base: str, records: list[dict[str, object]], **run: object) -> int:
    code, opened = _call(base, "POST", f"/sources/{CODE}/runs", run)
    assert code == 201, opened
    rid = opened["id"]
    assert isinstance(rid, int)
    assert _call(base, "POST", f"/sources/{CODE}/runs/{rid}/records", {"records": records})[0] == 200
    assert _call(base, "POST", f"/sources/{CODE}/runs/{rid}/complete", {"counts": {"host": len(records)}})[0] == 200
    return rid


def _work(url: str) -> None:
    # The browser's event loop runs in this thread: the worker gets its own.
    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(asyncio.run, process(url)).result() >= 1


def _state(url: str, rid: int) -> object:
    return _scalar(url, "select state from recon.run where id = %s", rid)


def test_e2e_a_person_reads_a_held_run_with_an_error_approves_it_and_follows_its_change_sets(
    page: Page, base_url: str, demo_database: str
) -> None:
    org = str(_scalar(demo_database, "select id from party.party where kind = 'organization' and name = 'Demo IT'"))
    body = {"code": CODE, "label": "E2E runs", "kind": "push", "organization_id": org}
    code, made = _call(base_url, "POST", "/sources", body)
    assert code == 201, made
    rows = [{"record_type": "host", "target": "identity", "may_create": True}]
    assert _call(base_url, "PUT", f"/sources/{CODE}/mapping", {"rows": rows})[0] == 200
    records = [
        _host("E2E-RUN-1", "e2e-run-1"),
        _host("E2E-RUN-2", "e2e-run-2"),
        _host("E2E-RUN-3", "e2e-kiosk", "kiosk"),
    ]
    held = _send(base_url, records)
    _work(demo_database)
    assert _state(demo_database, held) == "planned"

    # The list, from the Sources page, filtered by source and state.
    page.goto("/ui/sources")
    page.get_by_role("link", name="Sync runs").click()
    expect(page.get_by_role("heading", level=1, name="Sync runs")).to_be_visible()
    expect(page).to_have_title("Sync runs · Cairn")
    page.get_by_label("Source").select_option(label="E2E runs")
    page.get_by_label("State").select_option(label="Waiting for approval")
    page.get_by_role("button", name="Show").click()
    expect(page).to_have_url(f"{base_url}/ui/sync-runs?source={CODE}&state=planned")
    runs = page.locator("#sync-runs")
    row = runs.locator("tbody tr", has=page.get_by_role("link", name=f"Run {held}", exact=True))
    expect(row).to_contain_text("Waiting for approval")
    expect(row).to_contain_text("the first run")
    expect(row).to_contain_text("3 records: 2 to create")

    # One run: its records with their action and messages, then the error alone.
    row.get_by_role("link", name=f"Run {held}", exact=True).click()
    expect(page.get_by_role("heading", level=1, name=f"Run {held} of E2E runs")).to_be_visible()
    items = page.locator("#run-items")
    expect(items).to_contain_text("E2E-RUN-1")
    expect(items).to_contain_text('unknown class "kiosk"')
    page.get_by_label("Show").select_option(label="Records with an error")
    expect(items.locator("tbody tr")).to_have_count(1)
    expect(items).to_contain_text("E2E-RUN-3")
    expect(page.get_by_text("The run wrote nothing yet.")).to_be_visible()

    page.get_by_role("button", name=f"Approve run {held}").click()
    expect(page.get_by_role("status")).to_contain_text(f"Run {held} is approved")
    assert _state(demo_database, held) == "loaded"
    _work(demo_database)
    assert _state(demo_database, held) == "done"

    page.reload()
    expect(page.locator("dl.facts")).to_contain_text("2 created")
    sets = page.locator("#run-change-sets")
    write = sets.locator("tbody tr", has_text="Items")
    expect(write).to_contain_text("source:e2e-runs")
    expect(write.get_by_role("link")).to_have_count(2)
    write.get_by_role("link", name="e2e-run-1").click()
    expect(page.get_by_role("heading", level=1, name="e2e-run-1")).to_be_visible()
    # Changed for UX plan U11 (5.3): an item opened from a sync run opens on its Sources tab, not on every section.
    expect(page).to_have_url(re.compile(r"[?&]tab=sources"))
    expect(page.get_by_role("heading", level=2, name="Identifiers")).to_be_visible()

    # A second run in review mode waits too; the list shows both, newest first.
    waiting = _send(base_url, [_host("E2E-RUN-1", "e2e-run-1")], mode="review")
    _work(demo_database)
    assert _state(demo_database, waiting) == "planned"
    page.goto(f"/ui/sync-runs?source={CODE}")
    expect(page.locator("#sync-runs tbody tr").first).to_contain_text("Waiting for approval")
    expect(page.locator("#sync-runs tbody tr")).to_have_count(2)
    expect(page.locator("#sync-runs")).to_contain_text("2 created, 1 with an error")
