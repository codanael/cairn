"""End-to-end UI tests of the functions of the top bar (UI overhaul step 9, ADR 0061).

Suggestions under "Find an item" with the keyboard, the Display menu (theme, row height, the "/" key), the theme
kept only once the person chose one, and the past-date control that opens Search at a date. The harness is the one of
tests/test_e2e_sign_in.py (a stub issuer, real sign-in), like tests/test_e2e_shell.py.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import re
from urllib.parse import unquote

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

from playwright.sync_api import Locator, Page, expect

import test_e2e_sign_in
from test_e2e_sign_in import open_item_list, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url


def _signed_in(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "ana")
    expect(page.get_by_role("banner")).to_contain_text("Ana Example")
    open_item_list(page)  # (UX plan U5: sign-in lands on Home)


def _storage(page: Page) -> list[int]:
    return list(page.evaluate("() => [localStorage.length, sessionStorage.length]"))


def _prefs(page: Page) -> dict[str, object]:
    raw = page.evaluate("() => localStorage.getItem('cairn.prefs')")
    return dict(json.loads(raw)) if raw else {}


def _theme(page: Page) -> str | None:
    value = page.evaluate("() => document.documentElement.getAttribute('data-theme')")
    return value if isinstance(value, str) else None


def _display(page: Page) -> Locator:
    return page.get_by_role("banner").get_by_role("button", name="Display", exact=True)


def test_e2e_suggestions_are_chosen_with_the_keyboard(page: Page, base_url: str) -> None:
    _signed_in(page, base_url)
    # A page of ana's profile, not Jobs (UX plan U2: short navigation per role).
    page.get_by_role("link", name="Dashboards").click()
    expect(page.get_by_role("heading", level=1, name="Dashboards")).to_be_visible()
    find = page.locator("#c-find")  # a searchbox, then a combobox once its suggestions are loaded
    find.click()
    find.press_sequentially("demo-app-bill")
    combobox = page.get_by_role("combobox", name="Find an item")
    expect(combobox).to_have_attribute("aria-expanded", "true")
    # UX plan step U8: the list holds groups (items, vulnerabilities, people and teams, pages, actions), so it is
    # named "Suggestions"; the items are its group "Items".
    listbox = page.get_by_role("listbox", name="Suggestions").get_by_role("group", name="Items")
    expect(listbox.get_by_role("option").first).to_contain_text("demo-app-billing")
    combobox.press("ArrowDown")
    first = listbox.get_by_role("option").first
    expect(first).to_have_attribute("aria-selected", "true")
    expect(combobox).to_have_attribute("aria-activedescendant", first.get_attribute("id") or "?")
    expect(combobox).to_be_focused()  # the focus stays in the field
    name = (first.locator(".c-combobox__name").text_content() or "").strip()
    combobox.press("Enter")
    expect(page.get_by_role("heading", level=1, name=name)).to_be_visible()
    expect(page).to_have_url(re.compile(r"/ui/cis/[0-9a-f-]{36}$"))
    expect(combobox).to_have_value("")
    expect(combobox).to_have_attribute("aria-expanded", "false")
    # Escape closes the list; Enter with no chosen suggestion opens the item list searched everywhere.
    combobox.press_sequentially("billing")
    expect(combobox).to_have_attribute("aria-expanded", "true")
    combobox.press("Escape")
    expect(combobox).to_have_attribute("aria-expanded", "false")
    combobox.press("Enter")
    expect(page).to_have_url(f"{base_url}/ui/?in=everywhere&q=billing")
    expect(page.get_by_label("Name, attributes or identifiers")).to_have_value("billing")
    assert _storage(page) == [0, 0]


def test_e2e_the_theme_applies_and_is_kept_only_after_a_choice(page: Page, base_url: str) -> None:
    _signed_in(page, base_url)
    assert _theme(page) == "light"
    display = _display(page)
    display.click()
    expect(display).to_have_attribute("aria-expanded", "true")
    menu = page.get_by_role("group", name="Display")
    expect(menu.get_by_role("radio", name="Light")).to_be_checked()
    expect(menu.get_by_role("radio", name="Compact rows")).to_be_checked()
    assert _storage(page) == [0, 0], "opening the menu keeps nothing"
    menu.get_by_role("radio", name="Dark").check()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    assert _prefs(page).get("theme") == "dark"
    background = page.evaluate("() => getComputedStyle(document.body).backgroundColor")
    page.reload()
    # Changed for UX plan U9: the list is at `/ui/?view=all` (see `open_item_list`), not the bare address, so the new
    # sign-in of the reload comes back to it, not to Home.
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    assert page.evaluate("() => getComputedStyle(document.body).backgroundColor") == background
    # A printed page is light: dark text on white paper.
    page.emulate_media(media="print")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    page.emulate_media(media="screen")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    # "System" follows the operating system.
    _display(page).click()
    page.get_by_role("group", name="Display").get_by_role("radio", name="System").check()
    page.emulate_media(color_scheme="light")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    page.emulate_media(color_scheme="dark")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    # Row height, from the same menu, is the one of the tables.
    page.get_by_role("group", name="Display").get_by_role("radio", name="Comfortable rows").check()
    assert _prefs(page).get("density") == "comfortable"
    expect(page.get_by_role("main").get_by_role("radio", name="Comfortable", exact=True)).to_be_checked()
    # Escape closes the menu and puts the focus back on its button.
    page.keyboard.press("Escape")
    expect(_display(page)).to_have_attribute("aria-expanded", "false")
    expect(_display(page)).to_be_focused()


def test_e2e_the_slash_key_goes_to_find_an_item_once_turned_on(page: Page, base_url: str) -> None:
    _signed_in(page, base_url)
    main = page.get_by_role("main")
    find = page.locator("#c-find")  # a searchbox, then a combobox once its suggestions are loaded
    main.focus()
    page.keyboard.press("/")
    expect(main).to_be_focused()  # off by default (WCAG 2.1.4)
    _display(page).click()
    switch = page.get_by_role("group", name="Display").get_by_role("checkbox", name="The / key goes to “Find an item”")
    expect(switch).not_to_be_checked()
    switch.check()
    assert _prefs(page).get("slashKey") is True
    page.keyboard.press("Escape")
    main.focus()
    page.keyboard.press("/")
    expect(find).to_be_focused()
    expect(find).to_have_value("")
    # In a field of the page, "/" is typed. The choice stays after a reload.
    page.goto("/ui/?in=everywhere")
    words = page.get_by_label("Name, attributes or identifiers")
    words.click()
    page.keyboard.press("/")
    expect(words).to_be_focused()
    expect(words).to_have_value("/")
    # Turned off again, the key does nothing.
    _display(page).click()
    page.get_by_role("group", name="Display").get_by_role("checkbox", name="The / key goes to “Find an item”").uncheck()
    page.keyboard.press("Escape")
    main.focus()
    page.keyboard.press("/")
    expect(main).to_be_focused()


def test_e2e_the_past_date_control_opens_search_at_that_date(page: Page, base_url: str) -> None:
    _signed_in(page, base_url)
    banner = page.get_by_role("banner")
    past = banner.get_by_role("button", name="Past date")
    expect(past).to_have_attribute("aria-expanded", "false")
    past.click()
    expect(past).to_have_attribute("aria-expanded", "true")
    day = banner.get_by_label("Day in the past")
    expect(day).to_be_focused()
    day.fill("2026-01-31")
    banner.get_by_role("button", name="Open").click()
    expect(page.get_by_role("heading", level=1, name="Search")).to_be_visible()
    assert '"at":"2026-01-31"' in unquote(page.url)
    expect(page.locator("#s-as-of")).to_contain_text("2026")
    expect(past).to_have_attribute("aria-expanded", "false")
    # The toolbar is one stop of the Tab key: "Sign out" first, then the arrows move between its buttons.
    sign_out = banner.get_by_role("button", name="Sign out")
    sign_out.focus()
    page.keyboard.press("ArrowLeft")
    expect(_display(page)).to_be_focused()
    page.keyboard.press("ArrowLeft")
    expect(past).to_be_focused()
    page.keyboard.press("Enter")
    expect(banner.get_by_label("Day in the past")).to_be_focused()
    page.keyboard.press("Escape")
    expect(past).to_have_attribute("aria-expanded", "false")
    expect(past).to_be_focused()
    assert _storage(page) == [0, 0]
