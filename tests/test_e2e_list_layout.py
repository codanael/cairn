"""End-to-end UI tests of the item list in the design system (UI overhaul step 3, ADR 0061).

The page header, the table with its header row that stays in view, the row height the person chooses, and a window
of 1024 px. Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database. Like
the paging test of tests/test_e2e_ui.py, it adds 60 servers (`e2e-layout-NN`), so the first page of the list is full.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Locator, Page, expect

import test_e2e_ui

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

REGION = ".c-table-scroll"
LIST = "/ui/?q=e2e-layout"


@pytest.fixture(scope="module", autouse=True)
def sixty_servers(demo_database: str) -> None:
    with psycopg.connect(demo_database) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Rows for the list layout tests', gen_random_uuid(), null)")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle)"
            b" select k.id, 'e2e-layout-' || lpad(n::text, 2, '0'), 'active'"
            b" from cmdb.ci_class k, generate_series(1, 60) n where k.code = 'server'"
        )


def _open_list(page: Page) -> Locator:
    """The list of the 60 servers, loaded: 50 items and the header row. Returns the table."""
    page.goto(LIST)
    table = page.get_by_role("table", name="Configuration items")
    expect(table.get_by_role("row")).to_have_count(51)
    expect(page.get_by_role("row")).to_have_count(51)  # no other table or row on the page
    return table


def _box(locator: Locator) -> dict[str, float]:
    box = locator.bounding_box()
    assert box is not None
    return dict(box)


def _storage(page: Page) -> list[int]:
    return list(page.evaluate("() => [localStorage.length, sessionStorage.length]"))


def test_e2e_the_list_has_a_page_header_and_its_table_in_a_scroll_region(page: Page) -> None:
    table = _open_list(page)
    main = page.get_by_role("main")
    expect(main.locator("header.c-page-header").get_by_role("heading", level=1)).to_have_text("Configuration items")
    expect(page.get_by_role("banner")).to_have_count(1)  # the page header is not a second banner
    region = page.get_by_role("region", name="Configuration items")
    expect(region.get_by_role("table", name="Configuration items")).to_be_visible()
    expect(page.get_by_text("Showing 1–50 of 60")).to_be_visible()
    expect(page.get_by_role("navigation", name="Pages").get_by_role("link", name="Next")).to_be_visible()
    expect(table.get_by_role("columnheader").first).to_have_text("Name")
    expect(table.get_by_role("columnheader", name="Last update")).to_have_count(1)
    expect(page.get_by_role("alert")).to_have_count(0)


def test_e2e_the_header_row_stays_in_view_while_the_rows_scroll(page: Page) -> None:
    table = _open_list(page)
    region = page.get_by_role("region", name="Configuration items")
    header = table.get_by_role("columnheader", name="Name")
    first = table.get_by_role("row").nth(1).get_by_role("link")
    expect(first).to_be_in_viewport()

    # The region takes the keyboard: Page Down scrolls the rows, not the page.
    region.focus()
    page.keyboard.press("PageDown")
    page.keyboard.press("PageDown")
    page.wait_for_function(f"() => document.querySelector('{REGION}').scrollTop > 200")
    expect(first).not_to_be_in_viewport()
    expect(header).to_be_in_viewport()
    assert abs(_box(header)["y"] - _box(region)["y"]) <= 2, "the header row stays at the top of the table"
    hit = header.evaluate(
        "(th) => { const r = th.getBoundingClientRect();"
        " return th.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)); }"
    )
    assert hit, "no row covers the header row"

    # The whole page scrolled to its end: the header row is still under the top bar, not behind it.
    page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
    page.wait_for_function("() => window.scrollY > 0 || document.documentElement.scrollHeight <= window.innerHeight")
    expect(header).to_be_in_viewport()
    top_bar = _box(page.get_by_role("banner"))
    assert _box(header)["y"] >= top_bar["y"] + top_bar["height"] - 1
    expect(page.get_by_role("navigation", name="Pages").get_by_role("link", name="Next")).to_be_in_viewport()


def test_e2e_the_row_height_is_remembered_and_nothing_is_stored_before(page: Page) -> None:
    table = _open_list(page)
    row = table.get_by_role("row").nth(1)
    expect(table).to_have_attribute("data-density", "compact")
    expect(page.get_by_role("radio", name="Compact")).to_be_checked()
    assert round(_box(row)["height"]) == 32
    assert _storage(page) == [0, 0], "the list keeps nothing in the browser by itself"

    page.get_by_role("radio", name="Comfortable").check()
    expect(table).to_have_attribute("data-density", "comfortable")
    assert round(_box(row)["height"]) == 40
    assert _storage(page) == [1, 0]

    page.reload()
    table = _open_list(page)
    expect(table).to_have_attribute("data-density", "comfortable")
    expect(page.get_by_role("radio", name="Comfortable")).to_be_checked()
    page.get_by_role("radio", name="Compact").check()
    expect(table).to_have_attribute("data-density", "compact")


def test_e2e_the_list_is_usable_in_a_window_of_1024_px(page: Page) -> None:
    page.set_viewport_size({"width": 1024, "height": 768})
    table = _open_list(page)
    expect(page.get_by_role("navigation", name="Main")).to_be_visible()  # 1024 px: the navigation stays a column
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth"), "no sideways scroll"
    for control in (
        page.get_by_role("heading", level=1, name="Configuration items"),
        page.get_by_role("main").get_by_role("link", name="New configuration item"),
        page.get_by_label("Name"),
        page.get_by_label("Class"),
        page.get_by_label("Criticality"),
        page.get_by_role("radio", name="Comfortable"),
    ):
        expect(control).to_be_in_viewport()
        box = _box(control)
        assert box["x"] >= 0 and box["x"] + box["width"] <= 1024, f"{control} is cut"

    # A table wider than the window scrolls sideways in its region, not the page.
    last = table.get_by_role("columnheader", name="Last update")
    last.scroll_into_view_if_needed()
    expect(last).to_be_in_viewport()
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")

    next_page = page.get_by_role("navigation", name="Pages").get_by_role("link", name="Next")
    next_page.scroll_into_view_if_needed()
    expect(next_page).to_be_in_viewport()
    next_page.click()
    expect(page.get_by_text("Showing 51–60 of 60")).to_be_visible()
    # The new page starts at its first row.
    assert page.evaluate(f"() => document.querySelector('{REGION}').scrollTop") == 0
    link = table.get_by_role("row").nth(1).get_by_role("link")
    name = link.inner_text()
    link.click()
    expect(page.get_by_role("heading", level=1, name=name, exact=True)).to_be_visible()
