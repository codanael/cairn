"""End-to-end UI tests of missing records and the safety stop (roadmap 4.3, ADR 0032).

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. The tests run in order: a client sends a full run that misses one record of ten; the
safety stop holds it; a person reads its plan on the Sources page and approves it, and the worker retires the item.
Then a person changes the limits of the source on its form. The worker runs inside the test (the e2e server has
none).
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
from playwright.sync_api import Page, expect

import test_e2e_ui
from test_recon_match import process

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

CODE = "e2e-missing"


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


def _host(i: int) -> dict[str, object]:
    payload = {"class": "server", "name": f"e2e-missing-{i}", "lifecycle": "active",
               "identifiers": {"serial_number": f"E2E-MISSING-{i}"}}  # fmt: skip
    return {"type": "host", "key": f"m{i}", "payload": payload}


def _send(base: str, records: list[dict[str, object]]) -> int:
    code, opened = _call(base, "POST", f"/sources/{CODE}/runs", {"full": True, "record_types": ["host"]})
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


def test_e2e_a_person_reads_the_plan_of_a_held_run_and_approves_it(
    page: Page, base_url: str, demo_database: str
) -> None:
    org = str(_scalar(demo_database, "select id from party.party where kind = 'organization' and name = 'Demo IT'"))
    body = {"code": CODE, "label": "E2E missing", "kind": "push", "organization_id": org, "on_missing": "retire",
            "missing_grace_runs": 1}  # fmt: skip
    code, made = _call(base_url, "POST", "/sources", body)
    assert code == 201, made
    rows = [{"record_type": "host", "target": "identity", "may_create": True}]
    assert _call(base_url, "PUT", f"/sources/{CODE}/mapping", {"rows": rows})[0] == 200
    first = _send(base_url, [_host(i) for i in range(1, 10)])
    _work(demo_database)
    assert _call(base_url, "POST", f"/sync-runs/approve?run_id={first}", {})[0] == 200
    _work(demo_database)
    assert _state(demo_database, first) == "done"

    # The next full run misses one record of nine (11%, the limit is 10%): it waits, and nothing is written.
    held = _send(base_url, [_host(i) for i in range(1, 9)])
    _work(demo_database)
    assert _state(demo_database, held) == "planned"
    assert _scalar(demo_database, "select lifecycle from cmdb.ci where name = 'e2e-missing-9'") == "active"

    page.goto("/ui/sources")
    row = page.locator("tbody tr", has=page.get_by_role("link", name="E2E missing"))
    expect(row).to_contain_text("Waiting for approval")
    row.get_by_role("button", name="Show the plan of the run of E2E missing").click()
    expect(row).to_contain_text(f"Run {held}: 8 records")
    expect(row).to_contain_text("1 missing, 1 to retire")
    expect(row).to_contain_text("1 of 9 records are missing, more than 10%")
    row.get_by_role("button", name=f"Approve run {held}").click()
    expect(page.get_by_role("status")).to_contain_text(f"Run {held} is approved")
    assert _state(demo_database, held) == "loaded"
    _work(demo_database)
    assert _state(demo_database, held) == "done"
    assert _scalar(demo_database, "select lifecycle from cmdb.ci where name = 'e2e-missing-9'") == "retired"

    # The page of the item says the source no longer sees it.
    ci = _scalar(demo_database, "select id from cmdb.ci where name = 'e2e-missing-9'")
    page.goto(f"/ui/cis/{ci}")
    expect(page.locator("#source-records")).to_contain_text("Not seen by E2E missing since")


def test_e2e_a_person_changes_the_limits_of_a_source(page: Page, base_url: str, demo_database: str) -> None:
    page.goto(f"/ui/sources/{CODE}/edit")
    # Changed for UX plan step U16: the limits are in folded groups; "Missing records" is open (it holds "retire").
    expect(page.locator("#fold-missing")).to_have_attribute("open", "")
    page.locator("#fold-stop summary").click()
    page.get_by_label("Missing records above (%)").fill("20")
    page.get_by_label("Items to create above (%)").fill("5")
    page.get_by_label("Hours not seen before it counts").fill("0")
    page.get_by_role("button", name="Save").click()
    expect(page.locator("#e-s-stale")).to_contain_text("whole number of hours")
    page.get_by_label("Hours not seen before it counts").fill("")
    page.get_by_role("button", name="Save").click()
    expect(page.locator("dl.facts")).to_contain_text("more than 20% missing")
    expect(page.locator("dl.facts")).to_contain_text("more than 5% to create")
    assert _scalar(demo_database, "select stop_missing_pct from recon.source where code = %s", CODE) == 20
    assert _scalar(demo_database, "select stop_create_pct from recon.source where code = %s", CODE) == 5
