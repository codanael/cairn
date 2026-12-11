"""End-to-end UI tests, phase 6 step 11: dashboards, the data and the view (design section 3.4, ADR 0059).

Plan: docs/e2e-ui-test-plan.md. Same harness as tests/test_e2e_ui.py (sign-in off, the demo estate); the
module-scoped fixtures give this file its own database. A person opens "Dashboards" from the menu, opens the seeded
Overview, reads the number of items, the bars by class with their numbers and their table, the line of the items
added per month, and follows "See the items" to the search. A dashboard with a widget whose attribute is gone shows
"Needs a fix" on that widget, and the other widgets still show. `ci/e2e` runs this file.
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
from psycopg.types.json import Jsonb

import test_e2e_ui

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

LIVE = "c.deleted_at is null and c.lifecycle not in (select code from cmdb.lifecycle_state where is_obsolete)"


def _counts(url: str) -> tuple[int, dict[str, int]]:
    with psycopg.connect(url) as conn:
        total = conn.execute(f"select count(*) from cmdb.ci c where {LIVE}".encode()).fetchone()  # noqa: S608
        by_class = conn.execute(
            f"select k.label, count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id where {LIVE} "  # noqa: S608
            "group by 1".encode()
        ).fetchall()
    assert total is not None
    return int(total[0]), {str(label): int(n) for label, n in by_class}


def test_e2e_open_the_overview_read_its_numbers_and_see_the_items(page: Page, demo_database: str) -> None:
    total, by_class = _counts(demo_database)
    page.goto("/ui/")
    page.get_by_role("link", name="Dashboards", exact=True).click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Dashboards")
    row = page.get_by_role("row").filter(has_text="Overview")
    expect(row).to_contain_text("Everyone")
    row.get_by_role("link", name="Overview").click()
    expect(page).to_have_url(re.compile(r"/ui/dashboards/overview$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Overview")
    expect(page).to_have_title("Overview · Dashboard · Cairn")

    items = page.get_by_role("region", name="Items", exact=True)
    expect(items.locator(".number")).to_have_text(str(total))

    # Bars by class: each class with its number, on the drawing and in the table for screen readers.
    classes = page.get_by_role("region", name="Items by class")
    table = classes.get_by_role("table")
    for label, n in by_class.items():
        expect(table.get_by_role("row", name=f"{label} {n}", exact=True)).to_have_count(1)
    expect(classes.locator("svg rect")).to_have_count(len(by_class))
    expect(classes).to_contain_text(f"{total} items in all.")
    expect(page.get_by_role("region", name="Items by organization").get_by_role("table")).to_contain_text(
        "Demo Finance"
    )
    months = page.get_by_role("region", name="Items added per month")
    expect(months.locator("svg path")).to_have_count(1)
    months.get_by_text("The numbers of each month").click()
    expect(months.get_by_role("table")).to_be_visible()
    expect(page.get_by_role("region", name="Data quality errors by rule")).to_contain_text("have not run yet")

    # "See the items" opens the search with the query of the widget: the same total.
    items.get_by_role("link", name="See the items").click()
    expect(page).to_have_url(re.compile(r"/ui/search\?query="))
    expect(page.get_by_text(re.compile(rf"of {total}\b"))).to_be_visible()


def test_e2e_a_widget_whose_attribute_is_gone_needs_a_fix_and_the_others_show(page: Page, demo_database: str) -> None:
    widgets = [
        {"title": "Servers by OS family", "kind": "groups", "query": {"v": 1, "class": "server"},
         "group_by": "attr:gone_flag"},
        {"title": "Servers", "kind": "count", "query": {"v": 1, "class": "server"}},
    ]  # fmt: skip
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e')")
        # Stored while the attribute existed; it is gone now (the trigger checks against the model of today).
        conn.execute(b"set local session_replication_role = replica")
        conn.execute(
            b"insert into reporting.dashboard (code, name, widgets, owner, owner_name, updated_by) "
            b"values ('e2e-broken', 'Broken one', %s, 'e2e', 'e2e', 'e2e')",
            (Jsonb(widgets),),
        )
        servers = conn.execute(
            f"select count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "  # noqa: S608
            f"where k.code = 'server' and {LIVE}".encode()
        ).fetchone()
    assert servers is not None
    page.goto("/ui/dashboards")
    row = page.get_by_role("row").filter(has_text="Broken one")
    expect(row).to_contain_text("Needs a fix")
    row.get_by_role("link", name="Broken one").click()
    broken = page.get_by_role("region", name="Servers by OS family")
    expect(broken).to_contain_text("Needs a fix")
    expect(broken).to_contain_text("gone_flag")
    expect(page.get_by_role("region", name="Servers", exact=True).locator(".number")).to_have_text(str(servers[0]))
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e')")
        conn.execute(b"delete from reporting.dashboard where code = 'e2e-broken'")
