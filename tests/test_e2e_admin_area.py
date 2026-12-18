"""End-to-end UI tests of the Administration area (UX plan step U3).

An administrator finds the set-up pages in a second navigation, opened from the link "Administration" at the bottom
of the work navigation; "Back to Cairn" leaves it. Its index page `/administration` lists the set-up pages in groups,
each with one line. Data care sees the parts of its work; the other profiles have no link. Every page keeps its
address. With sign-in off (open mode) the work navigation is the full one of today, plus the link.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in), as in
tests/test_e2e_nav_by_role.py. The users of this module are added for it only. The open-mode app runs on its own port,
on the same database.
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
    "aa-ada": User("sub-aa-ada", "aa-ada", "Ada Admin", ("admin",)),
    "aa-imo": User("sub-aa-imo", "aa-imo", "Imo Importer", ("importer",)),
    "aa-pia": User("sub-aa-pia", "aa-pia", "Pia Owner", ("product-owner",)),
    "aa-ros": User("sub-aa-ros", "aa-ros", "Ros Security", ("rssi",)),
    "aa-rita": User("sub-aa-rita", "aa-rita", "Rita Risk", ("risk-manager",)),
    "aa-ivo": User("sub-aa-ivo", "aa-ivo", "Ivo Manager", ("it-manager",)),
}

# The area (UX plan section 4.2): group, then (link, title of the page it opens, line on the index page).
AREA = {
    "Data model": [
        ("Data model", "Data model", "The classes of items"),
        ("Lists", "Lists", "list attribute"),
        ("Uniqueness rules", "Uniqueness rules", "may not share"),
    ],
    "Sources": [
        ("Sources", "Sources", "send items to Cairn"),
        ("Identification rules", "Identification rules", "finds its item"),
        ("Which source wins", "Which source wins", "sets a field"),
        ("Feeds", "Feeds", "vulnerability feeds"),
    ],
    "Quality": [("Data quality rules", "Data quality", "missing or wrong data")],
    "Access": [
        ("Access by organization", "Access by organization", "which organization"),
        ("Rights by role", "Rights", "each role"),
        ("API log", "API log", "Every call of the API"),
    ],
    # (Phase 7 step 3: the page of the ticket tools, ADR 0069; step 4: the page of the events, ADR 0070)
    "System": [
        ("Jobs", "Jobs", "in the background"),
        ("Ticket tools", "Ticket tools", "where your tickets live"),
        ("Events", "Events", "What happened to the items"),
        # (Phase 7 step 5: the page of the webhooks, ADR 0071)
        ("Webhooks", "Webhooks", "Addresses outside Cairn"),
        # (Phase 7 step 6: the page of the triggers, ADR 0072)
        ("Triggers", "Triggers", "Which events call a webhook"),
        # (Phase 7 step 10: the page of the alerts before a date, ADR 0076)
        ("Alerts before a date", "Alerts before a date", "another date comes near"),
        # (Phase 7 step 8: the email settings and the channels, ADR 0074)
        ("Notification settings", "Notification settings", "The mail server and the webhook hosts"),
    ],
}
LINKS = [link for links in AREA.values() for link, _, _ in links]
TITLES = {link: title for links in AREA.values() for link, title, _ in links}
# The parts of Data care: not the access group.
# (Phase 7 step 3: nor the ticket tools, which only an administrator changes; step 4: nor the events; step 5: nor the
# webhooks; step 6: nor the triggers; step 8: nor the notification settings, whose channels are for administrators)
IMPORTER = [
    link
    for link in LINKS
    if link
    not in (
        "Access by organization",
        "Rights by role",
        "API log",
        "Ticket tools",
        "Events",
        "Webhooks",
        "Triggers",
        "Alerts before a date",
        "Notification settings",
    )
]
# The set-up pages of the work navigation of today (they keep their old names there).
SET_UP = ["Feeds", "Identification rules", "Which source wins"] + [label for label, _ in NAV["Administration"]]
ALL = [label for links in NAV.values() for label, _ in links]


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


def _admin_link(page: Page) -> Locator:
    return _nav(page).get_by_role("link", name="Administration", exact=True)


def _back(page: Page) -> Locator:
    return _nav(page).get_by_role("link", name="Back to Cairn")


def _area_links(page: Page) -> list[str]:
    return [t.strip() for t in _nav(page).locator("a.c-nav__link").all_inner_texts()]


def _signed_in(page: Page, base_url: str, user: str) -> None:
    sign_in_as(page, base_url, user)
    expect(page.get_by_role("banner")).to_contain_text(USERS[user].name)
    open_item_list(page)  # (UX plan U5: sign-in lands on Home)


def _open_area(page: Page) -> None:
    _admin_link(page).click()
    expect(page).to_have_title("Administration · Cairn")
    expect(page.get_by_role("heading", level=1, name="Administration")).to_be_visible()
    expect(_back(page)).to_be_visible()


def test_e2e_an_administrator_opens_the_area_from_the_bottom_of_the_navigation(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "aa-ada")
    for label in SET_UP:
        expect(_nav(page).get_by_role("link", name=label, exact=True)).to_have_count(0)
    expect(_nav(page).get_by_role("link", name="Sync runs", exact=True)).to_be_visible()
    _open_area(page)
    assert page.url == f"{base_url}/ui/administration"
    nav = _nav(page)
    expect(nav.get_by_role("link", name="Administration", exact=True)).to_have_attribute("aria-current", "page")
    expect(nav.get_by_role("switch")).to_have_count(0)
    assert _area_links(page) == ["Administration", *LINKS]
    for group in AREA:
        expect(nav.get_by_role("list", name=group, exact=True)).to_be_visible()
    # The index page: the groups as sections, each link with its line.
    main = page.get_by_role("main")
    assert [t.strip() for t in main.get_by_role("heading", level=2).all_inner_texts()] == list(AREA)
    for links in AREA.values():
        for link, _, line in links:
            item = main.get_by_role("listitem").filter(has=page.get_by_role("link", name=link, exact=True))
            expect(item).to_contain_text(line)
    expect(page.get_by_role("alert")).to_have_count(0)
    assert page.evaluate("() => [localStorage.length, sessionStorage.length]") == [0, 0]


@pytest.mark.parametrize("link", LINKS)
def test_e2e_each_administration_page_opens_from_the_index_and_keeps_the_area(
    page: Page, base_url: str, link: str
) -> None:
    _signed_in(page, base_url, "aa-ada")
    _open_area(page)
    page.get_by_role("main").get_by_role("link", name=link, exact=True).click()
    # A page may put what it shows first (the data model: "<class> · Data model · Cairn").
    expect(page).to_have_title(re.compile(rf"(^|· ){re.escape(TITLES[link])} · Cairn$"))
    expect(_back(page)).to_be_visible()
    expect(_nav(page).get_by_role("link", name=link, exact=True)).to_have_attribute("aria-current", "page")
    expect(_nav(page).locator("[aria-current]")).to_have_count(1)


def test_e2e_the_area_navigation_goes_from_page_to_page_and_back_to_cairn(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "aa-ada")
    _open_area(page)
    for link in LINKS:
        _nav(page).get_by_role("link", name=link, exact=True).click()
        expect(page).to_have_title(re.compile(rf"(^|· ){re.escape(TITLES[link])} · Cairn$"))
        expect(_nav(page).get_by_role("link", name=link, exact=True)).to_have_attribute("aria-current", "page")
    _back(page).click()
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    assert page.url == f"{base_url}/ui/"
    expect(_back(page)).to_have_count(0)
    expect(_admin_link(page)).to_be_visible()
    expect(_nav(page).get_by_role("link", name="Configuration items", exact=True)).to_have_attribute(
        "aria-current", "page"
    )
    # A set-up page opened by its address shows the area: it is not in the work navigation of an administrator.
    page.goto("/ui/rights")
    expect(page.get_by_role("heading", level=1, name="Rights")).to_be_visible()
    expect(_nav(page).get_by_role("link", name="Rights by role")).to_have_attribute("aria-current", "page")


@pytest.mark.parametrize("user", ["aa-pia", "aa-ros", "aa-rita", "aa-ivo"])
def test_e2e_the_other_profiles_have_no_link_to_the_area(page: Page, base_url: str, user: str) -> None:
    _signed_in(page, base_url, user)
    expect(_nav(page).get_by_role("link", name="Configuration items", exact=True)).to_be_visible()
    expect(_admin_link(page)).to_have_count(0)
    # A set-up page opened by its address keeps the work navigation, with its link (U2).
    page.goto("/ui/jobs")
    expect(page.get_by_role("heading", level=1, name="Jobs")).to_be_visible()
    expect(_back(page)).to_have_count(0)
    expect(_nav(page).get_by_role("link", name="Jobs", exact=True)).to_have_attribute("aria-current", "page")


def test_e2e_data_care_sees_the_parts_of_its_work(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "aa-imo")
    _open_area(page)
    assert _area_links(page) == ["Administration", *IMPORTER]
    main = page.get_by_role("main")
    for link in ("Access by organization", "Rights by role", "API log"):
        expect(main.get_by_role("link", name=link, exact=True)).to_have_count(0)
    main.get_by_role("link", name="Feeds", exact=True).click()
    expect(page).to_have_title("Feeds · Cairn")
    expect(_nav(page).get_by_role("link", name="Feeds", exact=True)).to_have_attribute("aria-current", "page")


def test_e2e_the_area_works_from_the_keyboard(page: Page, base_url: str) -> None:
    _signed_in(page, base_url, "aa-ada")
    nav = _nav(page)
    # The link comes after the last link of the work navigation and before the switch "All pages".
    nav.get_by_role("link", name="Import", exact=True).focus()  # the last link of the work navigation of an admin
    page.keyboard.press("Tab")
    expect(_admin_link(page)).to_be_focused()
    box = _admin_link(page).bounding_box()
    assert box is not None and box["height"] >= 24, box  # WCAG 2.5.8
    page.keyboard.press("Tab")
    expect(nav.get_by_role("switch", name="All pages")).to_be_focused()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1, name="Administration")).to_be_visible()
    # The link that had the focus went away with the work navigation: the focus is on the current link of the area.
    expect(nav.get_by_role("link", name="Administration", exact=True)).to_be_focused()
    # In the area: the brand, "Back to Cairn", the index, then the pages.
    nav.get_by_role("link", name="Cairn", exact=True).focus()
    page.keyboard.press("Tab")
    expect(_back(page)).to_be_focused()
    page.keyboard.press("Tab")
    expect(nav.get_by_role("link", name="Administration", exact=True)).to_be_focused()
    page.keyboard.press("Tab")
    expect(nav.get_by_role("link", name="Data model", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    expect(page).to_have_title(re.compile(r"(^|· )Data model · Cairn$"))
    expect(nav.get_by_role("link", name="Data model", exact=True)).to_have_attribute("aria-current", "page")
    _back(page).focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    expect(nav.get_by_role("link", name="Configuration items", exact=True)).to_be_focused()
    expect(_admin_link(page)).to_be_visible()


def test_e2e_open_mode_keeps_the_full_navigation_and_adds_the_area(browser: Browser, open_url: str) -> None:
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
        assert _area_links(open_page) == ALL
        expect(_nav(open_page).get_by_role("switch")).to_have_count(0)
        # A set-up page opened from the work navigation keeps the work navigation, as before.
        _nav(open_page).get_by_role("link", name="Jobs", exact=True).click()
        expect(open_page.get_by_role("heading", level=1, name="Jobs")).to_be_visible()
        assert _area_links(open_page) == ALL
        _open_area(open_page)
        assert _area_links(open_page) == ["Administration", *LINKS]
        _nav(open_page).get_by_role("link", name="Access by organization", exact=True).click()
        expect(open_page.get_by_role("heading", level=1, name="Access by organization")).to_be_visible()
        expect(_back(open_page)).to_be_visible()
        _back(open_page).click()
        expect(open_page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
        assert _area_links(open_page) == ALL
        assert open_page.evaluate("() => localStorage.length") == 0
    finally:
        context.close()
    assert outside == [], f"the UI tried to reach other hosts: {outside}"
