"""End-to-end UI tests of the app shell (UI overhaul step 2, ADR 0061): side navigation, top bar, narrow window.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in), so the navigation shows what
each role may see. `ada` is an administrator, added for this module only, like tests/test_e2e_api_log.py does.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import re
from collections.abc import Iterator

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

from playwright.sync_api import Locator, Page, expect

import test_e2e_sign_in
from test_e2e_sign_in import USERS, User, open_item_list, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

# Every link of the side navigation of an administrator, by group, with the title of the page it opens.
NAV = {
    # (UX plan U15: "To do" of Data care is the first link)
    None: [("To do", "To do"), ("Configuration items", "Configuration items"), ("Search", "Search")],
    "Inventory": [
        ("Locations", "Locations"),
        ("Software", "Software"),
        ("Product models", "Product models"),
        ("Duplicates", "Possible duplicates"),
        ("Templates", "Templates"),
    ],
    # (UX plan U14: Feeds is a set-up page, with the sources)
    "Security": [("Vulnerabilities", "Vulnerabilities"), ("Patches", "Patches")],
    "People": [("Organizations", "Organizations"), ("Teams", "Teams"), ("People", "People")],
    "Reports": [
        ("Dashboards", "Dashboards"),
        ("Saved searches", "Saved searches"),
        ("Data quality", "Data quality"),
        ("End of support", "Items past or near the end of support"),
    ],
    "Sources": [
        ("Sources", "Sources"),
        ("Sync runs", "Sync runs"),
        ("Records to review", "Records to review"),
        ("Records to link", "Records to link"),
        ("Identification rules", "Identification rules"),
        ("Which source wins", "Which source wins"),
        ("Feeds", "Feeds"),
        ("Import", "Import"),  # (UX plan U16: one entry, whose first step asks what the file is)
    ],
    "Administration": [
        ("Data model", "Data model"),
        ("Lists", "Lists"),
        ("Uniqueness rules", "Uniqueness rules"),
        ("Rights", "Rights"),
        ("Access", "Access by organization"),
        ("Jobs", "Jobs"),
        ("API log", "API log"),
        # (Phase 7 step 3: the page of the ticket tools, ADR 0069)
        ("Ticket tools", "Ticket tools"),
        # (Phase 7 step 4: the page of the events, ADR 0070)
        ("Events", "Events"),
        # (Phase 7 step 5: the page of the webhooks, ADR 0071)
        ("Webhooks", "Webhooks"),
        # (Phase 7 step 6: the page of the triggers, ADR 0072)
        ("Triggers", "Triggers"),
        # (Phase 7 step 8: the email settings and the channels, ADR 0074)
        ("Alerts before a date", "Alerts before a date"),
        ("Notification settings", "Notification settings"),
    ],
}


@pytest.fixture(scope="module", autouse=True)
def administrator() -> Iterator[None]:
    USERS["ada"] = User("sub-ada", "ada", "Ada Admin", ("admin",))
    try:
        yield
    finally:
        del USERS["ada"]


def _signed_in(page: Page, base_url: str, user: str, name: str) -> None:
    sign_in_as(page, base_url, user)
    expect(page.get_by_role("banner")).to_contain_text(name)
    open_item_list(page)  # (UX plan U5: sign-in lands on Home)


def _nav(page: Page) -> Locator:
    return page.get_by_role("navigation", name="Main")


def _storage(page: Page) -> list[int]:
    return list(page.evaluate("() => [localStorage.length, sessionStorage.length]"))


def test_e2e_each_navigation_link_opens_its_page_and_is_marked_current(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "ada", "Ada Admin")
    nav = _nav(page)
    # Every link, not only the profile's (UX plan U2: short navigation per role).
    nav.get_by_role("switch", name="All pages").click()
    for group, links in NAV.items():
        if group is not None:
            expect(nav.get_by_role("button", name=group, exact=True)).to_have_attribute("aria-expanded", "true")
        for label, title in links:
            link = nav.get_by_role("link", name=label, exact=True)
            link.click()
            # A page may put what it shows first (the data model: "<class> · Data model · Cairn").
            expect(page).to_have_title(re.compile(rf"(^|· ){re.escape(title)} · Cairn$"))
            expect(link).to_have_attribute("aria-current", "page")
            expect(nav.locator("[aria-current]")).to_have_count(1)
    expect(page.get_by_role("alert")).to_have_count(0)
    # Only the switch is kept (UX plan U2: short navigation per role).
    assert _storage(page) == [1, 0], "opening pages keeps nothing more in the browser's storage"


def test_e2e_the_link_of_a_page_is_current_on_the_pages_under_it(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "ada", "Ada Admin")
    page.get_by_role("link", name="demo-app-billing", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="demo-app-billing")).to_be_visible()
    expect(_nav(page).locator("[aria-current=page]")).to_have_text("Configuration items")
    page.goto("/ui/quality/rules/new")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    expect(_nav(page).locator("[aria-current=page]")).to_have_text("Data quality")


def test_e2e_a_reader_sees_no_import_link_and_a_writer_does(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "rita", "Rita Reader")
    # Only the rights hide a link now (UX plan U2: short navigation per role).
    _nav(page).get_by_role("switch", name="All pages").click()
    expect(_nav(page).get_by_role("link", name="Sources", exact=True)).to_be_visible()
    expect(_nav(page).get_by_role("link", name="Import", exact=True)).to_have_count(0)
    expect(_nav(page).get_by_role("link", name="API log")).to_have_count(0)
    page.get_by_role("button", name="Sign out").click()
    expect(page.get_by_role("heading", level=1, name="You are signed out")).to_be_visible()
    expect(page.get_by_role("navigation", name="Main")).to_have_count(0)
    _signed_in(page, base_url, "ana", "Ana Example")
    expect(_nav(page).get_by_role("link", name="Import", exact=True)).to_be_visible()


def test_e2e_groups_close_and_stay_closed_and_the_group_of_the_page_stays_open(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "ana", "Ana Example")
    nav = _nav(page)
    reports = nav.get_by_role("button", name="Reports", exact=True)
    assert _storage(page) == [0, 0]
    reports.click()
    expect(reports).to_have_attribute("aria-expanded", "false")
    expect(nav.get_by_role("link", name="Dashboards", exact=True)).to_be_hidden()
    assert _storage(page)[0] == 1, "the closed group is kept, now that the person closed it"
    page.reload()
    expect(reports).to_have_attribute("aria-expanded", "false")
    reports.click()
    expect(nav.get_by_role("link", name="Dashboards", exact=True)).to_be_visible()
    reports.click()
    # The group of the page shown is open, whatever was chosen.
    page.goto("/ui/dashboards")
    expect(page.get_by_role("heading", level=1, name="Dashboards")).to_be_visible()
    expect(reports).to_have_attribute("aria-expanded", "true")
    expect(nav.get_by_role("link", name="Dashboards", exact=True)).to_have_attribute("aria-current", "page")


def test_e2e_find_an_item_opens_the_list_searched_everywhere(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "ana", "Ana Example")
    page.get_by_role("link", name="Dashboards").click()  # a link of her profile (UX plan U2: short navigation per role)
    expect(page.get_by_role("heading", level=1, name="Dashboards")).to_be_visible()
    find = page.get_by_role("searchbox", name="Find an item")
    find.fill("billing")
    find.press("Enter")
    expect(page).to_have_url(f"{base_url}/ui/?in=everywhere&q=billing")
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    expect(page.get_by_label("Name, attributes or identifiers")).to_have_value("billing")
    expect(page.get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()
    # No key of one character moves the focus (WCAG 2.1.4): "/" on the page does nothing.
    page.get_by_role("main").focus()
    page.keyboard.press("/")
    expect(page.get_by_role("main")).to_be_focused()


def test_e2e_the_keyboard_goes_skip_link_navigation_top_bar_page(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "ana", "Ana Example")
    # Wait until the page is drawn: the link that follows "Sign out" shows once the rights are read, and a Tab
    # pressed before it took the focus elsewhere (a race seen in CI).
    expect(page.get_by_role("main").get_by_role("link", name="New configuration item")).to_be_visible()
    page.locator("body").focus()
    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="Skip to the content")).to_be_focused()
    page.keyboard.press("Tab")
    expect(_nav(page).get_by_role("link", name="Cairn")).to_be_focused()
    # The switch "All pages" comes after the last link (UX plan U2: short navigation per role).
    _nav(page).get_by_role("switch", name="All pages").focus()
    page.keyboard.press("Tab")
    expect(page.get_by_role("banner").get_by_role("button", name="Navigation")).to_be_focused()
    page.keyboard.press("Tab")
    expect(page.get_by_role("searchbox", name="Find an item")).to_be_focused()
    page.keyboard.press("Tab")
    expect(page.get_by_role("button", name="Sign out")).to_be_focused()
    page.keyboard.press("Tab")
    expect(page.get_by_role("main").get_by_role("link", name="New configuration item")).to_be_focused()
    # The skip link puts the focus on the page, and stays on the same page.
    page.get_by_role("link", name="Skip to the content").focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("main")).to_be_focused()
    # Changed for UX plan U9: `open_item_list` opens the list at `?view=all` ("All items").
    expect(page).to_have_url(f"{base_url}/ui/?view=all")


def test_e2e_a_narrow_window_has_the_navigation_behind_a_button(page: Page, base_url: str) -> None:
    page.set_viewport_size({"width": 900, "height": 800})
    _signed_in(page, base_url, "ana", "Ana Example")
    nav = _nav(page)
    button = page.get_by_role("banner").get_by_role("button", name="Navigation")
    expect(nav).to_be_hidden()
    expect(button).to_have_attribute("aria-expanded", "false")
    button.click()
    expect(nav).to_be_visible()
    expect(button).to_have_attribute("aria-expanded", "true")
    expect(nav.get_by_role("link", name="Cairn")).to_be_focused()
    page.keyboard.press("Escape")
    expect(nav).to_be_hidden()
    expect(button).to_be_focused()
    # Tab after the last link closes it too: the focus never goes under the overlay.
    button.click()
    expect(nav.get_by_role("link", name="Cairn")).to_be_focused()
    # The switch "All pages" comes after the last link (UX plan U2: short navigation per role).
    nav.get_by_role("switch", name="All pages").focus()
    page.keyboard.press("Tab")
    expect(nav).to_be_hidden()
    expect(button).to_be_focused()
    # A link closes it and opens its page.
    button.click()
    nav.get_by_role("link", name="Locations").click()
    expect(page.get_by_role("heading", level=1, name="Locations")).to_be_visible()
    expect(nav).to_be_hidden()
    expect(page.get_by_role("main")).to_be_focused()  # not on the hidden link
    # The page has no sideways scroll.
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
    # At 320 px (WCAG 1.4.10) the top bar still fits, with "Sign out" in it.
    page.set_viewport_size({"width": 320, "height": 640})
    banner = page.get_by_role("banner")
    expect(banner.get_by_role("button", name="Sign out")).to_be_in_viewport()
    assert banner.evaluate("(header) => header.scrollWidth <= header.clientWidth")


def test_e2e_a_wide_window_can_hide_the_navigation(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "ana", "Ana Example")
    button = page.get_by_role("banner").get_by_role("button", name="Navigation")
    expect(button).to_have_attribute("aria-expanded", "true")
    button.click()
    expect(_nav(page)).to_be_hidden()
    button.click()
    expect(_nav(page)).to_be_visible()
    assert _storage(page) == [0, 0]


def test_e2e_the_shell_is_not_printed_and_an_unknown_page_says_so(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "ana", "Ana Example")
    page.goto("/ui/nothing/here")
    expect(page.get_by_role("heading", level=1, name="Page not found")).to_be_visible()
    expect(page.get_by_role("main")).to_contain_text("/nothing/here")
    expect(_nav(page)).to_be_visible()
    page.emulate_media(media="print")
    expect(_nav(page)).to_be_hidden()
    expect(page.locator("header.top")).to_be_hidden()
    expect(page.get_by_role("heading", level=1, name="Page not found")).to_be_visible()
    page.emulate_media(media="screen")
    page.get_by_role("link", name="Go to the list of configuration items.").click()
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    # Changed for UX plan U9: the bare list address opens the default view of an editor, "My items".
    expect(page).to_have_url(re.compile(r"/ui/\?view=mine$"))
