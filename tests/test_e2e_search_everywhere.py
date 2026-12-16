"""End-to-end UI test, phase 6 step 3: the search box of the item list searches the name or everywhere.

Plan: docs/e2e-ui-test-plan.md. Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its
own database. "Everywhere" finds the words in the attribute values and the identifiers too (design section 2.6,
migration 0058); the choice stays in the address. `ci/e2e` runs this file.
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

SERIAL = "E2E-SN-48213-Q"


def _add_serial(url: str, name: str, value: str) -> None:
    with psycopg.connect(url) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Serial number for an e2e test', gen_random_uuid(), null)")
        conn.execute(
            b"insert into cmdb.ci_identifier (ci_id, kind, value, normalized) "
            b"select c.id, 'serial_number', %s, cmdb.normalize_identifier(k.normalize, %s) "
            b"from cmdb.ci c, cmdb.identifier_kind k "
            b"where c.name = %s and c.deleted_at is null and k.code = 'serial_number'",
            (value, value, name),
        )


def test_e2e_search_everywhere_finds_attribute_values_and_identifiers(page: Page, demo_database: str) -> None:
    _add_serial(demo_database, "demo-esx-02", SERIAL)
    page.goto("/ui/?q=postgresql")
    # By name (the default), "postgresql" is in no name.
    expect(page.get_by_label("Search in")).to_have_value("name")
    expect(page.get_by_text("No configuration items match.")).to_be_visible()
    # Everywhere: the engine of the database instances is an attribute value.
    # Changed for UX plan step U9: "Search in" is folded under "Search options" (idea 4); open it first.
    page.get_by_text("Search options").click()
    page.get_by_label("Search in").select_option(label="Everywhere")
    expect(page).to_have_url(re.compile(r"[?&]in=everywhere"))
    expect(page.get_by_role("link", name="demo-db-crm", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-db-billing", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-app-billing", exact=True)).to_have_count(0)
    # Every word must be found: the version 17 is only on the CRM database.
    page.get_by_label("Name, attributes or identifiers").fill("postgresql 17")
    expect(page).to_have_url(re.compile(r"[?&]q=postgresql(\+|%20)17"))
    expect(page.get_by_role("link", name="demo-db-billing", exact=True)).to_have_count(0)
    expect(page.get_by_role("link", name="demo-db-crm", exact=True)).to_be_visible()
    # A part of a serial number, case ignored; the choice and the words stay after a reload.
    page.get_by_label("Name, attributes or identifiers").fill("sn-48213")
    expect(page.get_by_role("link", name="demo-esx-02", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-esx-01", exact=True)).to_have_count(0)
    page.reload()
    expect(page.get_by_label("Search in")).to_have_value("everywhere")
    expect(page.get_by_label("Name, attributes or identifiers")).to_have_value("sn-48213")
    expect(page.get_by_role("link", name="demo-esx-02", exact=True)).to_be_visible()
    # Back to the name: the serial number is not in a name.
    page.get_by_label("Search in").select_option(label="Name")
    expect(page).not_to_have_url(re.compile(r"[?&]in="))
    expect(page.get_by_text("No configuration items match.")).to_be_visible()


def test_e2e_search_everywhere_says_so_with_too_many_words(page: Page) -> None:
    page.goto("/ui/?in=everywhere&q=a+b+c+d+e+f")
    expect(page.get_by_role("alert")).to_contain_text("5 words at most")
