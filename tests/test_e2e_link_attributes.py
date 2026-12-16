"""End-to-end UI tests of attributes on relationships (roadmap 3.4, ADR 0025).

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. The tests run in order: a data flow with a protocol, a port and a direction is shown on the
item page, its port is changed there (with a version in the history), a new data flow is added with its attributes,
and an administrator adds an attribute to the relationship type on the data model page. `ci/e2e` runs this file.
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


def _rows(url: str, sql: str, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode(), params).fetchall()


def _ci_id(url: str, name: str) -> object:
    return _rows(url, "select id from cmdb.ci where name = %s and deleted_at is null", name)[0][0]


def _flow_attrs(url: str, source: str, target: str) -> object:
    found = _rows(
        url,
        "select r.attrs from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id and t.code = 'data_flow' "
        "join cmdb.ci s on s.id = r.source_ci_id join cmdb.ci g on g.id = r.target_ci_id "
        "where s.name = %s and g.name = %s and r.deleted_at is null",
        source,
        target,
    )
    return found[0][0] if found else None


def test_e2e_the_attributes_of_a_relationship_are_shown_and_changed_on_the_item_page(
    page: Page, demo_database: str
) -> None:
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e-setup')")
        conn.execute(
            b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id, attrs) "
            b'select t.id, s.id, g.id, \'{"protocol": "https", "port": 443, "direction": "one way"}\' '
            b"from cmdb.rel_type t, cmdb.ci s, cmdb.ci g "
            b"where t.code = 'data_flow' and s.name = 'demo-app-portal-prod' and g.name = 'demo-app-billing-prod'"
        )
    page.goto(f"/ui/cis/{_ci_id(demo_database, 'demo-app-portal-prod')}")
    group = page.get_by_role("region", name="sends data to")
    expect(group).to_contain_text("demo-app-billing-prod")
    expect(group).to_contain_text("Direction: one way · Port: 443 · Protocol: HTTPS")

    group.get_by_role("button", name="Change sends data to demo-app-billing-prod").click()
    form = page.locator("app-rel-edit form")
    expect(form.get_by_role("heading", name='Change "sends data to demo-app-billing-prod"')).to_be_focused()
    expect(form.get_by_label("Port")).to_have_value("443")
    form.get_by_label("Port").fill("eighty")
    form.get_by_role("button", name="Save").click()
    expect(form).to_contain_text("Port must be a whole number.")
    form.get_by_label("Port").fill("8443")
    form.get_by_label("Protocol").select_option(label="TCP")
    form.get_by_label("Reason").fill("e2e: new port")
    form.get_by_role("button", name="Save").click()
    expect(group).to_contain_text("Port: 8443 · Protocol: TCP")
    assert _flow_attrs(demo_database, "demo-app-portal-prod", "demo-app-billing-prod") == {
        "protocol": "tcp",
        "port": 8443,
        "direction": "one way",
    }
    history = page.get_by_role("table", name="History of this item, newest first")
    expect(history.get_by_role("row", name=re.compile(r"attrs\.port: 443 → 8443"))).to_be_visible()
    expect(history.get_by_role("row", name=re.compile(r"e2e: new port"))).to_be_visible()


def test_e2e_a_new_relationship_gets_its_attributes_from_the_add_form(page: Page, demo_database: str) -> None:
    page.goto(f"/ui/cis/{_ci_id(demo_database, 'demo-app-crm-prod')}")
    # Changed for UX plan U12: the form stays closed until its button is clicked.
    page.get_by_role("button", name="Add a relationship", exact=True).click()
    form = page.locator("app-rel-add form")
    form.get_by_label("Relationship").select_option(label="sends data to · Database instance")
    form.get_by_role("searchbox", name="Database instance").fill("demo-db-crm")
    form.get_by_role("radio", name=re.compile("demo-db-crm")).check()
    form.get_by_label("Protocol").select_option(label="TCP")
    form.get_by_role("textbox", name="Port").fill("5432")
    form.get_by_label("Direction").select_option(label="both ways")
    form.get_by_role("button", name="Add").click()
    group = page.get_by_role("region", name="sends data to")
    expect(group).to_contain_text("demo-db-crm")
    expect(group).to_contain_text("Direction: both ways · Port: 5432 · Protocol: TCP")
    assert _flow_attrs(demo_database, "demo-app-crm-prod", "demo-db-crm") == {
        "protocol": "tcp",
        "port": 5432,
        "direction": "both ways",
    }


def test_e2e_an_administrator_adds_an_attribute_to_a_relationship_type(page: Page, demo_database: str) -> None:
    page.goto("/ui/data-model?tab=types")  # (UX plan U17: the relationship types are in their tab)
    expect(page.get_by_role("heading", level=1, name="Data model")).to_be_visible()
    types = page.locator("#rel-types + table")
    flow = types.get_by_role("row", name=re.compile(r"^sends data to"))
    expect(flow).to_contain_text("Protocol")
    expect(flow).to_contain_text("Value from a list")
    flow.get_by_role("button", name="New attribute of sends data to").click()
    form = page.locator("app-attribute-form form")
    form.get_by_label("Code").fill("encrypted")
    form.get_by_label("Label").fill("Encrypted")
    form.get_by_label("Type").select_option(label="Yes or no")
    expect(form.get_by_label("Type").locator("option", has_text="Link to an item")).to_have_count(0)
    form.get_by_role("button", name="Add the attribute").click()
    expect(page.get_by_role("status")).to_have_text("The attribute is saved.")
    expect(flow).to_contain_text("Encrypted")
    assert _rows(
        demo_database,
        "select d.data_type from cmdb.rel_attr_def d join cmdb.rel_type t on t.id = d.rel_type_id "
        "where t.code = 'data_flow' and d.code = 'encrypted'",
    ) == [("bool",)]
    page.get_by_role("navigation", name="Parts of the data model").get_by_role("link", name="Recent changes").click()
    expect(page.get_by_role("table", name=re.compile("Recent changes"))).to_contain_text(
        "Relationship attribute added: data_flow.encrypted"
    )
