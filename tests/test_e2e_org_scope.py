"""End-to-end UI tests of the organization scope of the top bar (UX plan step U18, idea 13).

- The control "Organizations" is drawn only for a person who reads more than one organization; a person of one unit
  sees none.
- Choosing a scope narrows the item list and the vulnerabilities; the shared IT stays shown, and the panel says so.
- The scope stays in the address when moving between pages, and in the links of a page.

The harness of tests/test_e2e_sign_in.py (a stub issuer, real sign-in), as tests/test_e2e_tenancy_rls.py uses it,
with two more users: `sc-olga`, an overseer of Demo Finance and Demo Commerce, and `sc-ula`, a product owner of Demo
Finance. The fixture turns on the checks of writes and of reads, and puts one vulnerability on an item of Demo
Finance, of Demo Commerce and of the shared Demo Infrastructure. `ci/e2e` runs this file.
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
from test_e2e_sign_in import USERS, User, open_item_list, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

NEW_USERS = {
    "sc-olga": User("sub-sc-olga", "sc-olga", "Olga Scope", ("it-manager",)),
    "sc-ula": User("sub-sc-ula", "sc-ula", "Ula Scope", ("it-manager",)),
}
ON_FINANCE = "CVE-2099-7001"  # on demo-app-billing (Demo Finance)
ON_COMMERCE = "CVE-2099-7002"  # on demo-app-portal (Demo Commerce)
ON_SHARED = "CVE-2099-7003"  # on demo-esx-01 (Demo Infrastructure, shared)


@pytest.fixture(scope="module", autouse=True)
def scoped(demo_database: str) -> Iterator[None]:
    """The two people and their grants, both checks on, and three exposures, written by a trusted caller."""
    USERS.update(NEW_USERS)
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e setup', 'organization scope of the e2e users')")
        for subject, name in (("sub-sc-olga", "Olga Scope"), ("sub-sc-ula", "Ula Scope")):
            conn.execute(
                b"insert into party.party (kind, name, keycloak_subject, parent_id) "
                b"select 'person', %s, %s, o.id from party.party o where o.external_id = 'demo-org-finance'",
                (name, subject),
            )
        for subject, org, level in (
            ("sub-sc-olga", "demo-org-finance", "overseer"),
            ("sub-sc-olga", "demo-org-commerce", "overseer"),
            ("sub-sc-ula", "demo-org-finance", "write"),
        ):
            conn.execute(
                b"insert into rights.org_grant (party_id, org_id, level) select p.id, o.id, %s "
                b"from party.party p, party.party o where p.keycloak_subject = %s and o.external_id = %s",
                (level, subject, org),
            )
        conn.execute(b"select rights.set_write_scope_checked(true)")
        conn.execute(b"select rights.set_read_scope_checked(true)")
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"set local session_replication_role = replica")
        conn.execute(
            b"insert into vuln.vulnerability (code, severity, cvss_score) values "
            b"('CVE-2099-7001', 'high', 8.0), ('CVE-2099-7002', 'high', 8.0), ('CVE-2099-7003', 'high', 8.0)"
        )
        conn.execute(
            b"insert into vuln.exposure (ci_id, vuln_id, org_id, opened_at, to_check, exact) "
            b"select c.id, v.id, c.org_id, now(), false, true "
            b"from (values ('demo-app-billing', 'CVE-2099-7001'), ('demo-app-portal', 'CVE-2099-7002'), "
            b"('demo-esx-01', 'CVE-2099-7003')) x(ci, code) "
            b"join cmdb.ci c on c.name = x.ci and c.deleted_at is null join vuln.vulnerability v on v.code = x.code"
        )
    try:
        yield
    finally:
        for name in NEW_USERS:
            USERS.pop(name, None)


def _org(url: str, external_id: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select id::text from party.party where external_id = %s", (external_id,)).fetchone()
    assert row is not None
    return str(row[0])


def _go(page: Page, address: str) -> None:
    """Open an address of the app inside the page (a new page load would sign in again)."""
    page.evaluate(
        "(a) => { history.pushState(null, '', new URL(a, document.baseURI));"
        " dispatchEvent(new PopStateEvent('popstate')); }",
        address,
    )


def _scope_button(page: Page) -> Locator:
    return page.get_by_role("banner").get_by_role("button", name=re.compile(r"^Organizations:"))


def _item(page: Page, name: str) -> Locator:
    return page.get_by_role("table", name="Configuration items").get_by_role("link", name=name, exact=True)


def _vulnerability(page: Page, code: str) -> Locator:
    return page.get_by_role("main").get_by_role("link", name=code, exact=True)


def test_e2e_the_control_shows_only_for_a_person_who_reads_several_organizations(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "sc-ula")
    open_item_list(page)
    expect(page.get_by_role("banner")).to_contain_text("Ula Scope")
    expect(_item(page, "demo-app-billing")).to_be_visible()
    expect(page.get_by_role("banner").get_by_role("toolbar")).to_be_visible()
    expect(_scope_button(page)).to_have_count(0)

    sign_in_as(page, base_url, "sc-olga")
    open_item_list(page)
    expect(page.get_by_role("banner")).to_contain_text("Olga Scope")
    expect(_scope_button(page)).to_have_text(re.compile(r"All organizations"))


def test_e2e_a_scope_narrows_the_item_list_and_keeps_the_shared_it(
    page: Page, base_url: str, demo_database: str
) -> None:
    finance = _org(demo_database, "demo-org-finance")
    sign_in_as(page, base_url, "sc-olga")
    open_item_list(page)
    for name in ("demo-app-billing", "demo-app-portal", "demo-esx-01"):
        expect(_item(page, name)).to_be_visible()
    expect(_item(page, "demo-app-crm")).to_have_count(0)  # Demo Health: not read

    button = _scope_button(page)
    button.click()
    expect(button).to_have_attribute("aria-expanded", "true")
    panel = page.get_by_role("group", name="Scope", exact=True)
    every = panel.get_by_role("checkbox", name="All my organizations")
    expect(every).to_be_focused()
    expect(every).to_be_checked()
    expect(panel).to_contain_text("Shared IT is always shown")
    expect(panel).to_contain_text("Demo Infrastructure")
    # Escape closes the panel and gives the focus back to its button; nothing changed.
    page.keyboard.press("Escape")
    expect(button).to_have_attribute("aria-expanded", "false")
    expect(button).to_be_focused()

    button.click()
    commerce = panel.get_by_role("checkbox", name="Demo Commerce", exact=True)
    expect(commerce).to_be_checked()
    commerce.uncheck()
    panel.get_by_role("button", name="Show 1 organization").click()
    expect(page).to_have_url(re.compile(rf"[?&]org={finance}"))
    expect(button).to_have_text(re.compile(r"Demo Finance"))
    expect(_item(page, "demo-app-portal")).to_have_count(0)
    expect(_item(page, "demo-app-billing")).to_be_visible()
    expect(_item(page, "demo-esx-01")).to_be_visible()  # shared IT stays

    # The organization filter of the page follows the scope.
    options = page.get_by_role("combobox", name=re.compile(r"^Organization")).locator("option")
    expect(options.first).to_have_text("All organizations shown")
    expect(options.filter(has_text="Demo Commerce")).to_have_count(0)

    # "Show all organizations" takes the scope away.
    button.click()
    panel.get_by_role("checkbox", name="All my organizations").check()
    panel.get_by_role("button", name="Show all organizations").click()
    expect(_item(page, "demo-app-portal")).to_be_visible()
    assert "org=" not in page.url


def test_e2e_the_scope_stays_across_pages_and_in_links(page: Page, base_url: str, demo_database: str) -> None:
    finance = _org(demo_database, "demo-org-finance")
    sign_in_as(page, base_url, "sc-olga")
    open_item_list(page)
    _go(page, f"/ui/?view=all&org={finance}")
    expect(_scope_button(page)).to_have_text(re.compile(r"Demo Finance"))
    expect(_item(page, "demo-app-portal")).to_have_count(0)
    expect(_item(page, "demo-app-billing")).to_be_visible()
    # A link of the page carries the scope.
    expect(_item(page, "demo-app-billing")).to_have_attribute("href", re.compile(rf"[?&]org={finance}"))

    page.get_by_role("navigation").get_by_role("link", name="Vulnerabilities", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Vulnerabilities")).to_be_visible()
    expect(page).to_have_url(re.compile(rf"/ui/vulnerabilities\?(?:.*&)?org={finance}"))
    expect(_vulnerability(page, ON_FINANCE)).to_be_visible()
    expect(_vulnerability(page, ON_SHARED)).to_be_visible()  # shared IT stays
    expect(_vulnerability(page, ON_COMMERCE)).to_have_count(0)
    expect(_scope_button(page)).to_have_text(re.compile(r"Demo Finance"))

    _vulnerability(page, ON_FINANCE).click()
    expect(page.get_by_role("heading", level=1, name=ON_FINANCE)).to_be_visible()
    expect(page).to_have_url(re.compile(rf"/ui/vulnerabilities/{ON_FINANCE}\?(?:.*&)?org={finance}"))

    page.get_by_role("navigation").get_by_role("link", name="Configuration items", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    expect(page).to_have_url(re.compile(rf"[?&]org={finance}"))
    expect(_item(page, "demo-app-billing")).to_be_visible()
    expect(_item(page, "demo-app-portal")).to_have_count(0)


def _box(locator: Locator) -> dict[str, float]:
    box = locator.bounding_box()
    assert box is not None, "the element is not drawn"
    return {"x": box["x"], "y": box["y"], "width": box["width"], "height": box["height"]}


def test_e2e_every_panel_of_the_top_bar_stays_inside_a_narrow_window(page: Page, base_url: str) -> None:
    """Review of U18: at 320 px (WCAG 1.4.10) the panels of the top bar opened off the screen, on the left."""
    sign_in_as(page, base_url, "sc-olga")
    page.set_viewport_size({"width": 320, "height": 720})
    open_item_list(page)
    expect(_item(page, "demo-app-billing")).to_be_visible()
    banner = page.get_by_role("banner")
    expect(banner.locator('[data-tool="bell"]')).to_be_visible()  # it loads when the page is idle
    page.evaluate("document.querySelector('.c-topbar__count').textContent = '999'")  # the widest the bell gets
    tools = banner.locator("[data-tool][aria-controls]")
    names = [tools.nth(n).get_attribute("data-tool") for n in range(tools.count())]
    assert names == ["scope", "past", "bell", "display"], names
    for name in names:
        button = banner.locator(f'[data-tool="{name}"]')
        button.click()
        expect(button).to_have_attribute("aria-expanded", "true")
        panel = banner.locator(f"#{button.get_attribute('aria-controls')}")
        expect(panel).to_be_visible()
        expect(panel.locator("input, button, select, a").first).to_be_visible()  # the panel's own part is loaded
        box = _box(panel)
        assert box["x"] >= 0 and box["x"] + box["width"] <= 320, f"the panel {name} leaves the window: {box}"
        assert page.evaluate("document.documentElement.scrollWidth") <= 320
        page.keyboard.press("Escape")
        expect(button).to_have_attribute("aria-expanded", "false")


def test_e2e_the_icon_only_scope_button_has_the_size_of_the_other_icon_buttons(page: Page, base_url: str) -> None:
    """Review of U18: below 1024 px the scope button was 32x22 px, smaller than the other icon buttons."""
    sign_in_as(page, base_url, "sc-olga")
    page.set_viewport_size({"width": 800, "height": 720})
    open_item_list(page)
    banner = page.get_by_role("banner")
    scope = banner.locator('[data-tool="scope"]')
    expect(scope).to_be_visible()
    expect(scope).to_have_attribute("title", re.compile(r"^Organizations: All organizations"))
    box = _box(scope)
    assert box["width"] >= 24 and box["height"] >= 24, box
    past = _box(banner.locator('[data-tool="past"]'))
    navigation = _box(banner.get_by_role("button", name="Navigation"))
    assert box["height"] == past["height"] == navigation["height"], (box, past, navigation)
