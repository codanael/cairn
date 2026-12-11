"""End-to-end UI test, phase 6 step 4: the search screen of a scoped user shows only the items they may read.

The harness of tests/test_e2e_sign_in.py (the app in oidc mode, a stub issuer on a second origin), as
tests/test_e2e_tenancy_rls.py uses it: `ula`, a product owner of the unit Demo Finance, with reading by organization
turned on. Demo Infrastructure (shared) stays visible; Demo Commerce and Demo Health do not. `ci/e2e` runs this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
from collections.abc import Iterator
from urllib.parse import quote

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


def _search(query: object) -> str:
    return "/ui/search?query=" + quote(json.dumps(query, separators=(",", ":")))


def test_e2e_a_unit_user_finds_only_their_items_and_the_shared_ones(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "ula")
    expect(page.get_by_role("banner")).to_contain_text("Ula Unit")
    page.goto(_search({"v": 1, "class": "application"}))
    table = page.get_by_role("table")
    expect(table.get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()  # Demo Finance
    expect(page.get_by_text("Showing 1–1 of 1")).to_be_visible()
    expect(page.get_by_role("link", name="demo-app-portal", exact=True)).to_have_count(0)  # Demo Commerce
    expect(page.get_by_role("link", name="demo-app-crm", exact=True)).to_have_count(0)  # Demo Health

    # Linked items of another unit do not make a shared item match: the CRM virtual machines run on shared servers.
    hosts_crm = {
        "v": 1,
        "class": "server",
        "where": {"rel": "runs_on", "direction": "in", "where": {"field": "name", "op": "contains", "value": "crm"}},
    }
    page.goto(_search(hosts_crm))
    expect(page.get_by_text("No items match.")).to_be_visible()

    # The words of a name of another unit find nothing; the user's own and shared items are found.
    page.goto(_search({"v": 1, "text": "portal"}))
    expect(page.get_by_text("No items match.")).to_be_visible()
    page.goto(_search({"v": 1, "text": "demo-esx-01"}))
    expect(page.get_by_role("table").get_by_role("link", name="demo-esx-01", exact=True)).to_be_visible()
