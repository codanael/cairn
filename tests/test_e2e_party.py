"""End-to-end UI tests of organizations, teams and people (roadmap 2.1 and 2.2).

The harness of tests/test_e2e_sign_in.py (the app in oidc mode, a stub issuer on a second origin, a browser that may
only reach these two origins), as tests/test_e2e_rights.py uses it, with one more test user: `ada`, an administrator.
The demo data holds a few fictional organizations, teams and people. `ci/e2e` runs this file.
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
from playwright.sync_api import Page, expect

import test_e2e_sign_in
from test_e2e_sign_in import USERS, User, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url


@pytest.fixture(scope="module", autouse=True)
def admin_user() -> Iterator[None]:
    """`ada`, an administrator, for the stub issuer of this module only."""
    USERS["ada"] = User("sub-ada", "ada", "Ada Admin", ("admin",))
    try:
        yield
    finally:
        del USERS["ada"]


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return row[0]


def test_e2e_the_organization_tree_works_with_the_keyboard(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "rita")
    expect(page.get_by_role("banner")).to_contain_text("Rita Reader")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Organizations").click()
    expect(page.get_by_role("heading", level=1, name="Organizations")).to_be_visible()
    tree = page.get_by_role("tree", name="Organizations")
    group = tree.get_by_role("treeitem", name=re.compile(r"^Demo Group"))
    expect(group).to_have_attribute("aria-expanded", "true")
    expect(tree.get_by_role("treeitem", name=re.compile(r"^Demo IT"))).to_be_visible()
    expect(tree.get_by_role("treeitem", name=re.compile(r"^Demo Infrastructure"))).to_have_count(0)
    expect(page.get_by_role("link", name="New organization")).to_have_count(0)  # a risk manager only reads

    group.focus()
    page.keyboard.press("End")  # the last organization shown: Demo IT
    it = tree.get_by_role("treeitem", name=re.compile(r"^Demo IT"))
    expect(it).to_be_focused()
    page.keyboard.press("ArrowRight")  # opens it
    expect(it).to_have_attribute("aria-expanded", "true")
    expect(tree.get_by_role("treeitem", name=re.compile(r"^Demo Infrastructure"))).to_be_visible()
    page.keyboard.press("ArrowRight")  # to its first sub-organization
    apps = tree.get_by_role("treeitem", name=re.compile(r"^Demo Applications"))
    expect(apps).to_be_focused()
    expect(apps).to_have_attribute("aria-level", "3")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1, name="Demo Applications")).to_be_visible()
    expect(page.get_by_role("navigation", name="Belongs to")).to_contain_text("Demo IT")
    expect(page.get_by_role("link", name="Demo Billing team")).to_be_visible()
    expect(page.get_by_role("button", name="Deactivate")).to_have_count(0)
    expect(page.get_by_role("link", name="Edit", exact=True)).to_have_count(0)


def test_e2e_an_admin_creates_an_organization_a_team_and_a_person(
    page: Page, base_url: str, demo_database: str
) -> None:
    it_id = str(_scalar(demo_database, "select id from party.party where external_id = 'demo-org-it'"))
    sign_in_as(page, base_url, "ada")
    expect(page.get_by_role("banner")).to_contain_text("Ada Admin")

    page.goto(f"/ui/organizations/{it_id}")
    expect(page.get_by_role("heading", level=1, name="Demo IT")).to_be_visible()
    page.get_by_role("link", name="New sub-organization").click()
    expect(page.get_by_role("heading", level=1, name="New organization")).to_be_visible()
    expect(page.get_by_label("Belongs to")).to_have_value(it_id)
    page.get_by_label("Name").fill("E2E Security")
    page.get_by_label("Reason").fill("e2e party: new organization")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="E2E Security")).to_be_visible()

    page.get_by_role("link", name="New team").click()
    expect(page.get_by_role("heading", level=1, name="New team")).to_be_visible()
    page.get_by_label("Name").fill("E2E SOC team")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="E2E SOC team")).to_be_visible()
    expect(page.get_by_role("link", name="E2E Security")).to_be_visible()
    team_url = page.url

    page.get_by_role("navigation", name="Main").get_by_role("link", name="People").click()
    page.get_by_role("link", name="New person").click()
    page.get_by_label("Name", exact=True).fill("E2E Person")
    page.get_by_label("Email").fill("e2e.person@demo.invalid")
    page.get_by_label("Find by name").fill("Ada Sam")
    page.get_by_role("radio", name=re.compile(r"Ada Sample")).check()
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="E2E Person")).to_be_visible()
    expect(page.get_by_role("link", name="Ada Sample")).to_be_visible()  # the manager

    page.goto(team_url)
    page.get_by_label("Find by name").fill("E2E Pers")
    page.get_by_role("radio", name=re.compile(r"E2E Person")).check()
    page.get_by_label("Role").select_option("lead")
    page.get_by_role("button", name="Add", exact=True).click()
    members = page.get_by_role("table", name="Members of this team")
    expect(members.get_by_role("row", name=re.compile(r"E2E Person.*Lead"))).to_be_visible()
    history = page.get_by_role("table", name="History of this team, newest first")
    expect(history).to_contain_text("Added to a team")
    expect(history.get_by_role("cell", name="ada", exact=True).first).to_be_visible()

    who = _scalar(
        demo_database,
        "select cs.actor || ' ' || cs.origin from party.history h join cmdb.change_set cs on cs.id = h.change_set_id "
        "where h.entity = 'team_member' order by h.valid_from desc limit 1",
    )
    assert who == "ada ui"

    # Deactivate the person: gone from the list, back with "Show inactive".
    members.get_by_role("link", name="E2E Person").click()
    page.get_by_role("button", name="Deactivate").click()
    expect(page.get_by_role("button", name="Activate")).to_be_visible()
    page.get_by_role("link", name="All people").click()
    page.get_by_label("Name").fill("E2E")
    expect(page.get_by_text("Nobody matches.")).to_be_visible()
    page.get_by_label("Show inactive").check()
    expect(page.get_by_role("link", name="E2E Person")).to_be_visible()


def test_e2e_a_product_owner_reads_people_but_changes_nothing(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "ana")
    expect(page.get_by_role("banner")).to_contain_text("Ana Example")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="People").click()
    page.get_by_label("Name").fill("ben")
    page.get_by_role("link", name="Ben Example").click()
    expect(page.get_by_role("heading", level=1, name="Ben Example")).to_be_visible()
    # The items Ben has a role on through the team also link to it; they load later. Look in "Teams" only.
    teams = page.locator("h2:text-is('Teams') + ul")
    expect(teams.get_by_role("link", name="Demo Linux team")).to_be_visible()
    expect(page.get_by_role("link", name="Ada Sample")).to_be_visible()
    expect(page.get_by_role("link", name="Edit", exact=True)).to_have_count(0)
    # The page itself has no button for a reader (the shell has its own: "Sign out", the navigation groups).
    expect(page.get_by_role("main").get_by_role("button")).to_have_count(0)
    teams.get_by_role("link", name="Demo Linux team").click()
    expect(page.get_by_role("heading", level=1, name="Demo Linux team")).to_be_visible()
    expect(page.get_by_text("Add a member")).to_have_count(0)
    page.goto("/ui/people/new")
    expect(page.get_by_role("heading", level=1, name="Organizations")).to_be_visible()
