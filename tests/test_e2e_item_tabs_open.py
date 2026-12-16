"""End-to-end UI tests of the item page with sign-in off (open mode), UX plan step U11.

In open mode the item page opens on the tab "All sections": every section and the section navigation, as before the
tabs. The other tabs are there too, each an address. Same harness as tests/test_e2e_ui.py (sign-in off, the demo
estate); the module-scoped fixtures give this file its own database. The signed-in cases are in
tests/test_e2e_item_tabs.py.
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

TABS = "Views of this item"


def _id(url: str, name: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select id from cmdb.ci where name = %s and deleted_at is null", (name,)).fetchone()
    assert row is not None
    return str(row[0])


def test_e2e_open_mode_shows_all_sections_first(page: Page, demo_database: str) -> None:
    ci_id = _id(demo_database, "demo-app-billing")
    page.goto(f"/ui/cis/{ci_id}")
    expect(page.get_by_role("heading", level=1, name="demo-app-billing")).to_be_visible()
    tabs = page.get_by_role("navigation", name=TABS)
    expect(tabs.locator('[aria-current="page"]')).to_have_text("All sections")
    expect(page.get_by_role("navigation", name="Sections")).to_be_visible()
    for heading in ("Attributes", "Identifiers", "Relationships", "Contacts", "Impact and dependencies", "History"):
        expect(page.get_by_role("heading", level=2, name=heading)).to_be_visible()
    # The Overview is one click away, and is an address too.
    tabs.get_by_role("link", name="Overview").click()
    expect(page).to_have_url(re.compile(r"[?&]tab=overview"))
    expect(page.get_by_role("navigation", name="Sections")).to_have_count(0)
    expect(page.get_by_role("heading", level=2, name="Impact and dependencies")).to_have_count(0)
    page.go_back()
    expect(tabs.locator('[aria-current="page"]')).to_have_text("All sections")
    # An old section link stays on All sections and brings the section into view.
    page.goto(f"/ui/cis/{ci_id}#history")
    expect(tabs.locator('[aria-current="page"]')).to_have_text("All sections")
    expect(page.get_by_role("table", name="History of this item, newest first")).to_be_in_viewport()
