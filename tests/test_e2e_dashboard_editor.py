"""End-to-end UI tests, phase 6 step 12: the dashboard editor (design section 3.4, ADR 0059).

Plan: docs/e2e-ui-test-plan.md. Same harness as tests/test_e2e_ui.py (sign-in off, the demo estate); the
module-scoped fixtures give this file its own database. A person makes a dashboard from "New dashboard": two widgets
(a count of servers, the servers per organization), moves one up, sees the numbers before saving, saves, stars it and
finds it under "Starred dashboards" on Home (the item list has no block "My dashboards" since UX plan U19), removes a
widget, then deletes the dashboard. A copy of the Overview keeps its widgets. `ci/e2e` runs this file.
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

LIVE = "c.deleted_at is null and c.lifecycle not in (select code from cmdb.lifecycle_state where is_obsolete)"


def _servers(url: str) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            f"select count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "  # noqa: S608
            f"where k.code = 'server' and {LIVE}".encode()
        ).fetchone()
    assert row is not None
    return int(row[0])


def _add_widget(page: Page, title: str, kind: str | None = None, group_by: str | None = None) -> None:
    page.get_by_role("button", name="Add a widget").click()
    form = page.get_by_role("group", name=re.compile(r"^Widget \d+$"))
    form.get_by_label("Title").fill(title)
    if kind:
        form.get_by_label("Shows").select_option(kind)
    form.get_by_label("Class").select_option("server")
    if group_by:
        form.get_by_label("Group by").select_option(group_by)
    form.get_by_role("button", name="Done").click()
    expect(form).to_have_count(0)


def test_e2e_make_a_dashboard_see_its_numbers_star_change_and_delete_it(page: Page, demo_database: str) -> None:
    servers = str(_servers(demo_database))
    page.goto("/ui/dashboards")
    page.get_by_role("link", name="New dashboard").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("New dashboard")
    expect(page).to_have_title("New dashboard · Cairn")
    page.get_by_label("Name").fill("E2E servers")
    _add_widget(page, "Servers")
    _add_widget(page, "Servers per organization", kind="groups", group_by="organization")
    widgets = page.locator("ol.widgets > li")
    expect(widgets).to_have_count(2)
    page.get_by_role("button", name="Move up widget 2").click()
    expect(widgets.first).to_contain_text("Servers per organization")

    # The numbers before the save, among the items the person may read.
    page.get_by_role("button", name="Show the numbers").click()
    expect(page.get_by_role("heading", name="The numbers now")).to_be_visible()
    expect(page.get_by_role("region", name="Servers", exact=True).locator(".number")).to_have_text(servers)
    expect(page.get_by_role("region", name="Servers per organization")).to_contain_text(f"{servers} items in all.")

    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/ui/dashboards/e2e-servers$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("E2E servers")
    titles = page.locator("section h2")
    expect(titles).to_have_text(["Servers per organization", "Servers"])
    expect(page.get_by_role("region", name="Servers", exact=True).locator(".number")).to_have_text(servers)

    # A star puts it under "Starred dashboards" on Home. (Changed for UX plan U19: the item list no longer has the
    # block "My dashboards".)
    page.get_by_role("button", name="Star", exact=True).click()
    expect(page.get_by_role("button", name="Remove the star")).to_be_visible()
    page.get_by_role("link", name="Configuration items").click()
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    expect(page.locator("main .c-loading")).to_have_count(0)
    expect(page.get_by_role("navigation", name="My dashboards")).to_have_count(0)
    page.goto("/ui/home")
    mine = (
        page.get_by_role("main")
        .locator("section")
        .filter(has=page.get_by_role("heading", level=2, name="Starred dashboards"))
    )
    mine.get_by_role("link", name="E2E servers").click()
    expect(page).to_have_url(re.compile(r"/ui/dashboards/e2e-servers$"))

    # Change: remove a widget.
    page.get_by_role("link", name="Edit", exact=True).click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Edit the dashboard")
    expect(page.get_by_label("Name")).to_have_value("E2E servers")
    page.get_by_role("button", name="Remove widget 1").click()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/ui/dashboards/e2e-servers$"))
    expect(titles).to_have_text(["Servers"])

    # Delete.
    page.get_by_role("link", name="Edit", exact=True).click()
    page.get_by_role("button", name="Delete this dashboard").click()
    page.get_by_role("button", name="Delete", exact=True).click()
    expect(page).to_have_url(re.compile(r"/ui/dashboards$"))
    expect(page.get_by_role("row").filter(has_text="Overview")).to_have_count(1)
    expect(page.get_by_role("row").filter(has_text="E2E servers")).to_have_count(0)
    with psycopg.connect(demo_database) as conn:
        assert conn.execute(b"select count(*) from reporting.dashboard where code = 'e2e-servers'").fetchone() == (0,)


def test_e2e_save_a_copy_of_the_overview_keeps_its_widgets(page: Page, demo_database: str) -> None:
    page.goto("/ui/dashboards/overview")
    expect(page.get_by_role("heading", level=1)).to_have_text("Overview")
    sections = page.locator("section h2")
    expect(sections).to_have_count(8)
    page.get_by_role("link", name="Save a copy").click()
    expect(page.get_by_label("Name")).to_have_value("Copy of Overview")
    expect(page.locator("ol.widgets > li")).to_have_count(8)
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/ui/dashboards/copy-of-overview$"))
    expect(sections).to_have_count(8)
    expect(page.get_by_text("Shared with: Only the owner.", exact=False)).to_be_visible()
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e')")
        conn.execute(b"delete from reporting.dashboard where code = 'copy-of-overview'")
