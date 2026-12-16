"""End-to-end UI tests of the item page in the design system (UI overhaul step 4, ADR 0061).

The page header, the section navigation that stays in view, the two columns (side facts beside the main column on a
wide screen, above it below 1024 px) and the printed page. Same harness as tests/test_e2e_ui.py; the module-scoped
fixtures give this file its own database. It only reads the demo data.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import re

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

ITEM = "demo-app-billing"
# The sections of the demo application, in page order; each one is in the section navigation.
SECTIONS = (
    "Attributes",
    "Identifiers",
    "Relationships",
    "Contacts",
    "Impact and dependencies",
    "Sources",
    "Software",
    "Vulnerabilities",
    "Fixes",
    "History",
)


def _open(page: Page, url: str) -> None:
    """The item page of the demo application, with every section loaded (the panels load on their own)."""
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select id from cmdb.ci where name = %s and deleted_at is null", (ITEM,)).fetchone()
    assert row is not None
    page.goto(f"/ui/cis/{row[0]}")
    expect(page.get_by_role("heading", level=1, name=ITEM, exact=True)).to_be_visible()
    nav = page.get_by_role("navigation", name="Sections")
    for name in SECTIONS:
        expect(nav.get_by_role("link", name=f"{name} section", exact=True)).to_be_visible()


def _box(locator: Locator) -> dict[str, float]:
    box = locator.bounding_box()
    assert box is not None
    return dict(box)


def _no_sideways_scroll(page: Page) -> bool:
    return bool(page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"))


def test_e2e_the_side_facts_are_beside_the_main_column_and_above_it_below_1024_px(
    page: Page, demo_database: str
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    _open(page, demo_database)
    # The page header: the name alone in the h1, then the class, the organization and the criticality.
    header = page.locator("main header.c-page-header")
    expect(header.get_by_role("heading", level=1)).to_have_text(ITEM)
    expect(header.locator(".c-page-header__meta")).to_contain_text("Application")
    expect(header.locator(".c-page-header__meta .c-crit")).to_be_visible()
    # Changed for UX plan U11: Print and Delete are in "More" now (idea 5); Edit is the one primary action.
    header.get_by_role("button", name="More", exact=True).click()
    for action in ("Print", "Delete"):
        expect(header.get_by_role("menuitem", name=action, exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(header.get_by_role("link", name="Edit", exact=True)).to_be_visible()

    side = page.get_by_role("complementary", name="Key facts")
    main = page.locator(".c-detail__main")
    for term in ("Organization", "Criticality", "Lifecycle", "Created", "Last update"):
        expect(side.locator("dt", has_text=re.compile(rf"^\s*{term}\s*$"))).to_be_visible()
    wide_side, wide_main = _box(side), _box(main)
    assert wide_side["x"] >= wide_main["x"] + wide_main["width"], "the side column is on the right"
    assert abs(wide_side["y"] - wide_main["y"]) < 2, "both columns start at the same height"
    assert wide_side["width"] <= 321
    assert _no_sideways_scroll(page)

    page.set_viewport_size({"width": 1000, "height": 800})
    expect(page.get_by_role("navigation", name="Main")).to_be_hidden()  # an overlay below 1024 px
    narrow_side, narrow_main = _box(side), _box(main)
    assert narrow_side["y"] + narrow_side["height"] <= narrow_main["y"], "the side facts are above the main column"
    assert abs(narrow_side["x"] - narrow_main["x"]) < 2
    assert _no_sideways_scroll(page)


def test_e2e_a_section_link_moves_the_focus_to_its_heading(page: Page, demo_database: str) -> None:
    _open(page, demo_database)
    nav = page.get_by_role("navigation", name="Sections")
    # The links follow the order of the sections.
    names = [re.sub(r"\s+section$", "", n.strip()) for n in nav.get_by_role("link").all_inner_texts()]
    assert [n for n in names if n in SECTIONS] == list(SECTIONS)

    nav.get_by_role("link", name="History section", exact=True).click()
    history = page.get_by_role("heading", level=2, name="History", exact=True)
    expect(history).to_be_focused()
    expect(history).to_be_in_viewport()
    # The heading is not hidden under the top bar and the section navigation, which stays in view.
    nav_box = _box(nav)
    assert nav_box["y"] == pytest.approx(48, abs=1)
    assert _box(history)["y"] >= nav_box["y"] + nav_box["height"] - 1
    assert "#" not in page.url  # the address stays the address of the item

    # With the keyboard: Enter on a link moves the focus too, and Tab goes on from the heading.
    nav.get_by_role("link", name="Contacts section", exact=True).focus()
    page.keyboard.press("Enter")
    contacts = page.get_by_role("heading", level=2, name="Contacts", exact=True)
    expect(contacts).to_be_focused()
    assert _box(contacts)["y"] >= nav_box["y"] + nav_box["height"] - 1
    page.keyboard.press("Tab")
    assert page.evaluate("() => document.getElementById('contacts').contains(document.activeElement)")


def test_e2e_print_shows_every_section_without_navigation_or_buttons(page: Page, demo_database: str) -> None:
    _open(page, demo_database)
    page.emulate_media(media="print")
    expect(page.get_by_role("heading", level=1, name=ITEM, exact=True)).to_be_visible()
    for name in SECTIONS:
        expect(page.get_by_role("heading", level=2, name=name, exact=True)).to_be_visible()
    side = page.get_by_role("complementary", name="Key facts")
    expect(side).to_be_visible()
    # One column on paper, the side facts first.
    assert _box(side)["y"] < _box(page.get_by_role("heading", level=2, name="Attributes", exact=True))["y"]
    # The line on top of the page says where and when it was printed.
    line = page.locator(".c-print-line")
    expect(line).to_be_visible()
    content = line.evaluate("p => getComputedStyle(p, '::before').content")
    assert re.match(r'^"Printed from Cairn on \d{4}-\d{2}-\d{2} \d{2}:\d{2}', content), content
    assert _box(line)["y"] < _box(page.get_by_role("heading", level=1))["y"], "on top of the page"
    # No navigation, top bar, section navigation, back link or button on paper (the sort headers of a table stay
    # as plain text).
    for hidden in (
        page.get_by_role("navigation", name="Main"),
        page.locator("header.top"),
        page.get_by_role("navigation", name="Sections"),
        page.get_by_role("link", name="← All configuration items"),
    ):
        expect(hidden).to_be_hidden()
    expect(page.locator("button:not(.sort)").filter(visible=True)).to_have_count(0)

    page.emulate_media(media="screen")
    expect(line).to_be_hidden()
    expect(page.get_by_role("navigation", name="Sections")).to_be_visible()


def test_e2e_the_section_navigation_wraps_and_never_hides_a_focused_element(page: Page, demo_database: str) -> None:
    page.set_viewport_size({"width": 1280, "height": 720})
    _open(page, demo_database)
    nav = page.get_by_role("navigation", name="Sections")
    # Every link is in sight: the links wrap, they never scroll sideways out of view.
    nav_box = _box(nav)
    for link in nav.get_by_role("link").all():
        box = _box(link)
        assert nav_box["x"] <= box["x"] and box["x"] + box["width"] <= nav_box["x"] + nav_box["width"] + 1
    # A small link above the window, focused from the bottom of the page, scrolls into view below the section
    # navigation, not under it.
    page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
    link = page.locator("#relationships section.group a").first
    link.focus()
    expect(link).to_be_focused()
    nav_box = _box(nav)
    assert _box(link)["y"] >= nav_box["y"] + nav_box["height"] - 1
    # Shift+Tab up through the page never puts the focus under the top bar or the section navigation.
    page.locator("#history a").first.focus()
    checked = 0
    for _ in range(12):
        page.keyboard.press("Shift+Tab")
        top = page.evaluate("() => document.activeElement.getBoundingClientRect().top")
        if page.evaluate("() => !!document.activeElement.closest('main .c-detail')"):
            nav_box = _box(nav)
            assert nav_box["y"] == pytest.approx(48, abs=1), "the section navigation stays in view"
            assert top >= nav_box["y"] + nav_box["height"] - 1, "the focused element is below the section navigation"
            checked += 1
    assert checked > 0

    # In a low window the navigation scrolls away with the page, so it covers nothing.
    page.set_viewport_size({"width": 1280, "height": 500})
    page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
    expect(nav).not_to_be_in_viewport()
