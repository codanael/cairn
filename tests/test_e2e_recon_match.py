"""End-to-end UI tests of mapping, identification and the review queue (roadmap 4.1, part 2, ADR 0029).

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. The tests run in order: an administrator writes the mapping of a push source on its
mapping page, changes the identification rules of a class, a client sends a run, the worker plans it, and a person
links the record that matches two items in the review queue. The worker runs inside the test (the e2e server has
none).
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


def test_e2e_an_administrator_writes_the_mapping_of_a_source(page: Page, base_url: str, demo_database: str) -> None:
    org = str(_scalar(demo_database, "select id from party.party where kind = 'organization' and name = 'Demo IT'"))
    code, made = _call(base_url, "POST", "/sources", {"code": "e2e-feed", "label": "E2E feed", "kind": "push",
                                                      "organization_id": org})  # fmt: skip
    assert code == 201, made

    page.goto("/ui/sources/e2e-feed")
    page.get_by_role("link", name="Mapping and owner rules").click()
    expect(page.get_by_role("heading", level=1, name="Mapping of E2E feed")).to_be_visible()
    expect(page.get_by_text("No mapping")).to_be_visible()

    form = page.get_by_role("form", name="Mapping")
    form.get_by_role("button", name="Add a field").click()
    form.get_by_label("Record type, row 1").fill("vm")
    form.get_by_label("Field of the item, row 1").fill("name")
    form.get_by_label("Field of the record, row 1").fill("vmName")
    form.get_by_label("Class, row 1").fill("server")
    form.get_by_label("Creates items, row 1").check()
    form.get_by_role("button", name="Add a field").click()
    form.get_by_label("Field of the item, row 2").fill("identifier:hostname")
    form.get_by_label("Field of the record, row 2").fill("dns")
    form.get_by_label("Change, row 2").select_option("lower")
    form.get_by_label("Reason").fill("e2e: map the VMs")
    form.get_by_role("button", name="Save the mapping").click()
    expect(form.get_by_role("status")).to_contain_text("The mapping is saved")
    assert _scalar(demo_database, "select count(*) from recon.source_mapping") == 2
    assert _scalar(
        demo_database, "select class_code from recon.source_mapping where target = 'identifier:hostname'"
    ) == ("server")

    # A wrong field of the item is named before anything is sent.
    form.get_by_label("Field of the item, row 2").fill("colour")
    form.get_by_role("button", name="Save the mapping").click()
    expect(form.get_by_role("alert")).to_contain_text("Row 2")
    page.reload()  # the saved rows come back in order of record type and field of the item
    expect(page.get_by_label("Field of the item, row 1")).to_have_value("identifier:hostname")
    expect(page.get_by_label("Field of the item, row 2")).to_have_value("name")


def test_e2e_an_administrator_changes_the_identification_rules(page: Page, demo_database: str) -> None:
    page.goto("/ui/sources")
    page.get_by_role("link", name="Identification rules").click()
    expect(page.get_by_role("heading", level=1, name="Identification rules")).to_be_visible()
    table = page.locator("#ident-rules")
    expect(table.get_by_role("row", name=re.compile(r"^Host 1 "))).to_contain_text("All items")

    form = page.get_by_role("form", name="Rules of a class")
    form.get_by_label("Class").select_option("application")
    expect(form.get_by_text("No rules of its own")).to_be_visible()
    form.get_by_role("button", name="Add a rule").click()
    form.get_by_label("Must match").fill("name")
    form.get_by_label("Reason").fill("e2e: applications by name")
    form.get_by_role("button", name="Save the rules").click()
    expect(form.get_by_role("status")).to_contain_text("The rules are saved")
    expect(table.get_by_role("row", name=re.compile("^Application"))).to_contain_text("Class and name")
    assert _scalar(demo_database, "select count(*) from recon.ident_rule where class_code = 'application'") == 1


def test_e2e_a_person_links_a_record_that_matches_two_items(page: Page, base_url: str, demo_database: str) -> None:
    org = str(_scalar(demo_database, "select id from party.party where kind = 'organization' and name = 'Demo IT'"))
    twins = []
    for name in ("e2e-twin-1", "e2e-twin-2"):
        body = {"class": "server", "name": name, "organization_id": org, "lifecycle": "active",
                "identifiers": [{"kind": "hostname", "value": "twin.e2e.example"}]}  # fmt: skip
        code, made = _call(base_url, "POST", "/cis", body)
        assert code == 201, made
        twins.append(str(made["id"]))

    records = [
        {"type": "vm", "key": "vm-twin", "payload": {"vmName": "e2e-twin", "dns": "TWIN.e2e.example"}},
        {"type": "vm", "key": "vm-new", "payload": {"vmName": "e2e-new", "dns": "new.e2e.example"}},
    ]
    code, opened = _call(base_url, "POST", "/sources/e2e-feed/runs", {})
    assert code == 201, opened
    rid = opened["id"]
    assert _call(base_url, "POST", f"/sources/e2e-feed/runs/{rid}/records", {"records": records})[0] == 200
    assert _call(base_url, "POST", f"/sources/e2e-feed/runs/{rid}/complete", {"counts": {"vm": 2}})[0] == 200
    # The browser's event loop runs in this thread: the worker gets its own.
    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(asyncio.run, process(demo_database)).result() >= 1
    assert _scalar(demo_database, "select state from recon.run where id = %s", rid) == "planned"
    # Nothing is written to items before step 4.
    assert _scalar(demo_database, "select count(*) from cmdb.ci where name = 'e2e-new'") == 0

    page.goto("/ui/sources")
    page.get_by_role("link", name="Records to review").click()
    expect(page.get_by_role("heading", level=1, name="Records to review")).to_be_visible()
    row = page.locator("#review").get_by_role("row", name=re.compile("e2e-twin "))
    expect(row).to_contain_text("Several items match")
    row.get_by_role("radio", name="Link to e2e-twin-2").check()
    row.get_by_role("button", name="Link").click()
    expect(row).to_contain_text("Link to e2e-twin-2 by")
    assert _scalar(demo_database, "select decision from recon.source_record where external_key = 'vm-twin'") == "link"
    assert (
        str(_scalar(demo_database, "select ci_id from recon.source_record where external_key = 'vm-twin'"))
        == (twins[1])
    )
