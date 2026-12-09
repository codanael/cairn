"""End-to-end UI tests of identifiers, uniqueness rules and the duplicates report (roadmap 3.3, ADR 0024).

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. The tests run in order: two servers get the same serial number written in two ways, the
report pairs them, a rule cannot be added while they share it, and once one changes, the rule is added and refuses a
third server with the same number. `ci/e2e` runs this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import re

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


def _rows(url: str, sql: str, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode(), params).fetchall()


def _create_server(page: Page, name: str, serial: str) -> None:
    page.goto("/ui/cis/new?class=server")
    page.get_by_label("Name", exact=True).fill(name)
    page.get_by_role("button", name="Add an identifier").click()
    page.locator("#i-kind-0").select_option(label="Serial number")
    page.locator("#i-value-0").fill(serial)
    page.get_by_role("button", name="Create").click()


def test_e2e_two_servers_with_the_same_serial_are_reported_as_duplicates(page: Page, demo_database: str) -> None:
    _create_server(page, "e2e-dup-a", "CZ-E2E-1")
    expect(page.get_by_role("heading", level=1, name="e2e-dup-a", exact=True)).to_be_visible()
    expect(page.locator("#identifiers")).to_contain_text("Serial number")
    expect(page.locator("#identifiers")).to_contain_text("CZ-E2E-1")
    _create_server(page, "e2e-dup-b", " cz-e2e-1 ")
    expect(page.get_by_role("heading", level=1, name="e2e-dup-b", exact=True)).to_be_visible()
    # The database keeps the value as typed (trimmed) and compares the normalized one.
    assert _rows(
        demo_database,
        "select i.value, i.normalized from cmdb.ci_identifier i join cmdb.ci c on c.id = i.ci_id where c.name = %s",
        "e2e-dup-b",
    ) == [("cz-e2e-1", "CZ-E2E-1")]

    page.get_by_role("navigation", name="Main").get_by_role("link", name="Duplicates").click()
    expect(page.get_by_role("heading", level=1, name="Possible duplicates")).to_be_visible()
    page.get_by_label("Class").select_option(label="Server")
    expect(page).to_have_url(re.compile(r"class=server"))
    row = page.get_by_role("row", name=re.compile(r"e2e-dup-a.*e2e-dup-b"))
    expect(row).to_contain_text("Same serial number: CZ-E2E-1")


def test_e2e_a_rule_cannot_be_added_while_items_share_a_value(page: Page) -> None:
    page.goto("/ui/uniqueness-rules")
    expect(page.get_by_role("heading", level=1, name="Uniqueness rules")).to_be_visible()
    expect(page.get_by_text("There are no uniqueness rules.")).to_be_visible()
    page.get_by_role("button", name="Add a rule").click()
    page.get_by_label("Class").select_option(label="Server")
    page.get_by_label("Value that must be unique").select_option(label="Identifier: Serial number")
    page.get_by_role("button", name="Add the rule").click()
    alert = page.get_by_role("alert")
    expect(alert).to_contain_text("shared by several live items")
    expect(alert).to_contain_text("e2e-dup-a")


def test_e2e_once_the_value_changes_the_rule_is_added_and_refuses_a_new_duplicate(
    page: Page, demo_database: str
) -> None:
    (ci_id,) = _rows(demo_database, "select id from cmdb.ci where name = 'e2e-dup-b'")[0]
    page.goto(f"/ui/cis/{ci_id}/edit")
    expect(page.locator("#i-value-0")).to_have_value("cz-e2e-1")
    page.locator("#i-value-0").fill("CZ-E2E-2")
    page.get_by_label("Reason").fill("e2e: fix the serial")
    page.get_by_role("button", name="Save").click()
    expect(page.locator("#identifiers")).to_contain_text("CZ-E2E-2")
    # Another normalized value is another identifier: the old one is removed and the new one added.
    history = page.get_by_role("table", name="History of this item, newest first")
    expect(history.get_by_role("row", name=re.compile(r"Identifier removed Serial number: cz-e2e-1"))).to_be_visible()
    expect(history.get_by_role("row", name=re.compile(r"Identifier added Serial number: CZ-E2E-2"))).to_be_visible()
    # A new item shows "Created" first (the oldest, at the bottom), then its identifier.
    rows = history.get_by_role("row")
    expect(rows.last).to_contain_text("Created: CI")

    page.goto("/ui/uniqueness-rules")
    page.get_by_role("button", name="Add a rule").click()
    page.get_by_label("Class").select_option(label="Server")
    page.get_by_label("Value that must be unique").select_option(label="Identifier: Serial number")
    page.get_by_role("button", name="Add the rule").click()
    expect(page.get_by_role("status")).to_have_text("The rule is added.")
    expect(page.locator("#rules")).to_contain_text("serial number")
    expect(page.locator("#rule-history")).to_contain_text("Added: Server, serial number")

    _create_server(page, "e2e-dup-c", "cz-e2e-1")
    alert = page.get_by_role("alert")
    expect(alert).to_contain_text('Serial number "CZ-E2E-1" is already used by the item "e2e-dup-a"')
    expect(alert).to_contain_text("items of class Server must have different values")
    assert _rows(demo_database, "select count(*) from cmdb.ci where name = 'e2e-dup-c'") == [(0,)]
