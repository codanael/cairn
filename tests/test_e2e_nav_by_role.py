"""End-to-end UI tests of the navigation by profile (UX plan step U2, ADR 0064).

A person who signs in sees the links of the profile of their roles; the switch "All pages" gives the full
navigation back and is kept; the link of the page shown is always there; every page still opens by its address.
With sign-in off (open mode) the navigation is the full one, with no switch, as before.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). The users of this module are
added for it only, like tests/test_e2e_shell.py does. The open-mode app runs on its own port, on the same database.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

from playwright.sync_api import Browser, Locator, Page, Route, expect

import test_e2e_sign_in
from cairn.app import create_app
from cairn.config import Settings
from test_e2e_shell import NAV
from test_e2e_sign_in import USERS, User, open_item_list, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

NEW_USERS = {
    "nb-pia": User("sub-nb-pia", "nb-pia", "Pia Owner", ("product-owner",)),
    "nb-ros": User("sub-nb-ros", "nb-ros", "Ros Security", ("rssi",)),
    "nb-ivo": User("sub-nb-ivo", "nb-ivo", "Ivo Manager", ("it-manager",)),
    "nb-imo": User("sub-nb-imo", "nb-imo", "Imo Importer", ("importer",)),
    "nb-ada": User("sub-nb-ada", "nb-ada", "Ada Admin", ("admin",)),
    "nb-mix": User("sub-nb-mix", "nb-mix", "Mix Two Roles", ("rssi", "importer")),
}

# Every link of today, in its order: the full navigation ("Everything", "All pages").
ALL = [label for links in NAV.values() for label, _ in links]
TITLES = {label: title for links in NAV.values() for label, title in links}
SET_UP = [
    "Feeds",
    "Identification rules",
    "Which source wins",
    "Data model",
    "Lists",
    "Uniqueness rules",
    "Rights",
    "Access",
    "Jobs",
    "API log",
]
EVERYONE = ["Configuration items", "Search", "Organizations", "Teams", "People", "Dashboards", "End of support"]
# The links of each profile (UX plan section 4.1, ADR 0064), in the order of the full navigation.
SHORT = {
    "nb-pia": EVERYONE + ["Locations", "Templates", "Vulnerabilities", "Patches", "Data quality", "Import"],
    "nb-ros": EVERYONE + ["Software", "Vulnerabilities", "Patches", "Saved searches"],
    "nb-ivo": EVERYONE + ["Locations", "Vulnerabilities", "Saved searches", "Data quality"],
    # (UX plan U15: "To do" stands for Duplicates, Records to review and Records to link)
    "nb-imo": EVERYONE
    + [
        "To do",
        "Locations",
        "Software",
        "Product models",
        "Templates",
        "Saved searches",
        "Data quality",
        "Sources",
        "Sync runs",
        "Import",
    ],
}
# (UX plan U3: set-up pages in the Administration area) an administrator has the links of Data care, then the link
# "Administration" at the bottom of the navigation, which opens the set-up pages.
SHORT["nb-ada"] = SHORT["nb-imo"]
SHORT["nb-mix"] = list(set(SHORT["nb-ros"]) | set(SHORT["nb-imo"]))


@pytest.fixture(scope="module", autouse=True)
def users() -> Iterator[None]:
    USERS.update(NEW_USERS)
    try:
        yield
    finally:
        for name in NEW_USERS:
            del USERS[name]


@pytest.fixture(scope="module")
def open_url(demo_database: str, built_ui: Path) -> Iterator[str]:
    """The same app with sign-in off (the default), on its own port."""
    app = create_app(Settings(database_url=demo_database, ui_dir=str(built_ui)))
    with test_e2e_sign_in._serve(app) as origin:
        yield origin


def _nav(page: Page) -> Locator:
    return page.get_by_role("navigation", name="Main")


def _links(page: Page) -> list[str]:
    return [t.strip() for t in _nav(page).locator("a.c-nav__link").all_inner_texts()]


def _switch(page: Page) -> Locator:
    return _nav(page).get_by_role("switch", name="All pages")


def _signed_in(page: Page, base_url: str, user: str) -> None:
    sign_in_as(page, base_url, user)
    expect(page.get_by_role("banner")).to_contain_text(USERS[user].name)
    open_item_list(page)  # (UX plan U5: sign-in lands on Home)


@pytest.mark.parametrize("user", sorted(SHORT))
def test_e2e_each_role_sees_the_links_of_its_profile(page: Page, base_url: str, user: str) -> None:
    _signed_in(page, base_url, user)
    expect(_switch(page)).to_have_attribute("aria-checked", "false")
    expected = [label for label in ALL if label in SHORT[user]]
    if user == "nb-ros":  # (UX plan U14: Software is under Security for the Security profile, after Patches)
        expected.remove("Software")
        expected.insert(expected.index("Patches") + 1, "Software")
    if "admin" not in USERS[user].roles and "rssi" not in USERS[user].roles:
        expected = [label for label in expected if label != "API log"]
    expect(_nav(page).locator("a.c-nav__link")).to_have_count(len(expected))
    assert _links(page) == expected
    if "admin" in USERS[user].roles:  # (UX plan U3: set-up pages in the Administration area)
        expect(_nav(page).get_by_role("link", name="Administration", exact=True)).to_be_visible()
    for label in SET_UP:
        expect(_nav(page).get_by_role("link", name=label, exact=True)).to_have_count(0)


def test_e2e_all_pages_gives_every_link_and_is_kept(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "nb-ros")
    assert page.evaluate("() => localStorage.length") == 0, "nothing is kept before the person uses the switch"
    expect(_nav(page).get_by_role("link", name="Jobs", exact=True)).to_have_count(0)
    _switch(page).click()
    expect(_switch(page)).to_have_attribute("aria-checked", "true")
    expect(_nav(page).get_by_role("link", name="Jobs", exact=True)).to_be_visible()
    every = [label for label in ALL if label != "Import"]  # rssi may not write; it reads the API log
    assert _links(page) == every
    page.reload()
    expect(_switch(page)).to_have_attribute("aria-checked", "true")
    expect(_nav(page).locator("a.c-nav__link")).to_have_count(len(every))
    _switch(page).click()
    expect(_switch(page)).to_have_attribute("aria-checked", "false")
    expect(_nav(page).get_by_role("link", name="Jobs", exact=True)).to_have_count(0)


def test_e2e_the_link_of_the_page_shown_is_always_there(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "nb-pia")
    expect(_nav(page).get_by_role("link", name="Jobs", exact=True)).to_have_count(0)
    page.goto("/ui/jobs")
    expect(page.get_by_role("heading", level=1, name="Jobs")).to_be_visible()
    jobs = _nav(page).get_by_role("link", name="Jobs", exact=True)
    expect(jobs).to_have_attribute("aria-current", "page")
    expect(_nav(page).get_by_role("button", name="Administration", exact=True)).to_have_attribute(
        "aria-expanded", "true"
    )
    _nav(page).get_by_role("link", name="Dashboards", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Dashboards")).to_be_visible()
    expect(jobs).to_have_count(0)


def test_e2e_every_page_still_opens_by_its_address(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "nb-ros")
    # The addresses of all links, from the full navigation; then back to the short one.
    _switch(page).click()
    # "Import" is only for writers: the route sends a reader to the list, as before.
    every = [label for label in ALL if label != "Import"]
    hrefs = {label: _nav(page).get_by_role("link", name=label, exact=True).get_attribute("href") for label in every}
    _switch(page).click()
    expect(_switch(page)).to_have_attribute("aria-checked", "false")
    for label, href in hrefs.items():
        assert href is not None
        page.goto(href)
        if label == "Configuration items":
            open_item_list(page)  # (UX plan U5: sign-in lands on Home) its address signs in again, on Home
        expect(page).to_have_title(re.compile(rf"(^|· ){re.escape(TITLES[label])} · Cairn$"))
        expect(_nav(page).get_by_role("link", name=label, exact=True)).to_have_attribute("aria-current", "page")
        expect(_nav(page).locator("[aria-current]")).to_have_count(1)


def test_e2e_open_mode_keeps_the_full_navigation_and_has_no_switch(browser: Browser, open_url: str) -> None:
    context = browser.new_context(base_url=open_url)
    outside: list[str] = []

    def block(route: Route) -> None:
        outside.append(route.request.url)
        route.abort()

    context.route(re.compile(rf"^(?!{re.escape(open_url)}/)"), block)
    try:
        open_page = context.new_page()
        open_page.goto("/ui/")
        expect(open_page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
        expect(_nav(open_page).locator("a.c-nav__link")).to_have_count(len(ALL))
        assert _links(open_page) == ALL
        expect(_nav(open_page).get_by_role("switch")).to_have_count(0)
        assert open_page.evaluate("() => localStorage.length") == 0
    finally:
        context.close()
    assert outside == [], f"the UI tried to reach other hosts: {outside}"


def test_e2e_the_switch_works_from_the_keyboard_and_in_the_narrow_overlay(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "nb-pia")
    switch = _switch(page)
    # The switch comes after the last link and before the top bar, and Space turns it on and off.
    _nav(page).get_by_role("link", name="Import", exact=True).focus()  # the last link of the navigation for nb-pia
    page.keyboard.press("Tab")
    expect(switch).to_be_focused()
    box = switch.bounding_box()
    assert box is not None and box["width"] >= 24 and box["height"] >= 24, box  # WCAG 2.5.8
    page.keyboard.press("Space")
    expect(switch).to_have_attribute("aria-checked", "true")
    expect(_nav(page).get_by_role("link", name="Jobs", exact=True)).to_be_visible()
    expect(switch).to_be_focused()
    page.keyboard.press("Enter")
    expect(switch).to_have_attribute("aria-checked", "false")
    expect(_nav(page).get_by_role("link", name="Jobs", exact=True)).to_have_count(0)
    expect(switch).to_be_focused()
    page.keyboard.press("Tab")
    expect(page.get_by_role("banner").get_by_role("button", name="Navigation")).to_be_focused()
    # In the overlay of a narrow window the switch is there too; Tab after it closes the overlay.
    page.set_viewport_size({"width": 900, "height": 800})
    button = page.get_by_role("banner").get_by_role("button", name="Navigation")
    expect(_nav(page)).to_be_hidden()
    button.click()
    expect(switch).to_be_visible()
    switch.click()
    expect(switch).to_have_attribute("aria-checked", "true")
    expect(_nav(page)).to_be_visible()
    switch.focus()
    page.keyboard.press("Tab")
    expect(_nav(page)).to_be_hidden()
    expect(button).to_be_focused()
