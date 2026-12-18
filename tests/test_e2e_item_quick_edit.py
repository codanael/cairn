"""End-to-end UI tests of the quick edit and the closed forms of the item page (UX plan step U12).

The key facts of the item page have a pencil button for the owner, the support team, the criticality and the
lifecycle. It opens a side panel with the one field and the reason of the change, saved with the same API calls as
the full form and the contacts. The pill "No owner" opens the panel of the owner. The forms "Add a contact" and
"Add a relationship" stay closed behind their button. "Where does this value come from" is on the attributes that a
source feeds.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in): Ana is a product owner who may
change the items of the organization of demo-app-billing, Rita only reads. The data is written in SQL on the demo
database; every item it writes has a name that starts with `e2e-qe`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import re
from collections.abc import Iterator

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_sign_in
from test_e2e_sign_in import sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

TABS = "Views of this item"


def _id(url: str, name: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select id from cmdb.ci where name = %s and deleted_at is null", (name,)).fetchone()
    assert row is not None
    return str(row[0])


def _write(url: str, sql: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('e2e setup')")
        conn.execute(sql.encode())


@pytest.fixture(scope="module")
def estate(demo_database: str) -> dict[str, str]:
    """In the organization of demo-app-billing: e2e-qe-app, an application with no contact; e2e-qe-vm, a virtual
    machine whose CPU count the source E2E QE vCenter gives."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e quick edit')")
        org = conn.execute(b"select org_id from cmdb.ci where name = 'demo-app-billing'").fetchone()
        assert org is not None
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) "
            b"select k.id, 'e2e-qe-app', 'active', %s from cmdb.ci_class k where k.code = 'application'",
            (org[0],),
        )
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id, attrs) "
            b"select k.id, 'e2e-qe-vm', 'active', %s, '{\"cpu_count\": 16, \"os_family\": \"linux\"}'::jsonb "
            b"from cmdb.ci_class k where k.code = 'virtual_machine'",
            (org[0],),
        )
        conn.execute(
            b"insert into recon.source (code, label, kind, org_id) values ('e2e-qe-vc', 'E2E QE vCenter', 'push', %s)",
            (org[0],),
        )
        conn.execute(
            b"insert into recon.ci_attr_claim (ci_id, attr, source_id, value, observed_at) "
            b"select c.id, 'attr:cpu_count', s.id, '16', now() from cmdb.ci c, recon.source s "
            b"where c.name = 'e2e-qe-vm' and s.code = 'e2e-qe-vc'"
        )
    return {"app": _id(demo_database, "e2e-qe-app"), "vm": _id(demo_database, "e2e-qe-vm")}


@pytest.fixture
def product_owners_change_no_applications(demo_database: str) -> Iterator[None]:
    """Product owners get back the right to change applications that the test takes away (migration 0011)."""
    yield
    _write(
        demo_database,
        "update rights.class_right set allowed = true where role = 'product-owner' and action = 'update' "
        "and class_id = (select id from cmdb.ci_class where code = 'application')",
    )


def _open(page: Page, base_url: str, user: str, address: str, name: str) -> None:
    sign_in_as(page, base_url, user)
    page.goto(address)
    expect(page.get_by_role("heading", level=1, name=name)).to_be_visible()


def _history(page: Page) -> None:
    page.get_by_role("navigation", name=TABS).get_by_role("link", name="Activity").click()
    expect(page.get_by_role("heading", level=2, name="History")).to_be_visible()


def test_e2e_quick_edit_of_the_criticality_with_a_reason(page: Page, base_url: str, estate: dict[str, str]) -> None:
    _open(page, base_url, "ana", f"/ui/cis/{estate['app']}", "e2e-qe-app")
    facts = page.get_by_role("complementary", name="Key facts")
    expect(facts.locator("#fact-criticality")).to_have_text(re.compile(r"^\s*Not set\s*$"))
    change = facts.get_by_role("button", name="Change the criticality")
    change.click()
    panel = page.get_by_role("dialog", name="Change the criticality")
    expect(panel).to_be_visible()
    expect(panel).to_have_accessible_description("e2e-qe-app")
    panel.get_by_label("Criticality", exact=True).select_option(label="High")
    panel.get_by_label("Reason").fill("e2e quick criticality")
    panel.get_by_role("button", name="Save").click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    # The page shows the new value, and the focus is back on the button that opened the panel.
    expect(facts.locator("#fact-criticality")).to_contain_text("High")
    expect(change).to_be_focused()
    _history(page)
    history = page.get_by_role("table", name="History of this item, newest first")
    expect(
        history.get_by_role("row", name=re.compile(r"criticality.*High.*e2e quick criticality", re.S | re.I))
    ).to_be_visible()


def test_e2e_the_pill_no_owner_opens_the_quick_edit_of_the_owner(
    page: Page, base_url: str, estate: dict[str, str]
) -> None:
    _open(page, base_url, "ana", f"/ui/cis/{estate['app']}", "e2e-qe-app")
    page.get_by_role("button", name="No owner").click()
    panel = page.get_by_role("dialog", name="Change the owner")
    expect(panel).to_be_visible()
    expect(panel.locator("#quick-now")).to_contain_text("Not set")
    panel.get_by_label("Find a person or a team by name").fill("Cleo")
    panel.get_by_role("radio", name=re.compile("Cleo Placeholder")).check()
    panel.get_by_label("Reason").fill("e2e quick owner")
    panel.get_by_role("button", name="Save").click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.locator("#fact-owner")).to_contain_text("Cleo Placeholder")
    expect(page.locator("#pill-owner")).to_have_count(0)
    # The pill that opened the panel is gone: the focus is on "Change the owner", not lost on the page.
    expect(page.locator("#quick-owner")).to_be_focused()
    expect(
        page.locator("app-ci-contacts").get_by_role("row", name=re.compile(r"Owner\s+Cleo Placeholder"))
    ).to_be_visible()
    _history(page)
    history = page.get_by_role("table", name="History of this item, newest first")
    expect(
        history.get_by_role("row", name=re.compile("Contact added.*Cleo Placeholder.*e2e quick owner", re.S))
    ).to_be_visible()


def test_e2e_add_forms_open_on_their_button_and_close_after_save_or_cancel(
    page: Page, base_url: str, estate: dict[str, str]
) -> None:
    _open(page, base_url, "ana", f"/ui/cis/{estate['app']}", "e2e-qe-app")
    contacts = page.locator("app-ci-contacts")
    add = contacts.get_by_role("button", name="Add a contact")
    expect(add).to_be_visible()
    expect(contacts.get_by_role("form")).to_have_count(0)
    # Cancel: the form goes away and the focus is back on the button.
    add.click()
    expect(contacts.get_by_label("Role")).to_be_focused()
    contacts.get_by_role("button", name="Cancel").click()
    expect(contacts.get_by_role("form")).to_have_count(0)
    expect(add).to_be_focused()
    # Save: the same.
    add.click()
    contacts.get_by_label("Role").select_option(label="Support team")
    contacts.get_by_label("Find a person or a team by name").fill("Demo Billing")
    contacts.get_by_role("radio", name=re.compile("Demo Billing team")).check()
    contacts.get_by_role("button", name="Add contact").click()
    expect(contacts.get_by_role("row", name=re.compile(r"Support team\s+Demo Billing team"))).to_be_visible()
    expect(contacts.get_by_role("form")).to_have_count(0)
    expect(add).to_be_focused()

    page.get_by_role("navigation", name=TABS).get_by_role("link", name=re.compile(r"^Relations")).click()
    section = page.locator("#relationships")
    link = section.get_by_role("button", name="Add a relationship", exact=True)
    expect(section.get_by_role("form")).to_have_count(0)
    link.click()
    form = section.get_by_role("form", name="Add a relationship")
    expect(form.get_by_label("Relationship", exact=True)).to_be_focused()
    form.get_by_role("button", name="Cancel").click()
    expect(section.get_by_role("form")).to_have_count(0)
    expect(link).to_be_focused()


def test_e2e_a_refused_quick_edit_shows_the_message_of_the_server(
    page: Page,
    base_url: str,
    demo_database: str,
    estate: dict[str, str],
    product_owners_change_no_applications: None,
) -> None:
    _open(page, base_url, "ana", f"/ui/cis/{estate['app']}", "e2e-qe-app")
    page.get_by_role("button", name="Change the criticality").click()
    panel = page.get_by_role("dialog", name="Change the criticality")
    expect(panel.get_by_label("Criticality", exact=True)).to_be_visible()
    # The right is taken away while the panel is open: the server refuses and says why.
    _write(
        demo_database,
        "update rights.class_right set allowed = false where role = 'product-owner' and action = 'update' "
        "and class_id = (select id from cmdb.ci_class where code = 'application')",
    )
    panel.get_by_label("Criticality", exact=True).select_option(label="Low")
    panel.get_by_role("button", name="Save").click()
    expect(panel.get_by_role("alert")).to_contain_text(
        "The criticality could not be saved: your roles do not allow changing items of class Application"
    )
    expect(panel).to_be_visible()
    panel.get_by_role("button", name="Cancel").click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.locator("#fact-criticality")).to_contain_text("High")


def test_e2e_a_reader_has_no_quick_edit_and_no_add_form(page: Page, base_url: str, estate: dict[str, str]) -> None:
    _open(page, base_url, "rita", f"/ui/cis/{estate['app']}?tab=all", "e2e-qe-app")
    facts = page.get_by_role("complementary", name="Key facts")
    expect(facts.locator("#fact-owner")).to_contain_text("Cleo Placeholder")
    expect(page.get_by_role("heading", level=2, name="Contacts")).to_be_visible()
    expect(page.locator("[id^=quick-]")).to_have_count(0)
    # A reader may add a note (ADR 0067), and nothing else.
    expect(page.get_by_role("button", name=re.compile(r"^(Change the|Add a(?! note$))"))).to_have_count(0)


def test_e2e_where_a_value_comes_from_on_a_field_a_source_feeds(
    page: Page, base_url: str, estate: dict[str, str]
) -> None:
    _open(page, base_url, "ana", f"/ui/cis/{estate['vm']}", "e2e-qe-vm")
    attributes = page.locator("#attributes")
    origin = attributes.get_by_role("button", name=re.compile(r"^Where does the value of CPU"))
    expect(origin).to_be_visible()
    # An attribute only ever set by hand has nothing to explain.
    expect(attributes.get_by_role("button", name=re.compile(r"^Where does the value of"))).to_have_count(1)
    origin.click()
    panel = page.get_by_role("dialog", name=re.compile("CPU"))
    expect(panel).to_have_accessible_description("Where this value comes from")
    expect(panel).to_contain_text("E2E QE vCenter")
    expect(panel).to_contain_text("On the item: 16")
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(origin).to_be_focused()
