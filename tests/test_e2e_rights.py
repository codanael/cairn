"""End-to-end UI tests of rights per role, class and action (roadmap 1.3).

The harness of tests/test_e2e_sign_in.py (the app in oidc mode, a stub issuer on a second origin as a real Keycloak
is, a browser that may only reach these two origins), with one more test user: `ada`, an administrator. `ci/e2e` runs
this file.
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
from test_e2e_sign_in import USERS, User, open_item_list, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url


@pytest.fixture(scope="module", autouse=True)
def admin_user() -> Iterator[None]:
    """`ada`, an administrator, for the stub issuer of this module only."""
    USERS["ada"] = User("sub-ada", "ada", "Ada Admin", ("admin",))
    try:
        yield
    finally:
        del USERS["ada"]


def _write(url: str, sql: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('e2e setup')")
        conn.execute(sql.encode())


@pytest.fixture
def product_owners_change_no_hosts(demo_database: str) -> Iterator[None]:
    """Product owners may not change hosts (servers and VMs), whatever the order of the tests."""
    _write(
        demo_database,
        "insert into rights.class_right (role, class_id, action, allowed) "
        "select 'product-owner', id, 'update', false from cmdb.ci_class where code = 'host' "
        "on conflict (role, class_id, action) do update set allowed = false",
    )
    yield
    _write(
        demo_database,
        "delete from rights.class_right where role = 'product-owner' and action = 'update' "
        "and class_id = (select id from cmdb.ci_class where code = 'host')",
    )


def test_e2e_a_product_owner_edits_an_application_but_not_a_server(
    page: Page, base_url: str, product_owners_change_no_hosts: None
) -> None:
    sign_in_as(page, base_url, "ana")
    open_item_list(page)  # (UX plan U5: sign-in lands on Home)
    expect(page.get_by_role("banner")).to_contain_text("Ana Example")
    page.get_by_role("link", name="demo-srv-db-01", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="demo-srv-db-01")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="History")).to_be_visible()
    expect(page.get_by_role("link", name="Edit", exact=True)).to_have_count(0)
    # Changed for UX plan U11: Delete is in the closed "More" menu now, so a check of the button tests nothing.
    # Open the menu (its other items are there) and check that Delete is not offered.
    page.get_by_role("button", name="More", exact=True).click()
    expect(page.get_by_role("menuitem", name="See at a date")).to_be_visible()
    expect(page.get_by_role("menuitem", name="Delete")).to_have_count(0)
    page.keyboard.press("Escape")
    # Typing the address of the edit form leads back to the item page.
    item_url = page.url
    page.goto(f"{item_url}/edit")
    expect(page).to_have_url(item_url)
    expect(page.get_by_role("heading", level=1, name="demo-srv-db-01")).to_be_visible()

    page.get_by_role("link", name="All configuration items").click()
    # Changed for UX plan U9: the list opens "My items" for an editor; this test needs every item.
    page.get_by_role("button", name="View: My items").click()
    page.get_by_role("menuitem", name="All items").click()
    page.get_by_role("link", name="demo-app-portal", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="demo-app-portal", exact=True)).to_be_visible()
    page.get_by_role("link", name="Edit", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Edit demo-app-portal")).to_be_visible()
    page.get_by_label("Name", exact=True).fill("demo-app-portal-renamed")
    page.get_by_label("Reason").fill("e2e rights: product owner")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("heading", level=1, name="demo-app-portal-renamed", exact=True)).to_be_visible()
    # Changed for UX plan U11: the action is in "More" now (idea 5), with the same name.
    page.get_by_role("button", name="More", exact=True).click()
    expect(page.get_by_role("menuitem", name="Delete")).to_be_visible()


def test_e2e_a_risk_manager_sees_no_edit_buttons(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "rita")
    open_item_list(page)  # (UX plan U5: sign-in lands on Home)
    expect(page.get_by_role("banner")).to_contain_text("Rita Reader")
    expect(page.get_by_role("link", name="New configuration item")).to_have_count(0)
    page.get_by_role("link", name="demo-app-billing", exact=True).click()
    expect(page.get_by_role("heading", level=2, name="History")).to_be_visible()
    expect(page.get_by_role("link", name="Edit", exact=True)).to_have_count(0)
    # Changed for UX plan U11: Delete is in the closed "More" menu now, so a check of the button tests nothing.
    # Open the menu (its other items are there) and check that Delete is not offered.
    page.get_by_role("button", name="More", exact=True).click()
    expect(page.get_by_role("menuitem", name="See at a date")).to_be_visible()
    expect(page.get_by_role("menuitem", name="Delete")).to_have_count(0)
    page.keyboard.press("Escape")
    # "All pages" first: a link outside the profile (UX plan U2: short navigation per role).
    page.get_by_role("navigation", name="Main").get_by_role("switch", name="All pages").click()
    page.get_by_role("link", name="Rights").click()
    expect(page.get_by_role("heading", level=1, name="Rights")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="Product owner")).to_be_visible()
    expect(page.get_by_role("combobox")).to_have_count(0)
    expect(page.get_by_role("button", name="Save the rights")).to_have_count(0)


def test_e2e_an_admin_edits_the_matrix(page: Page, base_url: str, demo_database: str) -> None:
    sign_in_as(page, base_url, "ada")
    expect(page.get_by_role("banner")).to_contain_text("Ada Admin")
    # (UX plan U3: set-up pages in the Administration area)
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Administration", exact=True).click()
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Rights by role").click()
    # (UX plan U17: the classes are folded to the top level; Server is under Host)
    page.get_by_role("button", name="Classes under Host, Importer").click()
    cell = page.get_by_label("Importer, Server, Delete")
    expect(cell).to_have_value("")
    expect(cell).to_contain_text("Inherited: no")
    cell.select_option("yes")
    page.get_by_label("Reason").fill("e2e rights: admin")
    page.get_by_role("button", name="Save the rights").click()
    expect(page.get_by_role("status").filter(has_text="The rights are saved.")).to_be_visible()
    changes = page.get_by_role("table", name="Recent changes of rights, newest first")
    expect(changes).to_contain_text("e2e rights: admin")
    expect(changes.get_by_role("cell", name="ada", exact=True)).to_be_visible()
    expect(changes.get_by_role("cell", name=re.compile(r"Inherited → Yes"))).to_be_visible()
    with psycopg.connect(demo_database) as conn:
        row = conn.execute(
            b"select h.new_allowed, cs.actor, cs.origin from rights.class_right_history h "
            b"join cmdb.change_set cs on cs.id = h.change_set_id where cs.reason = 'e2e rights: admin'"
        ).fetchone()
    assert row == (True, "ada", "ui")
