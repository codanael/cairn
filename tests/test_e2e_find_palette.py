"""End-to-end UI tests of "Find an item" with groups, and Ctrl+K (UX plan step U8, idea 7).

The suggestions come in groups: items, vulnerabilities, people and teams, pages and actions. The pages and the actions
follow the rights of the person. A CVE id opens the CVE page. An exact match opens on Enter. Ctrl+K (Cmd+K) puts the
focus in the field, from anywhere. Everything works from the keyboard alone. The harness is the one of
tests/test_e2e_sign_in.py (a stub issuer, real sign-in), like tests/test_e2e_topbar.py; the people and teams are those
of the demo data.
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
from test_e2e_sign_in import USERS, User, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

NEW_USERS = {
    "fp-ros": User("sub-fp-ros", "fp-ros", "Ros Find", ("rssi",)),
}
CVE = "CVE-2099-7101"  # no feed knows it: its page says so, under its id


@pytest.fixture(scope="module", autouse=True)
def users() -> Iterator[None]:
    USERS.update(NEW_USERS)
    try:
        yield
    finally:
        for name in NEW_USERS:
            del USERS[name]


def _home(page: Page, base_url: str, user: str) -> None:
    sign_in_as(page, base_url, user)
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()


def _find(page: Page) -> Locator:
    return page.locator("#c-find")  # a searchbox, then a combobox once its suggestions are loaded


def _said(page: Page) -> Locator:
    return page.locator("app-combobox [aria-live=polite]")


def _list(page: Page) -> Locator:
    return page.get_by_role("listbox", name="Suggestions")


def _group(page: Page, name: str) -> Locator:
    return _list(page).get_by_role("group", name=name)


def _type(page: Page, words: str) -> None:
    """Ctrl+K, then the words, then the wait for the answer (the live region says it)."""
    page.keyboard.press("Control+k")
    expect(_find(page)).to_be_focused()
    page.keyboard.press("Control+a")
    page.keyboard.press("Delete")
    page.keyboard.type(words)
    expect(_said(page)).to_have_text(re.compile(r"\S"))


def test_e2e_ctrl_k_and_the_keyboard_alone_open_a_team(page: Page, base_url: str) -> None:
    _home(page, base_url, "ana")
    main = page.get_by_role("main")
    main.focus()
    page.keyboard.press("Control+k")
    expect(_find(page)).to_be_focused()
    expect(_find(page)).to_have_attribute("aria-keyshortcuts", "Control+K Meta+K")
    page.keyboard.type("Demo Portal")
    combobox = page.get_by_role("combobox", name="Find an item")
    expect(combobox).to_have_attribute("aria-expanded", "true")
    team = _group(page, "People and teams").get_by_role("option", name=re.compile(r"^Demo Portal team"))
    expect(team).to_be_visible()
    expect(_said(page)).to_contain_text("1 team")
    # Down goes through the groups, the focus stays in the field, until the team is the chosen option.
    for _ in range(20):
        page.keyboard.press("ArrowDown")
        if combobox.get_attribute("aria-activedescendant") == team.get_attribute("id"):
            break
    expect(team).to_have_attribute("aria-selected", "true")
    expect(combobox).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1, name="Demo Portal team")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/ui/teams/[0-9a-f-]{36}$"))
    expect(combobox).to_have_value("")
    # Cmd+K too, from a field of the page; the exact name of a page opens it on Enter.
    main.focus()
    page.keyboard.press("Meta+k")
    expect(combobox).to_be_focused()
    page.keyboard.type("Dashboards")
    expect(_said(page)).to_contain_text("Enter opens Dashboards")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1, name="Dashboards")).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/dashboards")


def test_e2e_a_writer_gets_the_actions_of_a_writer(page: Page, base_url: str) -> None:
    # Ana (product-owner) may write: "New item" and "Import a CSV file"; not the API log.
    _home(page, base_url, "ana")
    _type(page, "import")
    expect(_group(page, "Actions").get_by_role("option", name="Import a CSV file")).to_be_visible()
    _type(page, "new")
    actions = _group(page, "Actions")
    expect(actions.get_by_role("option", name="New item")).to_be_visible()
    expect(actions.get_by_role("option", name="New team")).to_have_count(0)  # only admin and importer
    _type(page, "api log")
    expect(_list(page).get_by_role("option", name="API log")).to_have_count(0)


def test_e2e_a_reader_gets_no_write_action_but_every_page_she_may_open(page: Page, base_url: str) -> None:
    # Rita (risk-manager) may not write, but may open a page outside her short navigation (Rights).
    _home(page, base_url, "rita")
    _type(page, "new")
    actions = _group(page, "Actions")
    expect(actions.get_by_role("option", name="New dashboard")).to_be_visible()
    expect(actions.get_by_role("option", name="New item")).to_have_count(0)
    _type(page, "import")
    expect(_list(page).get_by_role("option", name="Import a CSV file")).to_have_count(0)
    _type(page, "rights")
    expect(_group(page, "Pages").get_by_role("option", name=re.compile(r"^Rights"))).to_be_visible()
    page.keyboard.press("Enter")  # its exact name: Enter opens it
    expect(page).to_have_url(f"{base_url}/ui/rights")


def test_e2e_the_api_log_is_a_page_only_for_those_who_may_read_it(page: Page, base_url: str) -> None:
    # Ros (rssi) may read the API log.
    _home(page, base_url, "fp-ros")
    _type(page, "api log")
    expect(_group(page, "Pages").get_by_role("option", name=re.compile(r"^API log"))).to_be_visible()


def test_e2e_a_cve_id_opens_the_cve_page(page: Page, base_url: str) -> None:
    _home(page, base_url, "ana")
    _type(page, CVE.lower())
    option = _group(page, "Vulnerabilities").get_by_role("option", name=CVE)
    expect(option).to_be_visible()
    expect(_said(page)).to_contain_text(f"Enter opens {CVE}")
    page.keyboard.press("Enter")
    expect(page).to_have_url(f"{base_url}/ui/vulnerabilities/{CVE}")
    expect(page.get_by_role("heading", level=1, name=CVE)).to_be_visible()
    expect(page.locator("#cve-unknown-feeds")).to_contain_text("never imported")  # no feed ran in this database
    # Enter at once, before the suggestions come, opens it too.
    page.keyboard.press("Control+k")
    page.keyboard.type("CVE-2099-7102")
    page.keyboard.press("Enter")
    expect(page).to_have_url(f"{base_url}/ui/vulnerabilities/CVE-2099-7102")
    expect(page.get_by_role("heading", level=1, name="CVE-2099-7102")).to_be_visible()
