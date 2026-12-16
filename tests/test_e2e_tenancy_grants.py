"""End-to-end UI tests of write access per organization (tenancy, step 2, ADR 0017).

The harness of tests/test_e2e_sign_in.py (the app in oidc mode, a stub issuer on a second origin), as
tests/test_e2e_rights.py uses it, with three more users: `una`, a product owner of the unit Demo Finance; `otto`, a
product owner who oversees Demo Finance and Demo Commerce; and `ada`, an administrator. This file gets its own database
with the demo estate; its fixture gives the grants and turns the check on. Items written here start with `e2e-grants`.
`ci/e2e` runs this file.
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

NEW_USERS = {
    "una": User("sub-una", "una", "Una Unit", ("product-owner",)),
    "otto": User("sub-otto", "otto", "Otto Overseer", ("product-owner",)),
    "ada": User("sub-ada", "ada", "Ada Admin", ("admin",)),
}


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


def _org(url: str, external_id: str) -> str:
    return str(_scalar(url, "select id::text from party.party where external_id = %s", external_id))


@pytest.fixture(scope="module", autouse=True)
def grants(demo_database: str) -> Iterator[None]:
    """The people of `una` and `otto`, their grants, and the check turned on, written by a trusted caller."""
    USERS.update(NEW_USERS)
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e setup', 'grants of the e2e users')")
        conn.execute(
            b"insert into party.party (kind, name, keycloak_subject, parent_id) "
            b"select 'person', v.name, v.sub, o.id from (values ('Una Unit', 'sub-una', 'demo-org-finance'), "
            b"('Otto Overseer', 'sub-otto', 'demo-org-group')) as v(name, sub, org) "
            b"join party.party o on o.external_id = v.org"
        )
        conn.execute(
            b"insert into rights.org_grant (party_id, org_id, level) "
            b"select p.id, o.id, v.level from (values ('sub-una', 'demo-org-finance', 'write'), "
            b"('sub-otto', 'demo-org-finance', 'overseer'), ('sub-otto', 'demo-org-commerce', 'overseer')) "
            b"as v(sub, org, level) "
            b"join party.party p on p.keycloak_subject = v.sub join party.party o on o.external_id = v.org"
        )
        conn.execute(b"select rights.set_write_scope_checked(true)")
    try:
        yield
    finally:
        for name in NEW_USERS:
            USERS.pop(name, None)


def test_e2e_a_unit_user_changes_only_the_items_of_their_unit(page: Page, base_url: str, demo_database: str) -> None:
    sign_in_as(page, base_url, "una")
    open_item_list(page)  # (UX plan U5: sign-in lands on Home)
    expect(page.get_by_role("banner")).to_contain_text("Una Unit")
    page.get_by_role("link", name="demo-app-portal", exact=True).click()  # Demo Commerce
    expect(page.get_by_role("heading", level=1, name="demo-app-portal")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="History")).to_be_visible()
    expect(page.get_by_role("link", name="Edit", exact=True)).to_have_count(0)
    # Changed for UX plan U11: Delete is in the closed "More" menu now, so a check of the button tests nothing.
    # Open the menu (its other items are there) and check that Delete is not offered.
    page.get_by_role("button", name="More", exact=True).click()
    expect(page.get_by_role("menuitem", name="See at a date")).to_be_visible()
    expect(page.get_by_role("menuitem", name="Delete")).to_have_count(0)
    page.keyboard.press("Escape")

    page.get_by_role("link", name="All configuration items").click()
    # Changed for UX plan U9: the list opens "My items" for an editor; this test needs every item.
    page.get_by_role("button", name="View: My items").click()
    page.get_by_role("menuitem", name="All items").click()
    page.get_by_role("link", name="demo-app-billing", exact=True).click()  # Demo Finance
    expect(page.get_by_role("heading", level=1, name="demo-app-billing")).to_be_visible()
    expect(page.get_by_role("link", name="Edit", exact=True)).to_be_visible()

    # A new item: the organization is Demo Finance, the only one Una may write.
    finance = _org(demo_database, "demo-org-finance")
    page.goto("/ui/cis/new")
    expect(page.get_by_role("heading", level=1, name="New configuration item")).to_be_visible()
    owner = page.get_by_label("Organization")
    expect(owner).to_have_value(finance)
    expect(owner.locator("option")).to_have_count(2)  # "Choose an organization" and Demo Finance
    label = str(_scalar(demo_database, "select label from cmdb.ci_class where code = 'application'"))
    page.get_by_label("Class").select_option(label=label)
    page.get_by_label("Name", exact=True).fill("e2e-grants-una")
    page.get_by_label("Reason").fill("e2e grants: unit user")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="e2e-grants-una", exact=True)).to_be_visible()
    assert _scalar(demo_database, "select org_id::text from cmdb.ci where name = 'e2e-grants-una'") == finance


def test_e2e_an_overseer_chooses_among_the_units_they_oversee(page: Page, base_url: str, demo_database: str) -> None:
    sign_in_as(page, base_url, "otto")
    open_item_list(page)  # (UX plan U5: sign-in lands on Home)
    expect(page.get_by_role("banner")).to_contain_text("Otto Overseer")
    page.get_by_role("link", name="demo-app-portal", exact=True).click()
    expect(page.get_by_role("link", name="Edit", exact=True)).to_be_visible()

    commerce = _org(demo_database, "demo-org-commerce")
    page.goto("/ui/cis/new")
    label = str(_scalar(demo_database, "select label from cmdb.ci_class where code = 'application'"))
    page.get_by_label("Class").select_option(label=label)
    page.get_by_label("Name", exact=True).fill("e2e-grants-otto")
    page.get_by_label("Reason").fill("e2e grants: overseer")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_text("Choose an organization.")).to_be_visible()
    page.get_by_label("Organization").select_option(commerce)
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="e2e-grants-otto", exact=True)).to_be_visible()
    assert _scalar(demo_database, "select org_id::text from cmdb.ci where name = 'e2e-grants-otto'") == commerce


def test_e2e_an_admin_sees_the_overseers_and_changes_a_grant(page: Page, base_url: str, demo_database: str) -> None:
    sign_in_as(page, base_url, "ada")
    expect(page.get_by_role("banner")).to_contain_text("Ada Admin")
    # (UX plan U3: set-up pages in the Administration area)
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Administration", exact=True).click()
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Access by organization").click()
    expect(page.get_by_role("heading", level=1, name="Access by organization")).to_be_visible()
    expect(page.get_by_text(re.compile(r"^On: people change only the items"))).to_be_visible()
    overseers = page.get_by_role("table", name="Overseers")
    expect(
        overseers.get_by_role("row", name=re.compile(r"Otto Overseer\s+Demo Commerce, Demo Finance"))
    ).to_be_visible()

    page.get_by_label("Access of Una Unit to Demo Finance", exact=True).select_option("overseer")
    confirm = page.get_by_role("form", name="Change the access of Una Unit to Demo Finance from Write to Overseer?")
    confirm.get_by_label("Reason").fill("e2e grants: Una oversees Finance")
    confirm.get_by_role("button", name="Change").click()
    expect(confirm).to_have_count(0)
    expect(overseers.get_by_role("row", name=re.compile(r"Una Unit\s+Demo Finance"))).to_be_visible()
    changes = page.get_by_role("table", name="Recent changes of access, newest first")
    expect(changes.get_by_role("cell", name="Write → Overseer")).to_be_visible()
    expect(changes).to_contain_text("e2e grants: Una oversees Finance")
    with psycopg.connect(demo_database) as conn:
        row = conn.execute(
            b"select h.old_level, h.new_level, cs.actor, cs.origin from rights.org_grant_history h "
            b"join cmdb.change_set cs on cs.id = h.change_set_id where cs.reason = 'e2e grants: Una oversees Finance'"
        ).fetchone()
    assert row == ("write", "overseer", "ada", "ui")
