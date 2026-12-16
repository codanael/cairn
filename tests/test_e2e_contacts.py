"""End-to-end UI tests of contacts and business criticality (roadmap 2.3).

Same harness as tests/test_e2e_ui.py (sign-in off, the demo estate); the module-scoped fixtures give this file its own
database. The demo data gives criticality to the business services and applications, and contacts to some items.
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


def _id(url: str, sql: str, *params: object) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return str(row[0])


def _ci(url: str, name: str) -> str:
    return _id(url, "select id from cmdb.ci where name = %s and deleted_at is null", name)


def _fact(page: Page, term: str) -> str:
    """The text of the definition that follows a term of the facts list."""
    return (
        page.locator("dl.facts dt", has_text=re.compile(rf"^\s*{term}\s*$"))
        .locator("xpath=following-sibling::dd[1]")
        .inner_text()
    )


def test_e2e_an_item_shows_its_contacts_and_its_criticality(page: Page, demo_database: str) -> None:
    page.goto(f"/ui/cis/{_ci(demo_database, 'demo-app-billing')}")
    expect(page.get_by_role("heading", level=1, name="demo-app-billing")).to_be_visible()
    contacts = page.locator("app-ci-contacts")
    expect(contacts.get_by_role("heading", level=2, name="Contacts")).to_be_visible()
    expect(contacts.get_by_role("row", name=re.compile(r"Owner\s+Cleo Placeholder"))).to_be_visible()
    expect(contacts.get_by_role("row", name=re.compile(r"Support team\s+Demo Billing team"))).to_be_visible()
    expect(contacts.get_by_role("link", name="Cleo Placeholder")).to_have_attribute("href", re.compile(r"/ui/people/"))
    assert _fact(page, "Criticality").strip() == "High"
    expect(page.locator("dl.facts").get_by_role("link", name="demo-svc-invoicing")).to_be_visible()
    assert _fact(page, "Effective criticality").startswith("Critical")


def test_e2e_add_and_remove_a_contact(page: Page, demo_database: str) -> None:
    page.goto(f"/ui/cis/{_ci(demo_database, 'demo-app-crm')}")
    contacts = page.locator("app-ci-contacts")
    expect(contacts.get_by_text("No contacts are recorded.")).to_be_visible()
    # Changed for UX plan U12: the form stays closed until its button is clicked.
    contacts.get_by_role("button", name="Add a contact").click()
    contacts.get_by_label("Role").select_option(label="Technical owner")
    contacts.get_by_label("Find a person or a team by name").fill("Dan Test")
    contacts.get_by_role("radio", name=re.compile("Dan Testcase")).check()
    contacts.get_by_label("Reason").fill("e2e contact")
    contacts.get_by_role("button", name="Add contact").click()
    expect(contacts.get_by_role("row", name=re.compile(r"Technical owner\s+Dan Testcase"))).to_be_visible()
    history = page.locator("table").last
    expect(
        history.get_by_role("row", name=re.compile("Contact added.*Dan Testcase.*e2e contact", re.S))
    ).to_be_visible()

    contacts.get_by_role("button", name="Remove Technical owner Dan Testcase").click()
    expect(contacts.get_by_role("heading", name="Remove Dan Testcase as technical owner?")).to_be_visible()
    contacts.locator("form.confirm").get_by_role("button", name="Remove").click()
    expect(contacts.get_by_text("No contacts are recorded.")).to_be_visible()
    expect(page.locator("table").last.get_by_text("Contact removed")).to_be_visible()


def test_e2e_people_and_teams_show_their_owned_items(page: Page, demo_database: str) -> None:
    person = _id(demo_database, "select id from party.party where external_id = 'demo-person-cleo.placeholder'")
    page.goto(f"/ui/people/{person}")
    owned = page.locator("app-party-contacts")
    expect(owned.get_by_role("heading", level=2, name="Owned items")).to_be_visible()
    expect(owned.get_by_role("row", name=re.compile(r"demo-app-billing.*Owner", re.S))).to_be_visible()
    # Cleo leads the billing team, which supports the same application.
    expect(
        owned.get_by_role("row", name=re.compile(r"demo-app-billing.*Support team.*through Demo Billing team", re.S))
    ).to_be_visible()

    team = _id(demo_database, "select id from party.party where external_id = 'demo-team-linux'")
    page.goto(f"/ui/teams/{team}")
    owned = page.locator("app-party-contacts")
    expect(owned.get_by_role("link", name="demo-esx-01")).to_be_visible()
    owned.get_by_role("link", name="demo-esx-02").click()
    expect(page.get_by_role("heading", level=1, name="demo-esx-02")).to_be_visible()


def test_e2e_set_the_criticality_and_filter_the_list(page: Page, demo_database: str) -> None:
    page.goto(f"/ui/cis/{_ci(demo_database, 'demo-db-crm')}")
    page.get_by_role("link", name="Edit", exact=True).click()
    page.get_by_label("Business criticality").select_option(label="Medium")
    page.get_by_label("Reason").fill("e2e criticality")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("heading", level=1, name="demo-db-crm")).to_be_visible()
    expect(page.locator("dl.facts").first).to_contain_text("Medium")
    expect(page.locator("table").last).to_contain_text("criticality: — → medium")

    page.goto("/ui/")
    page.get_by_label("Criticality").select_option(label="Critical")
    expect(page).to_have_url(re.compile(r"criticality=critical"))
    table = page.locator("table")
    expect(table.get_by_role("link", name="demo-svc-invoicing", exact=True)).to_be_visible()
    expect(table.get_by_role("link", name="demo-app-billing", exact=True)).to_have_count(0)
    expect(table.get_by_role("columnheader", name="Criticality")).to_be_visible()
