"""End-to-end UI tests, phase 6 step 9: an item at a past date (roadmap 6.5, ADR 0057).

Same harness as tests/test_e2e_ui.py (module scope: this file gets its own database, server and browser). The items
are written here with names that start with `e2e-at-`.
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

demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page


def _write(url: str, sql: bytes, *params: object) -> object:
    with psycopg.connect(url) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Item at a date e2e test', gen_random_uuid(), null)")
        row = conn.execute(sql, params).fetchone()
    return None if row is None else row[0]


def _item_with_two_names(url: str) -> str:
    """A virtual machine named `e2e-at-old`, with a serial number, then renamed `e2e-at-new` (two versions)."""
    ci = str(
        _write(
            url,
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs)"
            b" select k.id, 'e2e-at-old', 'active', '{\"os_family\": \"linux\", \"cpu_count\": 2}'::jsonb"
            b" from cmdb.ci_class k where k.code = 'virtual_machine' returning id",
        )
    )
    _write(
        url,
        b"insert into cmdb.ci_identifier (ci_id, kind, value, normalized) "
        b"values (%s, 'serial_number', 'E2E-AT-1', 'E2E-AT-1') returning id",
        ci,
    )
    _write(url, b"update cmdb.ci set name = 'e2e-at-new', attrs = attrs || '{\"cpu_count\": 8}' where id = %s "
                b"returning id", ci)  # fmt: skip
    return ci


def test_e2e_the_history_opens_the_item_at_the_date_of_a_line(page: Page, demo_database: str) -> None:
    ci = _item_with_two_names(demo_database)
    page.goto(f"/ui/cis/{ci}")
    expect(page.get_by_role("heading", level=1, name="e2e-at-new", exact=True)).to_be_visible()
    history = page.get_by_role("table", name="History of this item, newest first")
    links = history.get_by_role("link", name=re.compile(r"^See the item at "))
    expect(links.first).to_be_visible()
    # The oldest line (the last one, newest first) is the creation.
    links.last.click()
    expect(page).to_have_url(re.compile(rf"/ui/cis/{ci}/at\?at="))
    expect(page.get_by_role("heading", level=1, name="e2e-at-old", exact=True)).to_be_visible()
    expect(page.locator("#state-at")).to_contain_text("The item as it was on")
    expect(page.get_by_role("heading", level=2, name="Not shown at a date")).to_be_visible()
    expect(page.locator("#state-limits")).to_contain_text("Contacts, software, vulnerabilities")
    expect(page.locator("#state-version")).to_contain_text("replaced on")
    # The version of the newest line has the new name, the CPUs and the serial number.
    page.go_back()
    links.first.click()
    expect(page.get_by_role("heading", level=1, name="e2e-at-new", exact=True)).to_be_visible()
    expect(page.locator("#state-attributes")).to_contain_text("8")
    expect(page.get_by_role("table", name="Identifiers of e2e-at-new at that date")).to_contain_text("E2E-AT-1")
    expect(page.locator("#state-version")).to_contain_text("still the current version")
    page.get_by_role("link", name="← See this item today").click()
    expect(page).to_have_url(re.compile(rf"/ui/cis/{ci}$"))
    expect(page.get_by_role("heading", level=1, name="e2e-at-new", exact=True)).to_be_visible()


def test_e2e_a_date_before_the_item_says_it_did_not_exist(page: Page, demo_database: str) -> None:
    ci = _item_with_two_names(demo_database)
    page.goto(f"/ui/cis/{ci}/at")
    expect(page.get_by_role("heading", level=1, name="e2e-at-new", exact=True)).to_be_visible()
    page.get_by_label("Date and time").fill("2001-02-03T04:05:06")
    page.get_by_role("button", name="Show").click()
    expect(page).to_have_url(re.compile(r"at=2001-02-0"))
    expect(page.get_by_role("alert")).to_contain_text(
        "This item did not exist at that date, or you could not see it then."
    )
    expect(page.get_by_role("link", name="← See this item today")).to_be_visible()
