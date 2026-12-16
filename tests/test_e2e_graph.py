"""End-to-end UI tests of the impact and dependencies of an item, as a list and a graph, and of its print layout
(roadmap 2.5).

Same harness as tests/test_e2e_ui.py (sign-in off, the demo estate); the module-scoped fixtures give this file its own
database. In the demo estate, demo-esx-01 runs demo-vm-billing-01, which runs demo-app-billing-prod, an instance of
demo-app-billing, which the business service demo-svc-invoicing depends on. `ci/e2e` runs this file.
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


def _ci(url: str, name: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select id from cmdb.ci where name = %s and deleted_at is null", (name,)).fetchone()
    assert row is not None
    return str(row[0])


def test_e2e_open_the_impact_graph_and_click_an_item_to_open_it(page: Page, demo_database: str) -> None:
    page.goto(f"/ui/cis/{_ci(demo_database, 'demo-esx-01')}")
    expect(page.get_by_role("heading", level=1, name="demo-esx-01")).to_be_visible()
    views = page.get_by_role("navigation", name="Impact and dependencies")
    # Changed for UX plan U13: the views are two questions, and the graph shows on demand.
    views.get_by_role("link", name="What breaks if this stops?", exact=True).click()
    expect(page).to_have_url(re.compile(r"view=impact"))
    page.get_by_role("button", name="Show the graph").click()

    graph = page.get_by_role("group", name="Impact of demo-esx-01, as a graph")
    expect(graph).to_be_visible()
    expect(graph.get_by_role("link", name="demo-vm-billing-01", exact=True)).to_be_visible()
    expect(graph.get_by_role("link", name="demo-app-billing-prod", exact=True)).to_be_visible()
    # Changed for UX plan U13: one table by class, with criticality and owner instead of the class column.
    impacted = page.get_by_role("table", name="Virtual machine: impacted if this item fails")
    expect(impacted.get_by_role("row", name=re.compile(r"demo-vm-billing-01\b.*\s1\s+Down"))).to_be_visible()

    # Show more around an item: the business service, beyond the first 3 steps, appears.
    expect(graph.get_by_role("link", name="demo-svc-invoicing", exact=True)).to_have_count(0)
    graph.get_by_role("button", name="Show more around demo-app-billing", exact=True).click()
    expect(graph.get_by_role("link", name="demo-svc-invoicing", exact=True)).to_be_visible()

    graph.get_by_role("link", name="demo-vm-billing-01", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="demo-vm-billing-01")).to_be_visible()
    expect(page).to_have_url(re.compile(rf"/ui/cis/{_ci(demo_database, 'demo-vm-billing-01')}$"))


def test_e2e_the_dependencies_list_is_sorted_by_depth_and_links_to_each_item(page: Page, demo_database: str) -> None:
    page.goto(f"/ui/cis/{_ci(demo_database, 'demo-svc-invoicing')}")
    # Changed for UX plan U13: the question "What does this need?", one table by class (the nearest class first),
    # each sorted by depth; the graph shows on demand.
    page.get_by_role("navigation", name="Impact and dependencies").get_by_role(
        "link", name="What does this need?"
    ).click()
    table = page.locator("#impact table.walk")
    expect(table.first).to_be_visible()
    expect(table.first.locator("tbody tr").first.get_by_role("link")).to_have_text("demo-app-billing")
    for name in ("demo-app-billing-prod", "demo-db-billing", "demo-vm-billing-01", "demo-esx-01", "demo-dc-north"):
        expect(table.get_by_role("link", name=name, exact=True)).to_be_visible()
    # The path names the items in between.
    expect(table.get_by_role("row", name=re.compile(r"^demo-db-billing\b"))).to_contain_text(
        "demo-app-billing → demo-app-billing-prod"
    )

    page.get_by_role("button", name="Show the graph").click()
    graph = page.get_by_role("group", name="What demo-svc-invoicing depends on, as a graph")
    expect(graph.get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()
    table.get_by_role("link", name="demo-db-billing", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="demo-db-billing")).to_be_visible()

    # Changed in the review of U13: the sort is seen inside one table with rows at different depths (each class of
    # demo-svc-invoicing has one depth): demo-app-portal-prod needs demo-db-portal (1 step) and demo-db-billing (2).
    page.goto(f"/ui/cis/{_ci(demo_database, 'demo-app-portal-prod')}?view=dependencies")
    databases = page.get_by_role("table", name="Database instance: needed by this item")
    rows = databases.locator("tbody th")
    expect(rows).to_have_text(["demo-db-portal", "demo-db-billing"])
    depth = databases.get_by_role("columnheader", name="Depth")
    expect(depth).to_have_attribute("aria-sort", "ascending")
    depth.get_by_role("button").click()
    expect(depth).to_have_attribute("aria-sort", "descending")
    expect(rows).to_have_text(["demo-db-billing", "demo-db-portal"])
    name = databases.get_by_role("columnheader", name="Name")
    name.get_by_role("button").click()
    expect(name).to_have_attribute("aria-sort", "ascending")
    expect(rows).to_have_text(["demo-db-billing", "demo-db-portal"])
    name.get_by_role("button").click()
    expect(name).to_have_attribute("aria-sort", "descending")
    expect(rows).to_have_text(["demo-db-portal", "demo-db-billing"])


def test_e2e_the_print_layout_shows_the_content_without_the_controls(page: Page, demo_database: str) -> None:
    page.goto(f"/ui/cis/{_ci(demo_database, 'demo-app-billing')}?view=impact")
    page.get_by_role("button", name="Show the graph").click()  # changed for UX plan U13: the graph on demand
    graph = page.get_by_role("group", name="Impact of demo-app-billing, as a graph")
    expect(graph).to_be_visible()
    page.get_by_role("button", name="Zoom in").click()
    viewport = page.locator("svg.graph-canvas g.viewport")
    expect(viewport).to_have_attribute("transform", re.compile(r"scale\(1\.25\)"))

    # The Print button opens the browser's print dialog (here replaced by a counter).
    page.evaluate("() => { window.printed = 0; window.print = () => { window.printed += 1; }; }")
    # Changed for UX plan U11: the action is in "More" now (idea 5), with the same name.
    page.get_by_role("button", name="More", exact=True).click()
    page.get_by_role("menuitem", name="Print").click()
    # Print waits until every section has loaded (UX plan U11), so wait for the call instead of reading it at once.
    page.wait_for_function("() => window.printed === 1")

    page.emulate_media(media="print")
    expect(page.get_by_role("heading", level=1, name="demo-app-billing")).to_be_visible()
    for heading in ("Attributes", "Relationships", "Contacts", "Impact and dependencies", "History"):
        expect(page.get_by_role("heading", level=2, name=heading)).to_be_visible()
    expect(page.locator("dl.facts").first).to_be_visible()
    # Changed for UX plan U13: one table by class.
    expect(page.get_by_role("table", name="Business service: impacted if this item fails")).to_be_visible()
    expect(page.get_by_role("link", name="demo-svc-invoicing", exact=True).first).to_be_visible()
    # The graph prints whole, as drawn (SVG), whatever was zoomed on screen.
    expect(graph).to_be_visible()
    assert viewport.evaluate("g => getComputedStyle(g).transform") == "none"
    # No controls on paper.
    for hidden in (
        page.locator("header.top"),
        page.get_by_role("button", name="More", exact=True),  # holds Print (UX plan U11)
        page.get_by_role("button", name="Zoom in"),
        page.get_by_role("navigation", name="Impact and dependencies"),
        page.get_by_role("form", name="Add a relationship"),
        page.get_by_role("form", name="Add a contact"),
    ):
        expect(hidden).to_be_hidden()

    page.emulate_media(media="screen")
    expect(page.get_by_role("button", name="More", exact=True)).to_be_visible()  # holds Print (UX plan U11)
