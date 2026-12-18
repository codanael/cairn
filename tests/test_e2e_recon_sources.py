"""End-to-end UI tests of the Sources page (roadmap 4.1, part 1, ADR 0028).

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. The tests run in order: an administrator adds a connector source on the Sources page, a
client sends two runs with the push API (one complete, one with wrong counts), the source page shows both runs and
the history, and the source is turned off. `ci/e2e` runs this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import re
import urllib.error
import urllib.request

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_ui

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


def _post(base: str, path: str, body: object) -> tuple[int, dict[str, object]]:
    """A call of the push API, as a script of the source would make it (sign-in off: no token)."""
    request = urllib.request.Request(  # noqa: S310 (the test server on 127.0.0.1)
        base + path,
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "X-Actor": "e2e-feeder"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:  # noqa: S310
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_e2e_an_administrator_adds_a_source(page: Page, demo_database: str) -> None:
    org = str(_scalar(demo_database, "select id from party.party where kind = 'organization' and name = 'Demo IT'"))
    page.goto("/ui/")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Sources").click()
    expect(page.get_by_role("heading", level=1, name="Sources")).to_be_visible()
    expect(page.get_by_role("row", name=re.compile("Edits by hand"))).to_be_visible()

    page.get_by_role("link", name="Add a source").click()
    expect(page.get_by_role("heading", level=1, name="New source")).to_be_visible()
    form = page.get_by_role("form", name="Source")
    form.get_by_role("button", name="Add the source").click()
    expect(form.locator("#e-s-label")).to_have_text("Give a name.")

    form.get_by_label("Code").fill("e2e-vcenter")
    form.get_by_label("Kind").select_option("connector")
    form.get_by_label("Name", exact=True).fill("E2E vCenter")
    form.get_by_label("Connector").select_option("vcenter")
    form.get_by_label("Owner organization").select_option(org)
    # Changed for UX plan step U16: the client subject is in the folded group "Roles of its runs".
    form.locator("#fold-roles summary").click()
    form.get_by_label("Client subject").fill("sub-e2e-feeder")
    form.get_by_label("Secret name").fill("e2e-vcenter")
    form.get_by_label("Settings").fill('{"url": "https://vcenter.e2e.test"}')
    form.get_by_label("Reason").fill("e2e: new source")
    form.get_by_role("button", name="Add the source").click()

    # Changed for UX plan step U16: "Add a source" goes on with its next step, the mapping; the source page is one link.
    expect(page.get_by_role("heading", level=1, name="Mapping of E2E vCenter")).to_be_visible()
    page.get_by_role("link", name="Back to the source").click()
    expect(page.get_by_role("heading", level=1, name="E2E vCenter", exact=True)).to_be_visible()
    facts = page.locator("dl.facts")
    expect(facts).to_contain_text("Connector: vCenter")
    expect(facts).to_contain_text("Demo IT")
    expect(facts).to_contain_text("https://vcenter.e2e.test")
    expect(page.get_by_text("No runs.")).to_be_visible()
    expect(page.locator("#source-history")).to_contain_text("Source added.")
    expect(page.locator("#source-history")).to_contain_text("e2e: new source")


def test_e2e_runs_sent_with_the_push_api_are_listed(page: Page, base_url: str, demo_database: str) -> None:
    batch = {"records": [{"type": "vm", "key": f"vm-{i}", "payload": {"name": f"e2e-vm-{i}"}} for i in range(3)]}
    # A run with wrong counts fails, and leaves no record. A loaded run would block the next one: this one comes first.
    code, opened = _post(base_url, "/sources/e2e-vcenter/runs", {})
    assert code == 201, opened
    first = opened["id"]
    assert _post(base_url, f"/sources/e2e-vcenter/runs/{first}/records", batch)[0] == 200
    code, failed = _post(base_url, f"/sources/e2e-vcenter/runs/{first}/complete", {"counts": {"vm": 4}})
    assert code == 409, failed
    assert _scalar(demo_database, "select count(*) from recon.source_record") == 0
    code, opened = _post(base_url, "/sources/e2e-vcenter/runs", {"full": True, "record_types": ["vm"]})
    assert code == 201, opened
    second = opened["id"]
    assert _post(base_url, f"/sources/e2e-vcenter/runs/{second}/records", batch)[0] == 200
    assert _post(base_url, f"/sources/e2e-vcenter/runs/{second}/records", batch)[0] == 200  # twice: no change
    assert _post(base_url, f"/sources/e2e-vcenter/runs/{second}/complete", {"counts": {"vm": 3}})[0] == 200
    assert _scalar(demo_database, "select count(*) from recon.source_record") == 3

    page.goto("/ui/sources")
    row = page.get_by_role("row", name=re.compile("E2E vCenter"))
    expect(row).to_contain_text("Received")
    row.get_by_role("link", name="E2E vCenter").click()
    runs = page.locator("#runs")
    expect(runs.get_by_role("row", name=re.compile(rf"^{second} "))).to_contain_text("Received")
    expect(runs.get_by_role("row", name=re.compile(rf"^{second} "))).to_contain_text("vm 3")
    expect(runs.get_by_role("row", name=re.compile(rf"^{first} "))).to_contain_text("vm: 4 sent, 3 arrived")


def test_e2e_an_administrator_turns_a_source_off(page: Page, base_url: str) -> None:
    page.goto("/ui/sources/e2e-vcenter")
    page.get_by_role("link", name="Edit").click()
    expect(page.get_by_role("heading", level=1, name="Edit E2E vCenter")).to_be_visible()
    form = page.get_by_role("form", name="Source")
    form.get_by_label("On", exact=True).uncheck()
    form.get_by_label("Reason").fill("e2e: off")
    form.get_by_role("button", name="Save").click()
    expect(page.get_by_role("heading", level=1, name="E2E vCenter", exact=True)).to_be_visible()
    expect(page.locator("#source-history")).to_contain_text("On: Yes → No")
    page.get_by_role("link", name="All sources").click()
    expect(page.get_by_role("row", name=re.compile("E2E vCenter"))).to_contain_text("Off")
    code, refused = _post(base_url, "/sources/e2e-vcenter/runs", {})
    assert code == 422 and "turned off" in str(refused["detail"])
