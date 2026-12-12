"""End-to-end smoke tests of the Reports pages in the design system (UI overhaul step 7, part B, ADR 0061).

One test per page: Search, Saved searches and one saved search, Data quality, one rule and the rule editor,
Dashboards, one dashboard and the editor, Delete items, Change items, and Copy an item. Each page has one `h1`, inside
its page header (a header of the content, not a second banner); in a window of 1280 px and of 1024 px it does not
scroll sideways; the first control of the page shows the focus ring when the keyboard reaches it. Same harness as
tests/test_e2e_ui.py (sign-in off, so every page is open); the module-scoped fixtures give this file its own
database. It adds one saved search, and changes nothing else.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
from urllib.parse import quote

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect
from psycopg.types.json import Jsonb

import test_e2e_ui

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

SAVED = "e2e-reports-servers"
# A search at a past date: the page shows the banner of the past.
PAST = {"v": 1, "class": "server", "at": "2026-01-01T00:00:00Z"}
RULE = "application-without-owner"

# The page (its address, with {names} read from the demo data) and the words of its h1.
PAGES = [
    ("/search", "Search"),
    (f"/search?query={quote(json.dumps(PAST))}", "Search"),
    ("/saved-searches", "Saved searches"),
    (f"/saved-searches/{SAVED}", "E2E reports servers"),
    ("/quality", "Data quality"),
    (f"/quality/rules/{RULE}", "Active application with no owner"),
    (f"/quality/rules/{RULE}/edit", "Edit the data quality rule"),
    ("/dashboards", "Dashboards"),
    ("/dashboards/overview", "Overview"),
    ("/dashboards/new", "New dashboard"),
    ("/bulk/delete", "Delete items"),
    ("/bulk/update", "Change items"),
    ("/cis/{ci}/copy", "Copy {ci_name}"),
]


@pytest.fixture(scope="module")
def names(demo_database: str) -> dict[str, str]:
    """One item of the demo data, and a saved search of servers."""
    with psycopg.connect(demo_database) as conn:
        row = conn.execute(b"select id, name from cmdb.ci where name = 'demo-srv-db-01'").fetchone()
        assert row is not None
        conn.execute(b"select cmdb.begin_change('e2e')")
        conn.execute(
            b"insert into reporting.saved_query (code, name, query, owner, owner_name, updated_by) "
            b"values (%s, 'E2E reports servers', %s, 'e2e', 'e2e', 'e2e')",
            (SAVED, Jsonb({"v": 1, "class": "server"})),
        )
    return {"ci": str(row[0]), "ci_name": str(row[1])}


def _open(page: Page, path: str, heading: str, width: int) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    page.goto("/ui" + path)
    expect(page.get_by_role("heading", level=1, name=heading, exact=True)).to_be_visible()
    expect(page.locator("main .c-loading")).to_have_count(0)  # loaded


def _no_sideways_scroll(page: Page) -> bool:
    return bool(page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"))


@pytest.mark.parametrize(("path", "heading"), PAGES, ids=[p for p, _ in PAGES])
def test_e2e_a_reports_page_has_its_header_no_sideways_scroll_and_a_visible_focus(
    page: Page, names: dict[str, str], path: str, heading: str
) -> None:
    title = heading.format(**names)
    _open(page, path.format(**names), title, 1280)

    # One h1, the title of the page header (a header inside main, not a second banner).
    expect(page.locator("h1")).to_have_count(1)
    expect(page.locator("main header.c-page-header h1")).to_have_text(title)
    expect(page.get_by_role("banner")).to_have_count(1)
    assert _no_sideways_scroll(page), "no sideways scroll at 1280 px"

    # The keyboard reaches the first control of the page, which shows the focus ring.
    page.locator("main").focus()
    page.keyboard.press("Tab")
    focused = page.evaluate(
        """() => {
            const el = document.activeElement;
            const style = el ? getComputedStyle(el) : null;
            return {
                inMain: !!el && !!el.closest('main') && el.tagName !== 'MAIN',
                visible: !!el && el.matches(':focus-visible'),
                style: style ? style.outlineStyle : 'none',
                width: style ? parseFloat(style.outlineWidth) : 0,
            };
        }"""
    )
    assert focused["inMain"], "the first Tab stays in the page"
    assert focused["visible"], "the focus is visible"
    assert focused["style"] != "none", "the focus ring is visible"
    assert focused["width"] >= 2, "the focus ring is at least 2 px"

    # A narrower window: a wide table scrolls in its own region, the page never sideways.
    _open(page, path.format(**names), title, 1024)
    assert _no_sideways_scroll(page), "no sideways scroll at 1024 px"


def test_e2e_search_at_a_past_date_shows_a_banner_with_the_way_back(page: Page) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(f"/ui/search?query={quote(json.dumps(PAST))}")
    banner = page.locator("main .c-banner#s-as-of")
    expect(banner).to_contain_text("The CMDB as it was on")
    expect(banner.get_by_role("button", name="Back to today")).to_be_visible()
    # The banner is under the page header, above the form.
    header = page.locator("main header.c-page-header").bounding_box()
    box = banner.bounding_box()
    form = page.get_by_role("search", name="Search configuration items").bounding_box()
    assert header and box and form
    assert header["y"] < box["y"] < form["y"]


def test_e2e_the_bulk_pages_show_their_steps_as_a_numbered_line(page: Page) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    steps_of = {
        "/ui/bulk/delete": ["Items", "Preview", "Delete"],
        "/ui/bulk/update": ["Items and fields", "Preview", "Change"],
    }
    for path, words in steps_of.items():
        page.goto(path)
        steps = page.get_by_role("list", name="Steps").get_by_role("listitem")
        expect(steps.locator(".c-steps__label")).to_have_text(words)
        expect(steps.first).to_have_attribute("aria-current", "step")
        expect(page.locator("[aria-current=step]")).to_have_count(1)
        # One line: the steps sit side by side.
        tops = {round(b["y"]) for b in (steps.nth(i).bounding_box() for i in range(3)) if b}
        assert len(tops) == 1, path
        # Each step shows its number, in a circle before its words.
        expect(steps.locator(".c-steps__number")).to_have_text(["1", "2", "3"])
        radius = steps.nth(1).locator(".c-steps__number").evaluate("el => getComputedStyle(el).borderRadius")
        assert radius != "0px", path


def test_e2e_the_dashboard_charts_draw_with_the_data_colours(page: Page) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto("/ui/dashboards/overview")
    classes = page.get_by_role("region", name="Items by class")
    bar = classes.locator("svg rect.c-chart__bar").first
    expect(bar).to_be_visible()
    colours = page.evaluate(
        """() => {
            const root = getComputedStyle(document.documentElement);
            const probe = document.createElement('div');
            document.body.append(probe);
            probe.style.color = root.getPropertyValue('--data-1');
            const data1 = getComputedStyle(probe).color;
            probe.remove();
            return data1;
        }"""
    )
    assert bar.evaluate("el => getComputedStyle(el).fill") == colours
    number = page.get_by_role("region", name="Items", exact=True).locator(".number")
    expect(number).to_have_class("number c-tile__value")
