"""End-to-end UI tests, phase 6 step 16: templates of items (design section 3.6, ADR 0063).

Plan: docs/e2e-ui-test-plan.md. Same harness as tests/test_e2e_ui.py (sign-in off, the demo estate); the
module-scoped fixtures give this file its own database. A person opens a server, uses "Save as template" (the host name
is not copied) and saves the template; the page "Templates" lists it. "New item" from the list
opens the form of a new item filled from the template; the item is created with those values. On the form of a new
item, "Start from a template" offers the templates of the chosen class. Then the template is changed and deleted.
`ci/e2e` runs this file.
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


def _one(url: str, sql: bytes, *params: object) -> tuple[object, ...]:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql, params or None).fetchone()
    assert row is not None
    return row


def test_e2e_save_an_item_as_a_template_then_make_a_new_item_from_it(page: Page, demo_database: str) -> None:
    source_id, cpu, model = _one(
        demo_database,
        b"select c.id::text, c.attrs ->> 'cpu_count', c.product_model_id::text from cmdb.ci c "
        b"where c.name = 'demo-esx-01'",
    )
    assert cpu is not None and model is not None

    # "Save as template" on the item page: the form starts from the values of the item.
    page.goto(f"/ui/cis/{source_id}")
    # Changed for UX plan U11: the action is in "More" now (idea 5), with the same name.
    page.get_by_role("button", name="More", exact=True).click()
    page.get_by_role("menuitem", name="Save as template").click()
    expect(page.get_by_role("heading", level=1, name="New template")).to_be_visible()
    expect(page.get_by_text("The values come from demo-esx-01.")).to_be_visible()
    expect(page.get_by_label("CPU count")).to_have_value(str(cpu))
    page.get_by_label("Name", exact=True).fill("ESX host")
    # The host name names one item: "Save as template" leaves it empty.
    expect(page.get_by_label("FQDN")).to_have_value("")
    page.get_by_label("Reason").fill("a template for new hypervisors")
    page.get_by_role("button", name="Save the template").click()

    # The page "Templates" lists it.
    expect(page.get_by_role("heading", level=1, name="Templates")).to_be_visible()
    row = page.get_by_role("row").filter(has_text="ESX host")
    expect(row).to_contain_text("Server")
    code, values, reason = _one(
        demo_database,
        b"select t.code, t.item_values, c.reason from catalog.ci_template t "
        b"join catalog.ci_template_history h on h.template_id = t.id join cmdb.change_set c on c.id = h.change_set_id "
        b"where t.name = 'ESX host'",
    )
    assert code == "esx-host" and reason == "a template for new hypervisors"
    assert isinstance(values, dict) and "fqdn" not in values["attrs"] and values["product_model_id"] == model

    # "New item" from the list: the form is filled from the template, the item gets its values.
    row.get_by_role("link", name="New item from ESX host").click()
    expect(page.get_by_role("heading", level=1, name="New configuration item")).to_be_visible()
    expect(page.get_by_label("Start from a template")).to_have_value("esx-host")
    expect(page.get_by_label("Class")).to_have_value("server")
    expect(page.get_by_label("CPU count")).to_have_value(str(cpu))
    page.get_by_label("Name", exact=True).fill("demo-esx-09")
    page.get_by_label("FQDN").fill("demo-esx-09.demo.invalid")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="demo-esx-09")).to_be_visible()
    made = _one(
        demo_database,
        b"select c.attrs ->> 'cpu_count', c.product_model_id::text, c.lifecycle from cmdb.ci c "
        b"where c.name = 'demo-esx-09'",
    )
    assert made[0] == cpu and made[1] == model

    # On the form of a new item, the templates of the chosen class are offered.
    page.goto("/ui/cis/new")
    page.get_by_label("Class").select_option("server")
    choice = page.get_by_label("Start from a template")
    expect(choice.locator("option")).to_have_text(["No template", "ESX host"])
    choice.select_option("esx-host")
    expect(page.get_by_label("CPU count")).to_have_value(str(cpu))
    page.get_by_label("Class").select_option("application")
    expect(page.get_by_label("Start from a template")).to_have_count(0)

    # Change it, then delete it.
    page.goto("/ui/templates")
    page.get_by_role("link", name="Edit ESX host").click()
    expect(page.get_by_role("heading", level=1, name=re.compile("Edit ESX host"))).to_be_visible()
    page.get_by_label("Description").fill("Hypervisors of both datacenters")
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_role("row").filter(has_text="ESX host")).to_contain_text("Hypervisors of both datacenters")
    page.get_by_role("link", name="Edit ESX host").click()
    page.get_by_role("button", name="Delete", exact=True).click()
    page.get_by_role("button", name="Delete the template").click()
    expect(page.get_by_role("heading", level=1, name="Templates")).to_be_visible()
    expect(page.get_by_role("row").filter(has_text="ESX host")).to_have_count(0)
    ops = _one(
        demo_database,
        b"select string_agg(op, '' order by id) from catalog.ci_template_history where code = 'esx-host'",
    )
    assert ops == ("IUD",)
