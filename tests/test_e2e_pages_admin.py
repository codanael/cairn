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
    ("/ui/data-model?class=server", "Data model", "table"),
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
