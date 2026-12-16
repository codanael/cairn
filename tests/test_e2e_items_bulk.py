"""End-to-end UI tests of the item list, part 2 (UX plan step U10).

A person who may change or delete items gets tick boxes on the rows; once one is ticked, a bulk bar says how many
are, and opens the 3-step pages "Change items" and "Delete items" with them, as the search page does. A reader sees
no tick box. The folded tools of the search page are on the list too: "More filters" opens the condition builder,
"Columns" chooses the columns, "As of" and "Export"; "Export" in the bulk bar downloads the ticked items only. A
quiet "Peek" on each row opens the summary of the item in a Drawer, and the list stays.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). The data is written in SQL on the
demo database; every item it writes has a name that starts with `e2e-ib`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import csv
import io
import re
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_sign_in
from test_e2e_sign_in import open_item_list, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

# The items of the module fixture are shared by the tests of this file.
pytestmark = pytest.mark.xdist_group("e2e_items_bulk")


@pytest.fixture(scope="module")
def estate(demo_database: str) -> None:
    """Three applications in the organization of demo-app-billing, where Ana (a product owner) may write."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e items bulk')")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) "
            b"select k.id, v.name, 'active', (select c.org_id from cmdb.ci c where c.name = 'demo-app-billing') "
            b"from (values ('e2e-ib-a1'), ('e2e-ib-a2'), ('e2e-ib-a3')) v(name) "
            b"join cmdb.ci_class k on k.code = 'application'"
        )


def _list(page: Page, address: str = "?q=e2e-ib") -> None:
    """Open the item list at an address of the app without a page load (a page load signs in again)."""
    open_item_list(page)
    page.evaluate(
        "(a) => { history.pushState(null, '', new URL(a, document.baseURI));"
        " dispatchEvent(new PopStateEvent('popstate')); }",
        address,
    )
    expect(page.get_by_text("Showing 1–3 of 3")).to_be_visible()


def test_e2e_a_writer_ticks_two_items_and_changes_them_on_the_3_step_page(
    page: Page, base_url: str, estate: None
) -> None:
    sign_in_as(page, base_url, "ana")
    _list(page)
    bar = page.get_by_role("region", name="Ticked items")
    expect(bar).to_have_count(0)
    page.get_by_role("checkbox", name="Tick e2e-ib-a1", exact=True).check()
    page.get_by_role("checkbox", name="Tick e2e-ib-a3", exact=True).check()
    expect(bar).to_contain_text("2 ticked")
    bar.get_by_role("button", name="Change…").click()
    expect(page).to_have_url(re.compile(r"/ui/bulk/update$"))
    expect(page.get_by_role("heading", level=1, name="Change items")).to_be_visible()
    expect(page.locator("#bulk-chosen")).to_contain_text("The 2 items you ticked")
    page.get_by_role("checkbox", name="Business criticality").check()
    page.get_by_label("New business criticality").select_option("high")
    page.get_by_role("button", name="Preview").click()
    expect(page.locator("#bulk-count")).to_have_text("2 items will change.")
    expect(page.locator("#bulk-items")).to_contain_text("e2e-ib-a1")
    expect(page.locator("#bulk-items")).to_contain_text("e2e-ib-a3")
    expect(page.locator("#bulk-items")).not_to_contain_text("e2e-ib-a2")
    # Back on the list, "Delete…" opens the page "Delete items" the same way; "Clear the ticks" takes the bar away.
    page.go_back()
    expect(page.get_by_text("Showing 1–3 of 3")).to_be_visible()
    page.get_by_role("checkbox", name="Tick every item of this page").check()
    expect(bar).to_contain_text("3 ticked")
    bar.get_by_role("button", name="Clear the ticks").click()
    expect(bar).to_have_count(0)
    page.get_by_role("checkbox", name="Tick e2e-ib-a2", exact=True).check()
    bar.get_by_role("button", name="Delete…").click()
    expect(page).to_have_url(re.compile(r"/ui/bulk/delete$"))
    expect(page.get_by_role("heading", level=1, name="Delete items")).to_be_visible()


def test_e2e_a_reader_sees_no_tick_box_and_no_bulk_bar(page: Page, base_url: str, estate: None) -> None:
    sign_in_as(page, base_url, "rita")
    _list(page)
    expect(page.get_by_role("link", name="e2e-ib-a1", exact=True)).to_be_visible()
    expect(page.get_by_role("checkbox", name=re.compile(r"^Tick "))).to_have_count(0)
    expect(page.get_by_role("region", name="Ticked items")).to_have_count(0)
    expect(page.get_by_role("link", name="New configuration item")).to_have_count(0)
    # The tools that only read are there for a reader too.
    expect(page.get_by_role("button", name="Columns")).to_be_visible()
    expect(page.get_by_role("button", name="Export")).to_be_visible()


def test_e2e_columns_change_the_table_and_the_address(page: Page, base_url: str, estate: None) -> None:
    sign_in_as(page, base_url, "rita")
    _list(page)
    table = page.get_by_role("table", name="Configuration items")
    expect(table.get_by_role("columnheader", name="Class", exact=True)).to_be_visible()
    page.get_by_role("button", name="Columns").click()
    page.get_by_role("button", name="Remove the column Class", exact=True).click()
    expect(page).to_have_url(re.compile(r"[?&]query="))
    expect(table.get_by_role("columnheader", name="Class", exact=True)).to_have_count(0)
    page.get_by_label("Add a column").select_option(label="Created")
    page.get_by_role("button", name="Add", exact=True).click()
    expect(table.get_by_role("columnheader", name="Created", exact=True)).to_be_visible()
    expect(table.get_by_role("row").nth(1)).to_contain_text("e2e-ib-a1")
    # The words of the list still narrow it.
    expect(page.get_by_text("Showing 1–3 of 3")).to_be_visible()


def test_e2e_peek_opens_the_summary_in_a_drawer_and_keeps_the_list(page: Page, base_url: str, estate: None) -> None:
    sign_in_as(page, base_url, "rita")
    _list(page)
    address = page.url
    page.get_by_role("button", name="Peek at e2e-ib-a2", exact=True).click()
    drawer = page.get_by_role("dialog", name="e2e-ib-a2")
    expect(drawer).to_be_visible()
    expect(drawer).to_contain_text("Lifecycle")
    expect(drawer.get_by_role("link", name="Open the item")).to_be_visible()
    page.keyboard.press("Escape")
    expect(drawer).to_have_count(0)
    assert page.url == address
    expect(page.get_by_text("Showing 1–3 of 3")).to_be_visible()
    # Again, then the close button; a click on the name still opens the item.
    page.get_by_role("button", name="Peek at e2e-ib-a1", exact=True).click()
    page.get_by_role("dialog", name="e2e-ib-a1").get_by_role("button", name="Close").click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    page.get_by_role("link", name="e2e-ib-a1", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="e2e-ib-a1")).to_be_visible()


def test_e2e_more_filters_narrow_the_list(page: Page, base_url: str, estate: None) -> None:
    sign_in_as(page, base_url, "rita")
    _list(page)
    page.get_by_role("button", name="More filters", exact=True).click()
    filters = page.get_by_role("form", name="More filters")
    filters.get_by_role("button", name="Add a condition", exact=True).click()
    first = filters.get_by_role("group", name="Condition 1", exact=True)
    first.get_by_label("Field").select_option(label="Name")
    first.get_by_label("Test").select_option(label="is")
    first.get_by_label("Value").fill("e2e-ib-a2")
    filters.get_by_role("button", name="Apply the filters").click()
    expect(page.get_by_text("Showing 1–1 of 1")).to_be_visible()
    expect(page.get_by_role("link", name="e2e-ib-a2", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="e2e-ib-a1", exact=True)).to_have_count(0)
    expect(page.get_by_role("button", name="More filters (1)")).to_be_visible()
    expect(page.locator("#l-sentence")).to_contain_text("e2e-ib-a2")
    # "Remove these filters" gives the whole list back.
    filters.get_by_role("button", name="Remove these filters").click()
    expect(page.get_by_text("Showing 1–3 of 3")).to_be_visible()
    expect(page).not_to_have_url(re.compile(r"[?&]query="))


def test_e2e_export_in_the_bulk_bar_downloads_the_ticked_items_only(
    page: Page, base_url: str, estate: None, tmp_path: Path
) -> None:
    sign_in_as(page, base_url, "ana")
    _list(page)
    page.get_by_role("checkbox", name="Tick e2e-ib-a1", exact=True).check()
    page.get_by_role("checkbox", name="Tick e2e-ib-a3", exact=True).check()
    bar = page.get_by_role("region", name="Ticked items")
    expect(bar).to_contain_text("2 ticked")
    bar.get_by_role("button", name="Export", exact=True).click()
    form = bar.get_by_role("form", name="Export the items")
    expect(form).to_contain_text("the ticked items")
    with page.expect_download() as info:
        form.get_by_role("button", name="Download").click()
    download = info.value
    saved = tmp_path / download.suggested_filename
    download.save_as(saved)
    expect(form.get_by_role("status")).to_have_text(f"Downloaded {download.suggested_filename}.")
    rows = list(csv.reader(io.StringIO(saved.read_bytes().decode("utf-8").lstrip("\ufeff"), newline="")))
    assert rows[0][0] == "name"
    assert sorted(r[0] for r in rows[1:]) == ["e2e-ib-a1", "e2e-ib-a3"], "the ticked items, and only them"
