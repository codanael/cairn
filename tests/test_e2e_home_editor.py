"""End-to-end UI tests of Home for the Editor profile (UX plan step U7).

An application owner (role `product-owner`) lands on Home with the Editor blocks first: the tiles of their items and
"Needs your action" (`GET /home/attention`), then "Recent changes to your items" (`GET /home/changes`), then the
blocks of before. The tiles "Your items" and "Past end of support" open the search with the same items. Each item of
the table opens its page; each change opens the history of its item. The owner sees only their own items: the items
of another person never show. A sign-in linked to no person of Cairn gets the next step. Everything works from the
keyboard.

The harness is the one of tests/test_e2e_home.py (tests/test_e2e_sign_in.py: a stub issuer, real sign-in). The data
is written in SQL on the demo database; every item it writes has a name that starts with `e2e-hed`.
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
from playwright.sync_api import Locator, Page, expect

import test_e2e_sign_in
from test_e2e_sign_in import USERS, User, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

NEW_USERS = {
    "he-eda": User("sub-he-eda", "he-eda", "Eda Editor", ("product-owner",)),
    "he-oto": User("sub-he-oto", "he-oto", "Oto Other", ("product-owner",)),
    "he-nop": User("sub-he-nop", "he-nop", "Nop Nobody", ("product-owner",)),
}
EDITOR = ["Needs your action", "Recent changes to your items", "My items", "Starred searches", "Starred dashboards"]
CVE = "CVE-2099-7001"


@pytest.fixture(scope="module", autouse=True)
def users() -> Iterator[None]:
    USERS.update(NEW_USERS)
    try:
        yield
    finally:
        for name in NEW_USERS:
            del USERS[name]


PEOPLE = """
insert into party.party (kind, name, keycloak_subject)
values ('person', 'Eda Editor', 'sub-he-eda'), ('person', 'Oto Other', 'sub-he-oto')
"""
ITEMS = """
insert into cmdb.ci (class_id, name, lifecycle, org_id, criticality, os_model_id)
select k.id, v.name, v.lifecycle, (select c.org_id from cmdb.ci c where c.name = 'demo-app-billing'), v.criticality,
       (select m.id from catalog.product_model m where m.name = v.os and m.version = '7')
from (values ('application', 'e2e-hed-pay', 'active', 'critical', null),
             ('server', 'e2e-hed-db', 'planned', null, 'Demo Hypervisor'),
             ('application', 'e2e-hed-fine', 'active', 'low', null),
             ('application', 'e2e-hed-other', 'active', 'high', null)) v(cls, name, lifecycle, criticality, os)
join cmdb.ci_class k on k.code = v.cls
"""
# Eda owns her three items and supports two of them; Oto owns e2e-hed-other.
CONTACTS = """
insert into party.ci_contact (ci_id, party_id, role)
select c.id, p.id, r.role
from cmdb.ci c
cross join (values ('owner'), ('support_team')) r(role)
join party.party p on p.keycloak_subject = case when c.name = 'e2e-hed-other' then 'sub-he-oto' else 'sub-he-eda' end
where c.name like 'e2e-hed-%' and (r.role = 'owner' or c.name in ('e2e-hed-db', 'e2e-hed-fine'))
"""


@pytest.fixture(scope="module")
def estate(demo_database: str) -> None:
    """Eda owns e2e-hed-pay (critical, a known exploited CVE, no support team), e2e-hed-db (a server on an operating
    system whose support ended; a sync made it active) and e2e-hed-fine (nothing to do). Oto owns e2e-hed-other."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e home editor')")
        for sql in (PEOPLE, ITEMS, CONTACTS):
            conn.execute(sql.encode())
        conn.execute(b"set local session_replication_role = replica")
        conn.execute(
            b"insert into vuln.vulnerability (code, severity, cvss_score, kev_added) "
            b"values (%s, 'high', 8.8, current_date - 10)",
            (CVE,),
        )
        conn.execute(
            b"insert into vuln.exposure (ci_id, vuln_id, org_id, to_check, exact) "
            b"select c.id, v.id, c.org_id, false, true from cmdb.ci c, vuln.vulnerability v "
            b"where c.name = 'e2e-hed-pay' and v.code = %s",
            (CVE,),
        )
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('vCenter Paris', 'nightly sync', null, null, 'sync')")
        conn.execute(b"update cmdb.ci set lifecycle = 'active' where name = 'e2e-hed-db'")


def _block(page: Page, heading: str) -> Locator:
    return page.get_by_role("main").locator("section").filter(has=page.get_by_role("heading", level=2, name=heading))


def _home(page: Page, base_url: str, user: str) -> None:
    sign_in_as(page, base_url, user)
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/home")
    expect(page.locator("main .c-loading")).to_have_count(0)


def _tile(page: Page, tile: str) -> Locator:
    return _block(page, "Needs your action").locator(f"[data-tile={tile}] .c-tile__value")


def _attention(page: Page) -> Locator:
    return _block(page, "Needs your action").get_by_role("table", name=re.compile("need an action"))


def test_e2e_an_editor_lands_on_home_with_the_editor_blocks_first(page: Page, base_url: str, estate: None) -> None:
    _home(page, base_url, "he-eda")
    main = page.get_by_role("main")
    assert [t.strip() for t in main.get_by_role("heading", level=2).all_inner_texts()] == EDITOR
    expect(_tile(page, "items")).to_have_text("3")
    expect(_tile(page, "vulnerable")).to_have_text("1")
    expect(_tile(page, "ended")).to_have_text("1")
    expect(_tile(page, "errors")).to_have_text("0")
    expect(page.get_by_role("alert")).to_have_count(0)


def test_e2e_needs_your_action_lists_my_items_with_why(page: Page, base_url: str, estate: None) -> None:
    _home(page, base_url, "he-eda")
    block = _block(page, "Needs your action")
    expect(block.locator("#home-attention-count")).to_have_text("2 of your items need an action.")
    table = _attention(page)
    for header in ("Item", "Class", "Why", "Criticality", "Since"):
        expect(table.get_by_role("columnheader", name=header, exact=True)).to_be_visible()
    rows = table.locator("tbody tr")
    expect(rows).to_have_count(2)
    # The most critical first.
    expect(rows.nth(0).get_by_role("rowheader")).to_have_text("e2e-hed-pay")
    expect(rows.nth(0)).to_contain_text(f"{CVE}, known exploited")
    expect(rows.nth(0)).to_contain_text("No support team")
    expect(rows.nth(0)).to_contain_text("Critical")
    expect(rows.nth(1).get_by_role("rowheader")).to_have_text("e2e-hed-db")
    expect(rows.nth(1)).to_contain_text("Support ended (Demo Software Demo Hypervisor 7)")
    # Nothing to do on e2e-hed-fine; e2e-hed-other is Oto's.
    expect(table.get_by_role("link", name="e2e-hed-fine")).to_have_count(0)
    expect(page.get_by_role("link", name="e2e-hed-other")).to_have_count(0)
    table.get_by_role("link", name="e2e-hed-pay", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="e2e-hed-pay")).to_be_visible()


def test_e2e_the_tiles_open_the_search_with_the_same_items(page: Page, base_url: str, estate: None) -> None:
    _home(page, base_url, "he-eda")
    _tile(page, "items").get_by_role("link").click()
    expect(page.get_by_role("heading", level=1, name="Search")).to_be_visible()
    for name in ("e2e-hed-pay", "e2e-hed-db", "e2e-hed-fine"):
        expect(page.get_by_role("link", name=name, exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="e2e-hed-other", exact=True)).to_have_count(0)
    page.go_back()
    _tile(page, "ended").get_by_role("link").click()
    expect(page.get_by_role("heading", level=1, name="Search")).to_be_visible()
    expect(page.get_by_role("link", name="e2e-hed-db", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="e2e-hed-pay", exact=True)).to_have_count(0)


def test_e2e_recent_changes_show_who_changed_my_items(page: Page, base_url: str, estate: None) -> None:
    _home(page, base_url, "he-eda")
    block = _block(page, "Recent changes to your items")
    table = block.get_by_role("table", name=re.compile("newest changes"))
    first = table.locator("tbody tr").first
    expect(first.get_by_role("rowheader")).to_have_text("e2e-hed-db")
    expect(first).to_contain_text("Changed Lifecycle")
    expect(first).to_contain_text("nightly sync")
    expect(first).to_contain_text("vCenter Paris · sync")
    expect(table).not_to_contain_text("e2e-hed-other")
    first.get_by_role("link", name="e2e-hed-db").click()
    expect(page.get_by_role("heading", level=1, name="e2e-hed-db")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/ui/cis/[0-9a-f-]+#history$"))


def test_e2e_another_owner_sees_only_their_own_items(page: Page, base_url: str, estate: None) -> None:
    _home(page, base_url, "he-oto")
    expect(_tile(page, "items")).to_have_text("1")
    table = _attention(page)
    expect(table.locator("tbody tr")).to_have_count(1)
    expect(table.get_by_role("rowheader")).to_have_text("e2e-hed-other")
    expect(table).to_contain_text("No support team")
    main = page.get_by_role("main")
    for name in ("e2e-hed-pay", "e2e-hed-db", "e2e-hed-fine"):
        expect(main.get_by_role("link", name=name, exact=True)).to_have_count(0)


def test_e2e_a_sign_in_with_no_person_gets_the_next_step(page: Page, base_url: str, estate: None) -> None:
    _home(page, base_url, "he-nop")
    expect(_block(page, "Needs your action")).to_contain_text("Your sign-in is not linked to a person in Cairn")
    expect(_block(page, "Recent changes to your items")).to_contain_text(
        "No change to show: your sign-in is not linked to a person in Cairn."
    )
    expect(page.locator("#home-editor-tiles")).to_have_count(0)
    expect(page.get_by_role("alert")).to_have_count(0)


def test_e2e_the_editor_blocks_work_from_the_keyboard(page: Page, base_url: str, estate: None) -> None:
    _home(page, base_url, "he-eda")
    tile = _tile(page, "items").get_by_role("link")
    tile.focus()
    expect(tile).to_be_focused()
    page.keyboard.press("Tab")
    expect(_tile(page, "ended").get_by_role("link")).to_be_focused()
    # The scroll area of the table (a region in the tab order), then the first item.
    page.keyboard.press("Tab")
    expect(page.get_by_role("region", name="Needs your action")).to_be_focused()
    page.keyboard.press("Tab")
    expect(_attention(page).get_by_role("link", name="e2e-hed-pay", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1, name="e2e-hed-pay")).to_be_visible()
