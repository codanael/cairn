"""End-to-end UI tests of the role `operator` (ADR 0066, question 2 of the UX plan).

An infrastructure engineer (role `operator`) signs in and gets the Editor profile: Home first, and the links of the
Editor navigation. They change a server, and they may not change an application: the item page of an application
has no "Edit" link and no "Delete". The rights come from the database (migration 0078); the UI only hides what the
API would refuse.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). The data is written in SQL on the
demo database; every item it writes has a name that starts with `e2e-op`.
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
from test_e2e_nav_by_role import ALL, SHORT
from test_e2e_sign_in import USERS, User, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

NEW_USERS = {"op-olaf": User("sub-op-olaf", "op-olaf", "Olaf Operator", ("operator",))}


@pytest.fixture(scope="module", autouse=True)
def users() -> Iterator[None]:
    USERS.update(NEW_USERS)
    try:
        yield
    finally:
        for name in NEW_USERS:
            del USERS[name]


def _id(url: str, name: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select id from cmdb.ci where name = %s and deleted_at is null", (name,)).fetchone()
    assert row is not None
    return str(row[0])


@pytest.fixture(scope="module")
def estate(demo_database: str) -> dict[str, str]:
    """A server e2e-op-srv and an application e2e-op-app, in the organization of demo-app-billing."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e operator')")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) "
            b"select k.id, v.name, 'active', (select c.org_id from cmdb.ci c where c.name = 'demo-app-billing') "
            b"from (values ('server', 'e2e-op-srv'), ('application', 'e2e-op-app')) v(cls, name) "
            b"join cmdb.ci_class k on k.code = v.cls"
        )
    return {"server": _id(demo_database, "e2e-op-srv"), "app": _id(demo_database, "e2e-op-app")}


def _open(page: Page, base_url: str, address: str, name: str) -> None:
    sign_in_as(page, base_url, "op-olaf")
    page.goto(address)
    expect(page.get_by_role("heading", level=1, name=name)).to_be_visible()
    expect(page.locator("main .c-loading")).to_have_count(0)


def test_e2e_an_operator_lands_on_home_with_the_editor_profile(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "op-olaf")
    expect(page.get_by_role("banner")).to_contain_text("Olaf Operator")
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/home")
    # The Editor blocks of Home (UX plan U7).
    expect(page.get_by_role("heading", level=2, name="Needs your action")).to_be_visible()
    # The links of the Editor profile: the same as a product owner's (nb-pia of tests/test_e2e_nav_by_role.py).
    nav = page.get_by_role("navigation", name="Main")
    expected = [label for label in ALL if label in SHORT["nb-pia"] and label != "API log"]
    expect(nav.locator("a.c-nav__link")).to_have_count(len(expected))
    assert [t.strip() for t in nav.locator("a.c-nav__link").all_inner_texts()] == expected


def test_e2e_an_operator_changes_a_server(page: Page, base_url: str, estate: dict[str, str]) -> None:
    _open(page, base_url, f"/ui/cis/{estate['server']}", "e2e-op-srv")
    page.get_by_role("link", name="Edit", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Edit e2e-op-srv")).to_be_visible()
    page.get_by_label("Name", exact=True).fill("e2e-op-srv-renamed")
    page.get_by_label("Reason").fill("e2e operator: server")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("heading", level=1, name="e2e-op-srv-renamed", exact=True)).to_be_visible()
    page.get_by_role("button", name="More", exact=True).click()
    expect(page.get_by_role("menuitem", name="Delete")).to_be_visible()


def test_e2e_an_operator_cannot_change_an_application(page: Page, base_url: str, estate: dict[str, str]) -> None:
    _open(page, base_url, f"/ui/cis/{estate['app']}", "e2e-op-app")
    expect(page.get_by_role("link", name="Edit", exact=True)).to_have_count(0)
    page.get_by_role("button", name="More", exact=True).click()
    expect(page.get_by_role("menuitem", name="See at a date")).to_be_visible()
    expect(page.get_by_role("menuitem", name="Delete")).to_have_count(0)
    page.keyboard.press("Escape")
    # Typing the address of the edit form leads back to the item page.
    item_url = page.url
    page.goto(f"{item_url}/edit")
    expect(page).to_have_url(item_url)
    expect(page.get_by_role("heading", level=1, name="e2e-op-app")).to_be_visible()
