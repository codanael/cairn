"""End-to-end UI tests of the ticket links (phase 7 step 3, ADR 0069).

An administrator adds the ticket tool Jira on the page "Ticket tools" (Administration area): a template without
`{ref}` is refused with the reason, the saved tool shows an example link. A writer links an item to `OPS-12` in the
block "Tickets" of "Files and links" (tab Activity): a reference with a path is refused by the form of the references,
the saved one is a link to the ticket. The ticket of a change in the history of the item is a link to the default
tool. A reader (risk manager) sees the links but no "Add a ticket link" nor "Remove". A removed ticket link goes from
the list. The browser never opens the ticket tool: the tests read the addresses only.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). The data is written in SQL on the
demo database; the item it writes is named `e2e-ct-app`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

from collections.abc import Iterator

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_sign_in
from test_e2e_sign_in import USERS, User, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

# The item and the tool are shared by the tests of this file, in order.
pytestmark = pytest.mark.xdist_group("e2e_collab_tickets")

JIRA_URL = "https://jira.example/browse/"


@pytest.fixture(scope="module", autouse=True)
def administrator() -> Iterator[None]:
    """`ct-ada`, an administrator, for the stub issuer of this module only."""
    USERS["ct-ada"] = User("sub-ct-ada", "ct-ada", "Ada Admin", ("admin",))
    try:
        yield
    finally:
        del USERS["ct-ada"]


@pytest.fixture(scope="module")
def item(demo_database: str) -> str:
    """e2e-ct-app: an application in the organization of demo-app-billing, where Ana may write. It is added in a
    change with the ticket OPS-77, so its history has a ticket."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e collab tickets', 'Item for an e2e test', null, 'OPS-77')")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) "
            b"select k.id, 'e2e-ct-app', 'active', (select c.org_id from cmdb.ci c where c.name = 'demo-app-billing') "
            b"from cmdb.ci_class k where k.code = 'application' returning id"
        ).fetchone()
    assert row is not None
    return str(row[0])


def _open(page: Page, base_url: str, user: str, item: str) -> None:
    sign_in_as(page, base_url, user)
    page.goto(f"/ui/cis/{item}?tab=activity")
    expect(page.get_by_role("heading", level=1, name="e2e-ct-app")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="Files and links")).to_be_visible()
    expect(page.get_by_role("heading", level=3, name="Tickets", exact=True)).to_be_visible()


def test_e2e_an_administrator_adds_a_ticket_tool(page: Page, base_url: str, item: str) -> None:
    sign_in_as(page, base_url, "ct-ada")
    page.goto("/ui/ticket-tools")
    expect(page.get_by_role("heading", level=1, name="Ticket tools")).to_be_visible()
    expect(page).to_have_title("Ticket tools · Cairn")
    expect(page.locator("#tools-none")).to_have_text("No ticket tool is set up.")

    page.get_by_role("button", name="Add a ticket tool").click()
    expect(page.get_by_label("Name", exact=True)).to_be_focused()
    page.get_by_label("Name", exact=True).fill("Jira")
    page.get_by_label("Code", exact=True).fill("jira")
    page.get_by_label("Address of a ticket").fill("https://jira.example/browse/")
    page.get_by_role("button", name="Add tool").click()
    expect(page.get_by_role("alert")).to_contain_text("{ref} once")

    page.get_by_label("Address of a ticket").fill(JIRA_URL + "{ref}")
    page.get_by_label("Form of the references").fill("^[A-Z][A-Z0-9]+-[0-9]+$")
    page.get_by_label("The default tool").check()
    page.get_by_label("Reason").fill("our ticket tool")
    page.get_by_role("button", name="Add tool").click()
    expect(page.get_by_role("status")).to_have_text("Jira is added.")
    row = page.get_by_role("table", name="Ticket tools").get_by_role("row").filter(has_text="Jira")
    expect(row).to_contain_text("Default")
    expect(row).to_contain_text(f"OPS-12 gives {JIRA_URL}OPS-12")
    expect(row).to_contain_text("On")
    expect(page.get_by_role("button", name="Add a ticket tool")).to_be_focused()


def test_e2e_a_writer_links_an_item_to_a_ticket(page: Page, base_url: str, item: str) -> None:
    _open(page, base_url, "ana", item)
    expect(page.locator("#tickets-none")).to_have_text("No tickets are linked.")
    # The ticket of the change that added the item links to the default tool.
    history = page.get_by_role("table", name="History of this item, newest first")
    expect(history.get_by_role("link", name="OPS-77", exact=True)).to_have_attribute("href", JIRA_URL + "OPS-77")

    page.get_by_role("button", name="Add a ticket link").click()
    expect(page.get_by_label("Tool", exact=True)).to_be_focused()
    expect(page.get_by_label("Tool", exact=True)).to_have_value("jira")
    page.get_by_label("Reference", exact=True).fill("OPS-12/../x")
    page.get_by_role("button", name="Add ticket link").click()
    expect(page.get_by_role("alert")).to_contain_text("does not have the form of the references of Jira")
    expect(page.locator("#tickets-none")).to_be_visible()

    page.get_by_label("Reference", exact=True).fill("OPS-12")
    page.get_by_label("Label (optional)", exact=True).fill("Disk replaced")
    page.get_by_role("button", name="Add ticket link").click()
    table = page.get_by_role("table", name="Tickets of this item")
    link = table.get_by_role("link", name="Jira OPS-12")
    expect(link).to_have_attribute("href", JIRA_URL + "OPS-12")
    expect(link).to_have_attribute("rel", "noreferrer")
    expect(table).to_contain_text("Disk replaced")
    expect(table.get_by_role("cell", name="ana", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Add a ticket link")).to_be_focused()


def test_e2e_a_reader_sees_the_ticket_but_cannot_add_or_remove(page: Page, base_url: str, item: str) -> None:
    _open(page, base_url, "rita", item)
    table = page.get_by_role("table", name="Tickets of this item")
    expect(table.get_by_role("link", name="Jira OPS-12")).to_have_attribute("href", JIRA_URL + "OPS-12")
    expect(page.get_by_role("button", name="Add a ticket link")).to_have_count(0)
    expect(page.get_by_role("button", name="Remove the link to Jira OPS-12")).to_have_count(0)


def test_e2e_a_removed_ticket_link_goes_from_the_list(page: Page, base_url: str, item: str) -> None:
    _open(page, base_url, "ana", item)
    page.get_by_role("button", name="Remove the link to Jira OPS-12").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("The ticket itself does not change.")
    dialog.get_by_role("button", name="Remove").click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.locator("#tickets-none")).to_have_text("No tickets are linked.")
    expect(page.get_by_role("button", name="Add a ticket link")).to_be_focused()
