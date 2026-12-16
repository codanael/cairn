"""End-to-end UI tests of Home (UX plan steps U4 and U5).

A person with a role who signs in on the start page lands on Home (`/ui/home`), with the blocks of their profile and
the link "Home" at the top of the navigation. With sign-in off (open mode), the item list stays the start page and
there is no link "Home". The blocks say the next step when they are empty: no starred dashboard (the seeded
"Overview" shows), no starred search, no person for "My items". The block "My items" of a person whose sign-in is
linked to a person of Cairn shows the items they own, and opens the search with the same query; only that block asks
`GET /me/person` (the sign-in reads `GET /me`, which reads no database). Home works from the keyboard.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). The users of this module are added
for it only. The open-mode app runs on its own port, on the same database.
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

import psycopg
from playwright.sync_api import Browser, Locator, Page, Route, expect

import test_e2e_sign_in
from cairn.app import create_app
from cairn.config import Settings
from test_e2e_sign_in import USERS, User, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

NEW_USERS = {
    "hm-pia": User("sub-hm-pia", "hm-pia", "Pia Home", ("product-owner",)),
    "hm-ros": User("sub-hm-ros", "hm-ros", "Ros Home", ("rssi",)),
    "hm-ivo": User("sub-hm-ivo", "hm-ivo", "Ivo Home", ("it-manager",)),
    "hm-imo": User("sub-hm-imo", "hm-imo", "Imo Home", ("importer",)),
    "hm-ada": User("sub-hm-ada", "hm-ada", "Ada Home", ("admin",)),
}
# (UX plan U15) The blocks of Data care, first on the Home of an importer and of an administrator.
DATA_CARE = ["To do", "Runs that need you", "Sources with no recent successful run"]
# The blocks of each profile (UX plan section 5.1; the Security blocks come from step U6, the Editor blocks from step
# U7), in their order.
BLOCKS = {
    # The Editor blocks (step U7) first.
    "hm-pia": [
        *("Needs your action", "Recent changes to your items"),
        *("My items", "Starred searches", "Starred dashboards"),
    ],
    "hm-ros": [
        *("Vulnerabilities", "Business services at risk", "Open exposures over time"),
        *("Starred dashboards", "My items", "Starred searches"),
    ],
    "hm-ivo": ["Starred dashboards", "My items", "Data quality by organization", "Starred searches"],
    # (UX plan U15: the Data care blocks first; an administrator then gets "Platform")
    "hm-imo": [*DATA_CARE, "Data quality by organization", "My items", "Starred searches", "Starred dashboards"],
    "hm-ada": [
        *DATA_CARE,
        "Platform",
        "Data quality by organization",
        "My items",
        "Starred searches",
        "Starred dashboards",
    ],
}
NO_PERSON = "Your sign-in is not linked to a person in Cairn"


@pytest.fixture(scope="module", autouse=True)
def users() -> Iterator[None]:
    USERS.update(NEW_USERS)
    try:
        yield
    finally:
        for name in NEW_USERS:
            del USERS[name]


@pytest.fixture(scope="module")
def pia_owns_billing(demo_database: str) -> str:
    """Pia is a person of Cairn (her Keycloak subject) and the owner of demo-app-billing."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e home')")
        row = conn.execute(
            b"insert into party.party (kind, name, keycloak_subject) values ('person', 'Pia Home', 'sub-hm-pia') "
            b"returning id"
        ).fetchone()
        assert row is not None
        conn.execute(
            b"insert into party.ci_contact (ci_id, party_id, role) "
            b"select c.id, %s, 'owner' from cmdb.ci c where c.name = 'demo-app-billing'",
            (row[0],),
        )
    return str(row[0])


@pytest.fixture(scope="module")
def open_url(demo_database: str, built_ui: Path) -> Iterator[str]:
    """The same app with sign-in off (the default), on its own port."""
    app = create_app(Settings(database_url=demo_database, ui_dir=str(built_ui)))
    with test_e2e_sign_in._serve(app) as origin:
        yield origin


def _nav(page: Page) -> Locator:
    return page.get_by_role("navigation", name="Main")


def _home_link(page: Page) -> Locator:
    return _nav(page).get_by_role("link", name="Home", exact=True)


def _block(page: Page, heading: str) -> Locator:
    return page.get_by_role("main").locator("section").filter(has=page.get_by_role("heading", level=2, name=heading))


def _lands_on_home(page: Page, base_url: str, user: str) -> None:
    sign_in_as(page, base_url, user)
    expect(page.get_by_role("banner")).to_contain_text(USERS[user].name)
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/home")
    expect(page).to_have_title("Home · Cairn")


@pytest.mark.parametrize("user", sorted(BLOCKS))
def test_e2e_each_role_lands_on_home_with_the_blocks_of_its_profile(page: Page, base_url: str, user: str) -> None:
    _lands_on_home(page, base_url, user)
    main = page.get_by_role("main")
    expect(main.get_by_role("heading", level=2)).to_have_count(len(BLOCKS[user]))
    assert [t.strip() for t in main.get_by_role("heading", level=2).all_inner_texts()] == BLOCKS[user]
    # "Home" is the first link of the navigation, and the current one; the work links are those of before.
    home = _home_link(page)
    expect(home).to_have_attribute("aria-current", "page")
    expect(_nav(page).locator("[aria-current]")).to_have_count(1)
    expect(_nav(page).locator(".c-sidenav__body a").first).to_have_text("Home")
    # (UX plan U15: "To do" comes first for Data care and an administrator)
    first = "To do" if user in ("hm-imo", "hm-ada") else "Configuration items"
    expect(_nav(page).locator("a.c-nav__link").first).to_have_text(first)
    # The list is one click away, and "Home" brings the person back.
    _nav(page).get_by_role("link", name="Configuration items", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    expect(home).not_to_have_attribute("aria-current", "page")
    home.click()
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()


def test_e2e_a_deep_link_still_opens_its_page_after_sign_in(page: Page, base_url: str) -> None:
    user = USERS["hm-ivo"]
    at = test_e2e_sign_in._ISSUERS[base_url].issuer + "/"
    page.context.add_cookies([{"name": "test-user", "value": user.username, "url": at}])
    asked: list[str] = []
    page.on("request", lambda r: asked.append(r.url) if r.url.endswith("/me/person") else None)
    page.goto("/ui/dashboards")
    expect(page.get_by_role("heading", level=1, name="Dashboards")).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/dashboards")
    # The sign-in reads `GET /me` only; the person of the sign-in is asked by the block "My items" of Home alone.
    assert asked == []
    with page.expect_request(re.compile(r"/me/person$")):
        _home_link(page).click()
    expect(_block(page, "My items")).to_contain_text(NO_PERSON)


def test_e2e_open_mode_still_lands_on_the_item_list_without_a_home_link(browser: Browser, open_url: str) -> None:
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
        expect(open_page).to_have_url(f"{open_url}/ui/")
        expect(_home_link(open_page)).to_have_count(0)
        # Home still opens by its address, with the blocks of a reader.
        open_page.goto("/ui/home")
        expect(open_page.get_by_role("heading", level=1, name="Home")).to_be_visible()
        expect(_block(open_page, "Starred dashboards")).to_be_visible()
        expect(open_page.get_by_text(NO_PERSON)).to_have_count(0)
        expect(open_page.get_by_role("heading", level=2, name="My items")).to_have_count(0)
    finally:
        context.close()
    assert outside == [], f"the UI tried to reach other hosts: {outside}"


def test_e2e_empty_blocks_say_the_next_step(page: Page, base_url: str) -> None:
    _lands_on_home(page, base_url, "hm-ivo")
    dashboards = _block(page, "Starred dashboards")
    expect(dashboards).to_contain_text("No dashboard is starred yet. Star a dashboard on its page to see it here.")
    expect(dashboards.get_by_role("link", name="Overview", exact=True)).to_be_visible()
    expect(dashboards.get_by_role("link", name="Open the dashboards")).to_be_visible()
    searches = _block(page, "Starred searches")
    expect(searches).to_contain_text("No saved search is starred yet.")
    expect(searches.get_by_role("link", name="Open the saved searches")).to_be_visible()
    # "My items" is there for everyone who signed in; Ivo is no person of Cairn, so the block says why it is empty.
    expect(_block(page, "My items")).to_contain_text(NO_PERSON)
    quality = _block(page, "Data quality by organization")
    expect(
        quality.get_by_role("table", name=re.compile("most errors"))
        .or_(quality.get_by_text("No data quality check has run yet."))
        .or_(quality.get_by_text("No item you can see was checked at the last run."))
    ).to_be_visible()
    expect(quality.get_by_role("link", name=re.compile(r"^(All of data quality|Open data quality)$"))).to_be_visible()
    expect(page.get_by_role("alert")).to_have_count(0)


def test_e2e_a_star_shows_on_home(page: Page, base_url: str) -> None:
    _lands_on_home(page, base_url, "hm-ros")
    _block(page, "Starred dashboards").get_by_role("link", name="Overview", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Overview")).to_be_visible()
    page.get_by_role("button", name="Star", exact=True).click()
    expect(page.get_by_role("button", name="Remove the star", exact=True)).to_be_visible()
    _home_link(page).click()
    dashboards = _block(page, "Starred dashboards")
    expect(dashboards.get_by_role("link", name="Overview", exact=True)).to_be_visible()
    expect(dashboards.get_by_role("link", name="All dashboards")).to_be_visible()
    expect(dashboards).not_to_contain_text("No dashboard is starred yet")


def test_e2e_my_items_finds_the_items_of_the_person(page: Page, base_url: str, pia_owns_billing: str) -> None:
    _lands_on_home(page, base_url, "hm-pia")
    mine = _block(page, "My items")
    expect(mine).not_to_contain_text(NO_PERSON)
    expect(mine).to_contain_text("1 item where you or one of your teams is owner")
    expect(mine.get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()
    expect(mine.get_by_role("link", name="demo-app-portal", exact=True)).to_have_count(0)
    # The search screen with the same query: the same item, and the sentence names "you".
    mine.get_by_role("link", name="All my items in the search").click()
    expect(page.get_by_role("heading", level=1, name="Search")).to_be_visible()
    expect(page.get_by_role("main")).to_contain_text("you or one of your teams")
    expect(page.get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-app-portal", exact=True)).to_have_count(0)
    page.go_back()
    _block(page, "My items").get_by_role("link", name="demo-app-billing", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="demo-app-billing")).to_be_visible()


def test_e2e_home_works_from_the_keyboard(page: Page, base_url: str) -> None:
    _lands_on_home(page, base_url, "hm-ivo")
    # From the brand link, Tab reaches "Home" first, then the first work link.
    _nav(page).get_by_role("link", name="Cairn").focus()
    page.keyboard.press("Tab")
    expect(_home_link(page)).to_be_focused()
    page.keyboard.press("Tab")
    expect(_nav(page).get_by_role("link", name="Configuration items", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    _home_link(page).focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()
    # The links of the blocks are in the tab order and open their page with Enter.
    link = _block(page, "Starred dashboards").get_by_role("link", name="Open the dashboards")
    link.focus()
    expect(link).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1, name="Dashboards")).to_be_visible()
