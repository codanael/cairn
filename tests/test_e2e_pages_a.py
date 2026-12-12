"""End-to-end smoke tests of the People and Inventory pages in the design system (UI overhaul step 6, ADR 0061).

One test per page: the page has one `h1`, inside its page header; at 1280 px it does not scroll sideways; the first
control after the start of the content shows the focus ring when the keyboard reaches it. Same harness as
tests/test_e2e_ui.py (sign-in off, so every page and form is open); the module-scoped fixtures give this file its own
database. It only reads the demo data. The Administration pages have their own file (tests/test_e2e_pages_admin.py).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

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

PURL = "pkg:npm/e2e-pages-a"

# The page (its address, with {names} read from the demo data) and the words of its h1.
PAGES = [
    ("/organizations", "Organizations"),
    ("/organizations/{org}", "{org_name}"),
    ("/organizations/new", "New organization"),
    ("/organizations/{org}/edit", "Edit {org_name}"),
    ("/teams", "Teams"),
    ("/teams/{team}", "{team_name}"),
    ("/teams/new", "New team"),
    ("/teams/{team}/edit", "Edit {team_name}"),
    ("/people", "People"),
    ("/people/{person}", "{person_name}"),
    ("/people/new", "New person"),
    ("/people/{person}/edit", "Edit {person_name}"),
    ("/locations", "Locations"),
    ("/software", "Software"),
    (f"/software?purl={PURL}", PURL),
    ("/product-models", "Product models"),
    ("/product-models/new", "New product model"),
    ("/product-models/{model}/edit", "Edit {model_name}"),
    ("/end-of-support", "Items past or near the end of support"),
    ("/duplicates", "Possible duplicates"),
    ("/deleted", "Deleted items"),
    ("/templates", "Templates"),
    ("/templates/new", "New template"),
]


@pytest.fixture(scope="module")
def names(demo_database: str) -> dict[str, str]:
    """The ids and names of one organization, team, person and product model of the demo data."""
    out: dict[str, str] = {}
    with psycopg.connect(demo_database) as conn:
        for key, sql in (
            ("org", "select id, name from party.party where external_id = 'demo-org-it'"),
            ("team", "select id, name from party.party where external_id = 'demo-team-linux'"),
            ("person", "select id, name from party.party where external_id = 'demo-person-cleo.placeholder'"),
            (
                "model",
                "select m.id, trim(f.name || ' ' || m.name || ' ' || m.version) from catalog.product_model m "
                "join catalog.manufacturer f on f.id = m.manufacturer_id order by m.name limit 1",
            ),
        ):
            row = conn.execute(sql.encode()).fetchone()
            assert row is not None, key
            out[key], out[f"{key}_name"] = str(row[0]), str(row[1])
    return out


@pytest.mark.parametrize(("path", "heading"), PAGES, ids=[p for p, _ in PAGES])
def test_e2e_a_moved_page_has_its_header_no_sideways_scroll_and_a_visible_focus(
    page: Page, names: dict[str, str], path: str, heading: str
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto("/ui" + path.format(**names))
    title = heading.format(**names)
    expect(page.get_by_role("heading", level=1, name=title, exact=True)).to_be_visible()
    expect(page.locator("main .c-loading")).to_have_count(0)  # loaded

    # One h1, the title of the page header (a header inside main, not a second banner).
    expect(page.locator("h1")).to_have_count(1)
    expect(page.locator("main header.c-page-header h1")).to_have_text(title)

    assert page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"), (
        "no sideways scroll at 1280 px"
    )

    # The keyboard reaches the first control of the page, which shows the focus ring.
    page.locator("main").focus()
    page.keyboard.press("Tab")
    focused = page.evaluate(
        """() => {
            const el = document.activeElement;
            const style = el ? getComputedStyle(el) : null;
            return {
                inMain: !!el && !!el.closest('main') && el.tagName !== 'MAIN',
                style: style ? style.outlineStyle : 'none',
                width: style ? parseFloat(style.outlineWidth) : 0,
            };
        }"""
    )
    assert focused["inMain"], "the first Tab stays in the page"
    assert focused["style"] != "none", "the focus ring is visible"
    assert focused["width"] >= 2, "the focus ring is at least 2 px"
