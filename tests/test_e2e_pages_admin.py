"""End-to-end UI tests of the Administration pages in the design system (UI overhaul step 6, part B, ADR 0061).

One smoke test per page: Data model, Lists, Uniqueness rules, Rights, Access, Jobs and API log. Each page has one
`h1` in its page header (inside the content, not a second banner), no sideways scroll in a window of 1280 px, and a
visible focus ring on its first control when the keyboard reaches it. Same harness as tests/test_e2e_ui.py (sign-in
off, so the user is an administrator and may read the API log); the module-scoped fixtures give this file its own
database. It writes nothing.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

from playwright.sync_api import Page, expect

import test_e2e_ui

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

# The page, its h1, and an element that shows once its data is loaded.
PAGES = [
    ("/ui/data-model?class=server&tab=attributes", "Data model", "table"),  # (UX plan U17: tabs)
    ("/ui/lists", "Lists", "table"),
    ("/ui/uniqueness-rules", "Uniqueness rules", "text=There are no uniqueness rules."),
    ("/ui/rights", "Rights", "table"),
    ("/ui/access", "Access by organization", "text=Recent changes"),
    ("/ui/jobs", "Jobs", "table"),
    ("/ui/api-log", "API log", ".c-table-toolbar__count"),
]

# The controls a person reaches with the keyboard, in the content of the page.
CONTROLS = "main#content :is(a[href], input:not([type=hidden]), select, textarea, button):visible"


@pytest.mark.parametrize(("path", "title", "loaded"), PAGES, ids=[p[1] for p in PAGES])
def test_e2e_an_administration_page_follows_the_design_system(page: Page, path: str, title: str, loaded: str) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(path)
    main = page.locator("main#content")
    expect(main.get_by_role("heading", level=1, name=title, exact=True)).to_be_visible()
    expect(main.locator(loaded).first).to_be_visible()
    expect(page.get_by_role("alert")).to_have_count(0)

    # One h1, in the page header, which is a header of the content and not a second banner.
    expect(page.locator("h1")).to_have_count(1)
    header = main.locator("header.c-page-header")
    expect(header).to_have_count(1)
    expect(header.locator("h1")).to_have_text(title)
    expect(page.get_by_role("banner")).to_have_count(1)

    # Nothing goes past the right edge of the window.
    assert page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"), title

    # The first control of the page shows the focus ring when the keyboard reaches it.
    first = page.locator(CONTROLS).filter(visible=True).first
    first.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    expect(first).to_be_focused()
    ring = first.evaluate(
        "el => { const s = getComputedStyle(el); return { visible: el.matches(':focus-visible'),"
        " style: s.outlineStyle, width: parseFloat(s.outlineWidth) }; }"
    )
    assert ring["visible"], title
    assert ring["style"] != "none", title
    assert ring["width"] >= 2, title


@pytest.mark.parametrize(("path", "title", "loaded"), PAGES, ids=[p[1] for p in PAGES])
def test_e2e_an_administration_page_fits_a_window_of_1024_px(page: Page, path: str, title: str, loaded: str) -> None:
    # A table wider than the page scrolls in its own named region; the page itself never scrolls sideways.
    page.set_viewport_size({"width": 1024, "height": 768})
    page.goto(path)
    expect(page.locator("main#content").locator(loaded).first).to_be_visible()
    assert page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"), title


def _in_view(page: Page, selector: str) -> bool:
    """The element is inside the window and not cut by the right edge of its scroll region."""
    return bool(
        page.locator(selector).first.evaluate(
            "el => { const r = el.getBoundingClientRect(); const s = el.closest('.c-table-scroll');"
            " const right = s ? Math.min(s.getBoundingClientRect().right, innerWidth) : innerWidth;"
            " return r.width > 0 && r.right <= right + 1; }"
        )
    )


def test_e2e_the_row_actions_are_in_view_at_1280_px(page: Page) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto("/ui/jobs")
    expect(page.get_by_role("table", name="Schedules")).to_be_visible()
    assert _in_view(page, "button[aria-label='Run cleanup_old_jobs now']")
    page.goto("/ui/data-model?class=server&tab=rules")  # (UX plan U17: the rules are in their tab)
    expect(page.get_by_role("table", name="Relationships allowed for Server")).to_be_visible()
    assert _in_view(page, "button[aria-label^='Delete the rule']")


def test_e2e_the_class_tree_is_beside_the_class_and_indented_by_level(page: Page) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto("/ui/data-model?class=server")
    tree = page.get_by_role("navigation", name="Classes")
    current = tree.locator("a[aria-current=page]")
    expect(current).to_have_text("Server")
    root = tree.get_by_role("link", name="Configuration item", exact=True)
    pad = "el => parseFloat(getComputedStyle(el).paddingLeft)"
    assert current.evaluate(pad) > tree.get_by_role("link", name="Host", exact=True).evaluate(pad) > root.evaluate(pad)
    tree_box = tree.bounding_box()
    class_box = page.locator("section[aria-labelledby=class-title]").bounding_box()
    assert tree_box and class_box
    assert tree_box["x"] + tree_box["width"] <= class_box["x"]
    assert abs(tree_box["y"] - class_box["y"]) < 40


def test_e2e_the_sticky_save_bar_never_hides_the_focused_right(page: Page) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto("/ui/rights")
    expect(page.get_by_role("table").first).to_be_visible()
    bar = page.locator(".c-form__actions--sticky")
    expect(bar.get_by_role("button", name="Save the rights")).to_be_in_viewport()
    page.locator("main form select").first.focus()
    covered = (
        "() => { const a = document.activeElement, b = document.querySelector('.c-form__actions--sticky');"
        " if (a.tagName !== 'SELECT') return null; const r = a.getBoundingClientRect(), s = b.getBoundingClientRect();"
        " return r.bottom > s.top + 1 && r.top < s.bottom ? a.getAttribute('aria-label') : null; }"
    )
    hidden = []
    # With the keyboard, well past the bottom of the window: the page scrolls the focus above the bar.
    for _ in range(250):
        page.keyboard.press("Tab")
        if label := page.evaluate(covered):
            hidden.append(label)
    assert hidden == []
