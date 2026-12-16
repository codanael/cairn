"""End-to-end UI tests of read isolation between organizations (tenancy, step 3, ADR 0017).

The harness of tests/test_e2e_sign_in.py (the app in oidc mode, a stub issuer on a second origin), as
tests/test_e2e_tenancy_grants.py uses it, with one more user: `ula`, a product owner of the unit Demo Finance. This
file gets its own database with the demo estate; its fixture gives the grant and turns on the check of writes and
reading by organization. Demo Infrastructure (shared) stays visible; Demo Commerce does not. `ci/e2e` runs this file.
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

NEW_USERS = {"ula": User("sub-ula", "ula", "Ula Unit", ("product-owner",))}


@pytest.fixture(scope="module", autouse=True)
def isolated(demo_database: str) -> Iterator[None]:
    """Ula's person and grant, and both checks turned on, written by a trusted caller."""
    USERS.update(NEW_USERS)
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e setup', 'read isolation of the e2e users')")
        conn.execute(
            b"insert into party.party (kind, name, keycloak_subject, parent_id) "
            b"select 'person', 'Ula Unit', 'sub-ula', o.id from party.party o where o.external_id = 'demo-org-finance'"
        )
        conn.execute(
            b"insert into rights.org_grant (party_id, org_id, level) "
            b"select p.id, o.id, 'write' from party.party p, party.party o "
            b"where p.keycloak_subject = 'sub-ula' and o.external_id = 'demo-org-finance'"
        )
        conn.execute(b"select rights.set_write_scope_checked(true)")
        conn.execute(b"select rights.set_read_scope_checked(true)")
    try:
        yield
    finally:
        for name in NEW_USERS:
            USERS.pop(name, None)


def _id(url: str, name: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select id::text from cmdb.ci where name = %s", (name,)).fetchone()
    assert row is not None
    return str(row[0])


def test_e2e_a_unit_user_sees_only_their_items_and_the_shared_ones(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "ula")
    open_item_list(page)  # (UX plan U5: sign-in lands on Home)
    expect(page.get_by_role("banner")).to_contain_text("Ula Unit")
    expect(page.get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()  # Demo Finance
    expect(page.get_by_role("link", name="demo-esx-01", exact=True)).to_be_visible()  # shared infrastructure
    expect(page.get_by_role("link", name="demo-app-portal", exact=True)).to_have_count(0)  # Demo Commerce
    expect(page.get_by_role("link", name="demo-app-crm", exact=True)).to_have_count(0)  # Demo Health


def test_e2e_the_search_does_not_find_the_items_of_another_unit(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "ula")
    open_item_list(page)  # (UX plan U5: sign-in lands on Home)
    page.get_by_label("Name").fill("portal")
    expect(page).to_have_url(re.compile(r"[?&]q=portal"))
    expect(page.get_by_text("No configuration items match.")).to_be_visible()
    page.get_by_label("Name").fill("billing")
    expect(page.get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()


def test_e2e_the_detail_of_an_item_of_another_unit_is_not_found(page: Page, base_url: str, demo_database: str) -> None:
    sign_in_as(page, base_url, "ula")
    expect(page.get_by_role("banner")).to_contain_text("Ula Unit")
    page.goto(f"/ui/cis/{_id(demo_database, 'demo-app-portal')}")
    expect(page.get_by_text("This configuration item was not found.")).to_be_visible()
    expect(page.get_by_text("demo-app-portal")).to_have_count(0)
