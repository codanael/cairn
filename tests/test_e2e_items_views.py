"""End-to-end UI tests of the views of the item list (UX plan step U9).

The item list has a view picker ("View: …"): "All items", "My items" (with sign-in on), "Changed this week", then the
saved searches the person starred and those shared with them. A view is in the address (`?view=mine`,
`?view=saved:<code>`), and the filters of the list narrow it. A bare address opens the default view of the
profile: "My items" for an editor, "Changed this week" for data care, "All items" for the others. An address with a
key of the list (`q`, `in`, `class`, …) opens as it did before. The actions after "New configuration item" are in
"More", which works from the keyboard. "Search in" is folded under "Search options".

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). The data is written in SQL on the
demo database; every item it writes has a name that starts with `e2e-iv`.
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
from psycopg.types.json import Jsonb

import test_e2e_sign_in
from test_e2e_sign_in import USERS, User, open_item_list, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

NEW_USERS = {
    "iv-eda": User("sub-iv-eda", "iv-eda", "Eda Views", ("product-owner",)),
    "iv-imo": User("sub-iv-imo", "iv-imo", "Imo Views", ("importer",)),
    "iv-rita": User("sub-iv-rita", "iv-rita", "Rita Views", ("risk-manager",)),
}
SAVED = "e2e-iv-servers"


@pytest.fixture(scope="module", autouse=True)
def users() -> Iterator[None]:
    USERS.update(NEW_USERS)
    try:
        yield
    finally:
        for name in NEW_USERS:
            del USERS[name]


@pytest.fixture(scope="module")
def estate(demo_database: str) -> None:
    """Eda (a person of Cairn) owns e2e-iv-mine; nobody owns e2e-iv-other. A search of servers is shared with
    everyone."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e items views')")
        conn.execute(
            b"insert into party.party (kind, name, keycloak_subject) values ('person', 'Eda Views', 'sub-iv-eda')"
        )
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) "
            b"select k.id, v.name, 'active', (select c.org_id from cmdb.ci c where c.name = 'demo-app-billing') "
            b"from (values ('e2e-iv-mine'), ('e2e-iv-other')) v(name) join cmdb.ci_class k on k.code = 'application'"
        )
        conn.execute(
            b"insert into party.ci_contact (ci_id, party_id, role) "
            b"select c.id, p.id, 'owner' from cmdb.ci c, party.party p "
            b"where c.name = 'e2e-iv-mine' and p.keycloak_subject = 'sub-iv-eda'"
        )
        conn.execute(
            b"insert into reporting.saved_query (code, name, query, owner, owner_name, visibility, updated_by) "
            b"values (%s, 'E2E all servers', %s, 'sub-someone', 'someone', 'everyone', 'e2e')",
            (SAVED, Jsonb({"v": 1, "class": "server"})),
        )


def _go(page: Page, address: str) -> None:
    """Open an address of the app without a page load (a page load signs in again and lands on Home)."""
    page.evaluate(
        "(a) => { history.pushState(null, '', new URL(a, document.baseURI));"
        " dispatchEvent(new PopStateEvent('popstate')); }",
        address,
    )
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()


def _list(page: Page) -> None:
    expect(page.get_by_text(re.compile(r"Showing 1–\d+ of \d+|No configuration items match"))).to_be_visible()


def _pick(page: Page, current: str, view: str) -> None:
    page.get_by_role("button", name=f"View: {current}").click()
    page.get_by_role("menuitem", name=view, exact=True).click()
    expect(page.get_by_role("button", name=f"View: {view}")).to_be_visible()


def test_e2e_an_editor_opens_my_items_first(page: Page, base_url: str, estate: None) -> None:
    sign_in_as(page, base_url, "iv-eda")
    open_item_list(page, view=None)
    expect(page).to_have_url(re.compile(r"/ui/\?view=mine$"))
    expect(page.get_by_role("button", name="View: My items")).to_be_visible()
    expect(page.get_by_role("link", name="e2e-iv-mine", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="e2e-iv-other", exact=True)).to_have_count(0)
    expect(page.get_by_role("link", name="demo-app-billing", exact=True)).to_have_count(0)
    expect(page.get_by_text("Showing 1–1 of 1")).to_be_visible()


def test_e2e_views_change_the_address_and_keep_the_filters(page: Page, base_url: str, estate: None) -> None:
    sign_in_as(page, base_url, "iv-eda")
    open_item_list(page, view=None)
    _pick(page, "My items", "All items")
    expect(page).to_have_url(re.compile(r"[?&]view=all"))
    expect(page.get_by_role("link", name="e2e-iv-other", exact=True)).to_be_visible()
    _pick(page, "All items", "Changed this week")
    expect(page).to_have_url(re.compile(r"[?&]view=changed"))
    expect(page.get_by_role("link", name="e2e-iv-mine", exact=True)).to_be_visible()  # written today
    # The search shared with everyone is a view; its items are servers only.
    _pick(page, "Changed this week", "E2E all servers")
    expect(page).to_have_url(re.compile(rf"[?&]view=saved:{SAVED}"))
    expect(page.get_by_role("link", name="demo-esx-01", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-app-billing", exact=True)).to_have_count(0)
    expect(page.get_by_role("link", name="Open the saved search")).to_have_attribute(
        "href", f"/ui/saved-searches/{SAVED}"
    )
    # The words of the list narrow the view; the view stays in the address.
    page.get_by_label("Name", exact=True).fill("esx-02")
    expect(page).to_have_url(re.compile(r"[?&]q=esx-02"))
    expect(page).to_have_url(re.compile(rf"[?&]view=saved:{SAVED}"))
    expect(page.get_by_role("link", name="demo-esx-02", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-esx-01", exact=True)).to_have_count(0)
    # Back goes to the view before.
    page.go_back()
    page.go_back()
    expect(page.get_by_role("button", name="View: Changed this week")).to_be_visible()


def test_e2e_old_addresses_still_work(page: Page, base_url: str, estate: None) -> None:
    sign_in_as(page, base_url, "iv-eda")
    open_item_list(page, view=None)
    # A key of the list: no default view, the list of before.
    _go(page, "?class=server")
    expect(page).to_have_url(re.compile(r"/ui/\?class=server$"))
    expect(page.get_by_role("button", name="View: All items")).to_be_visible()
    expect(page.get_by_role("link", name="demo-esx-01", exact=True)).to_be_visible()
    # `in=everywhere`: "Search options" is open, as the choice is set.
    _go(page, "?q=postgresql&in=everywhere")
    expect(page.get_by_label("Search in")).to_be_visible()
    expect(page.get_by_label("Search in")).to_have_value("everywhere")
    expect(page.get_by_role("link", name="demo-db-crm", exact=True)).to_be_visible()
    # The old "Search in" choice is still there, folded, when no choice is set.
    _go(page, "?q=demo-esx")
    expect(page.get_by_label("Search in")).to_be_hidden()
    page.get_by_text("Search options").click()
    page.get_by_label("Search in").select_option(label="Everywhere")
    expect(page).to_have_url(re.compile(r"[?&]in=everywhere"))
    expect(page).not_to_have_url(re.compile(r"[?&]view="))


@pytest.mark.parametrize(
    ("user", "view", "address"),
    [("iv-imo", "Changed this week", r"/ui/\?view=changed$"), ("iv-rita", "All items", r"/ui/$")],
)
def test_e2e_each_profile_has_its_default_view(
    page: Page, base_url: str, estate: None, user: str, view: str, address: str
) -> None:
    sign_in_as(page, base_url, user)
    open_item_list(page, view=None)
    expect(page.get_by_role("button", name=f"View: {view}")).to_be_visible()
    expect(page).to_have_url(re.compile(address))
    _list(page)


def test_e2e_more_works_from_the_keyboard(page: Page, base_url: str, estate: None) -> None:
    sign_in_as(page, base_url, "iv-eda")
    open_item_list(page, view=None)
    more = page.get_by_role("button", name="More", exact=True)
    # Changed for UX plan step U16: one entry "Import" (its first step asks what the file is), then "Deleted items".
    expect(page.get_by_role("menuitem", name="Import", exact=True)).to_have_count(0)  # folded
    more.focus()
    page.keyboard.press("Enter")
    expect(more).to_have_attribute("aria-expanded", "true")
    expect(page.get_by_role("menuitem", name="Import", exact=True)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("menuitem", name="Deleted items")).to_be_focused()
    page.keyboard.press("Escape")
    expect(more).to_be_focused()
    expect(more).to_have_attribute("aria-expanded", "false")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1, name="Import", exact=True)).to_be_visible()


def test_e2e_the_view_picker_works_from_the_keyboard_and_a_reader_has_no_more(
    page: Page, base_url: str, estate: None
) -> None:
    sign_in_as(page, base_url, "iv-rita")
    open_item_list(page, view=None)
    expect(page.get_by_role("button", name="More", exact=True)).to_have_count(0)
    picker = page.get_by_role("button", name="View: All items")
    picker.focus()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("menuitem", name="All items")).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("menuitem", name="My items")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(r"[?&]view=mine"))
    expect(page.get_by_role("button", name="View: My items")).to_be_visible()
    # Rita is no person of Cairn: "My items" finds nothing for her.
    expect(page.get_by_text("No configuration items match.")).to_be_visible()
