"""End-to-end UI tests of lists, product models and end of support (roadmap 3.2, ADR 0021).

Same harness as tests/test_e2e_ui.py (sign-in off, so the user may change lists and models, as an administrator); the
module-scoped fixtures give this file its own database. The demo data gives models to some items: demo-srv-db-01 runs
on the DS-640, whose support has ended. `ci/e2e` runs this file.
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


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


def _ci_id(url: str, name: str) -> str:
    return str(_scalar(url, "select id from cmdb.ci where name = %s and deleted_at is null", name))


def test_e2e_an_item_shows_its_models_and_an_ended_support_in_the_error_colour(page: Page, demo_database: str) -> None:
    page.goto(f"/ui/cis/{_ci_id(demo_database, 'demo-srv-db-01')}")
    # Changed for UX plan U12: the new key facts (a chunk of their own) are a `dl.facts` too and can come first.
    facts = page.locator("dl.facts").filter(has_text="Product model")
    expect(facts).to_contain_text("Demo Hardware DS-640")
    expect(facts).to_contain_text("Demo Software Demo Linux 9")
    status = page.locator("#eol-status")
    expect(status).to_have_text(re.compile(r"^\s*Ended \(\d{4}-\d{2}-\d{2}\)\s*$"))
    expect(status).to_have_class(re.compile(r"\beol-ended\b"))
    # A support that ends soon is plain text.
    page.goto(f"/ui/cis/{_ci_id(demo_database, 'demo-vm-billing-01')}")
    status = page.locator("#eol-status")
    expect(status).to_have_text(re.compile(r"^\s*Ends soon \("))
    expect(status).not_to_have_class(re.compile(r"\beol-ended\b"))


def test_e2e_the_list_filters_on_the_end_of_support(page: Page) -> None:
    page.goto("/ui/")
    page.get_by_label("End of support").select_option(label="Ended")
    expect(page).to_have_url(re.compile(r"eol_status=ended"))
    expect(page.get_by_role("link", name="demo-srv-db-01", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-vm-portal-01", exact=True)).to_have_count(0)
    expect(page.get_by_role("columnheader", name="End of support")).to_be_visible()


def test_e2e_create_a_model_give_it_to_a_new_server_and_find_the_server_from_the_model(
    page: Page, demo_database: str
) -> None:
    page.goto("/ui/")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Product models").click()
    expect(page.get_by_role("heading", level=1, name="Product models")).to_be_visible()
    page.get_by_role("link", name="New product model").click()
    # Wait for the form: until the router has shown it, "Manufacturer" is the filter of the list page.
    expect(page.get_by_role("heading", level=1, name="New product model")).to_be_visible()
    manufacturer = page.locator("#p-manufacturer")
    manufacturer.select_option(label="Demo Hardware")
    expect(manufacturer.locator("option:checked")).to_have_text("Demo Hardware")
    page.get_by_label("Name", exact=True).fill("E2E-950")
    page.get_by_label("Kind").select_option(label="Hardware")
    page.get_by_label(re.compile(r"^End of support")).fill("2040-06-30")
    page.get_by_label("Reason").fill("e2e: new model")
    page.get_by_role("button", name="Create").click()
    row = page.get_by_role("row", name=re.compile(r"E2E-950"))
    expect(row).to_contain_text("Supported (2040-06-30)")
    expect(row).to_contain_text("None")

    page.goto("/ui/cis/new?class=server")
    page.get_by_label("Name", exact=True).fill("e2e-model-server")
    model = page.get_by_label("Product model")
    model.select_option(label="Demo Hardware E2E-950")
    expect(model.locator("option:checked")).to_have_text("Demo Hardware E2E-950")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="e2e-model-server", exact=True)).to_be_visible()
    expect(page.locator("#eol-status")).to_have_text(re.compile(r"Supported \(2040-06-30\)"))
    assert (
        _scalar(
            demo_database,
            "select m.name from cmdb.ci c join catalog.product_model m on m.id = c.product_model_id where c.name = %s",
            "e2e-model-server",
        )
        == "E2E-950"
    )

    page.goto("/ui/product-models")
    page.get_by_role("row", name=re.compile(r"E2E-950")).get_by_role("link", name="1 item").click()
    expect(page.locator("#model-filter")).to_contain_text("Demo Hardware E2E-950")
    expect(page.get_by_role("link", name="e2e-model-server", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-srv-db-01", exact=True)).to_have_count(0)
    page.get_by_role("button", name="Show all items").click()
    expect(page.locator("#model-filter")).to_have_count(0)


def test_e2e_an_administrator_adds_a_value_to_a_list_and_makes_it_inactive(page: Page, demo_database: str) -> None:
    page.goto("/ui/")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Lists").click()
    expect(page.get_by_role("heading", level=1, name="Lists")).to_be_visible()
    page.get_by_role("button", name="Add a value to OS family").click()
    form = page.get_by_role("form", name="Add a value to OS family")
    form.get_by_label("Code").fill("e2e_bsd")
    form.get_by_label("Label").fill("E2E BSD")
    form.get_by_role("button", name="Add the value").click()
    expect(page.get_by_role("status")).to_have_text("The value is added.")
    row = page.get_by_role("row", name=re.compile(r"E2E BSD"))
    expect(row).to_contain_text("Yes")

    page.get_by_role("button", name="Change E2E BSD").click()
    form = page.get_by_role("form", name="Change a value of OS family")
    form.get_by_label("In use (offered in forms)").uncheck()
    form.get_by_role("button", name="Save").click()
    expect(page.get_by_role("status")).to_have_text("The value is saved.")
    expect(page.get_by_role("row", name=re.compile(r"E2E BSD"))).to_contain_text("No (inactive)")
    assert (
        _scalar(
            demo_database,
            "select v.active from catalog.lookup_value v join catalog.lookup_list l on l.id = v.list_id"
            " where l.code = 'os_family' and v.code = 'e2e_bsd'",
        )
        is False
    )


def test_e2e_the_report_lists_the_items_past_their_end_of_support(page: Page) -> None:
    page.goto("/ui/product-models")
    page.get_by_role("link", name="Items past or near the end of support").click()
    expect(page.get_by_role("heading", level=1, name="Items past or near the end of support")).to_be_visible()
    table = page.get_by_role("table", name="Items past or near the end of support")
    row = table.get_by_role("row", name=re.compile(r"demo-srv-db-01"))
    expect(row).to_contain_text("Ended")
    expect(row).to_contain_text("Demo Hardware DS-640")
