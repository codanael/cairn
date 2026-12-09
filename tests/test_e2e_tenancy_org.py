"""End-to-end UI tests of the owner organization of a CI (tenancy, step 1, ADR 0017).

Same harness as tests/test_e2e_ui.py, as tests/test_e2e_edit.py uses it: this file gets its own database (with the
demo estate, whose CIs belong to Demo Infrastructure and to the business units Demo Commerce, Demo Finance and Demo
Health), server and browser. Items written here start with `e2e-tenancy`. `ci/e2e` runs this file.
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


def _org(url: str, external_id: str) -> str:
    return str(_scalar(url, "select id from party.party where external_id = %s", external_id))


def test_e2e_create_an_item_in_an_organization(page: Page, demo_database: str) -> None:
    health = _org(demo_database, "demo-org-health")
    page.goto("/ui/cis/new")
    expect(page.get_by_role("heading", level=1, name="New configuration item")).to_be_visible()
    vm_label = str(_scalar(demo_database, "select label from cmdb.ci_class where code = 'virtual_machine'"))
    page.get_by_label("Class").select_option(label=vm_label)
    page.get_by_label("Name", exact=True).fill("e2e-tenancy-vm")
    owner = page.get_by_label("Organization")
    expect(owner).to_have_value("")  # the default organization, until someone chooses
    owner.select_option(health)
    page.get_by_label("Reason").fill("e2e tenancy: new item of a business unit")
    page.get_by_role("button", name="Create").click()

    expect(page.get_by_role("heading", level=1, name="e2e-tenancy-vm", exact=True)).to_be_visible()
    expect(page.get_by_role("term").filter(has_text=re.compile(r"^\s*Organization\s*$"))).to_be_visible()
    expect(page.get_by_role("link", name="Demo Health", exact=True)).to_have_attribute(
        "href", f"/ui/organizations/{health}"
    )
    owner_id = _scalar(demo_database, "select org_id::text from cmdb.ci where name = 'e2e-tenancy-vm'")
    assert owner_id == health


def test_e2e_filter_the_list_by_organization(page: Page, demo_database: str) -> None:
    it = _org(demo_database, "demo-org-it")
    finance = _org(demo_database, "demo-org-finance")
    page.goto("/ui/")
    table = page.get_by_role("table", name="Configuration items")
    expect(table.get_by_role("columnheader", name="Organization")).to_be_visible()

    page.get_by_role("combobox", name=re.compile(r"^Organization")).select_option(finance)
    expect(page).to_have_url(re.compile(rf"organization={finance}"))
    expect(table.get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()
    expect(table.get_by_role("link", name="demo-app-portal", exact=True)).to_have_count(0)
    expect(table.get_by_role("row", name=re.compile(r"demo-app-billing .*Demo Finance"))).to_have_count(1)

    # Demo IT owns nothing itself: its shared infrastructure belongs to its sub-organization Demo Infrastructure.
    page.get_by_role("combobox", name=re.compile(r"^Organization")).select_option(it)
    expect(page.get_by_label("Include sub-organizations")).to_be_checked()
    expect(table.get_by_role("link", name="demo-esx-01", exact=True)).to_be_visible()
    expect(table.get_by_role("link", name="demo-app-billing", exact=True)).to_have_count(0)
    page.get_by_label("Include sub-organizations").uncheck()
    expect(page).to_have_url(re.compile(r"sub=no"))
    expect(page.get_by_text("No configuration items match.")).to_be_visible()
