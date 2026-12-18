"""End-to-end UI test of the page "Alerts before a date" (phase 7 step 10, ADR 0076).

An administrator opens the page from the Administration area, reads the seeded alert (off), turns it on, saves, and
finds it on after a reload. The harness is the one of tests/test_e2e_sign_in.py. The user is `da-ada`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

from collections.abc import Iterator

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

pytestmark = pytest.mark.xdist_group("e2e_date_alerts")


@pytest.fixture(scope="module", autouse=True)
def users() -> Iterator[None]:
    USERS["da-ada"] = User("sub-da-ada", "da-ada", "Ada Admin", ("admin",))
    try:
        yield
    finally:
        del USERS["da-ada"]


def test_e2e_an_administrator_turns_on_a_seeded_alert(page: Page, base_url: str, demo_database: str) -> None:
    sign_in_as(page, base_url, "da-ada")
    page.goto("/ui/administration")
    page.get_by_role("link", name="Alerts before a date", exact=True).first.click()
    expect(page.get_by_role("heading", level=1, name="Alerts before a date")).to_be_visible()
    expect(page).to_have_title("Alerts before a date · Cairn")
    row = page.locator("#alerts tbody tr").filter(has_text="end-of-support")
    expect(row).to_contain_text("90, 30, 7 days")
    expect(row).to_contain_text("Off")

    page.locator("#change-end-of-support").click()
    page.locator("#ac-enabled").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_role("status").filter(has_text="is saved.")).to_be_visible()

    page.reload()
    expect(page.locator("#alerts tbody tr").filter(has_text="end-of-support")).to_contain_text("On")
    with psycopg.connect(demo_database) as conn:
        rows = conn.execute(b"select enabled from notify.date_alert where code = 'end-of-support'").fetchall()
    assert rows == [(True,)]
