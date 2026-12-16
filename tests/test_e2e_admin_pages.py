"""End-to-end UI tests of the Administration pages (UX plan step U17).

- Access by organization opens on the task "Give access": a grant in 3 picks (who, organization, level) shows in the
  table and in the history; the two switches are in the part "Set-up", with their state.
- Rights by role: the classes are folded to the top level; a branch opens; the matrix still saves.
- Data model: five tabs in the address; the old links (`?class=`, `#rel-types`) still open the right part.
- Jobs: "failed or late" by default for an administrator, all jobs one click away, in the address.
- The item page links to the API log of the item, for those who may read the log.
- The Home of an administrator names the switches of access that are off.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in), as in tests/test_e2e_rights.py.
The users of this module are added for it only. Rows written here start with `e2e-admin`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import re
import uuid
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

NEW_USERS = {
    "ap-ada": User("sub-ap-ada", "ap-ada", "Ada Admin", ("admin",)),
    "ap-pia": User("sub-ap-pia", "ap-pia", "Pia Owner", ("product-owner",)),
}


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


def _execute(url: str, sql: str, *params: object) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(sql.encode(), params)


@pytest.fixture(scope="module", autouse=True)
def users() -> Iterator[None]:
    USERS.update(NEW_USERS)
    try:
        yield
    finally:
        for name in NEW_USERS:
            del USERS[name]


def _admin(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "ap-ada")
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()


def test_e2e_the_home_of_an_administrator_names_the_switches_of_access_that_are_off(page: Page, base_url: str) -> None:
    _admin(page, base_url)
    block = page.locator("#home-platform-access")
    expect(block.get_by_role("heading", level=3, name="Access by organization")).to_be_visible()
    expect(block).to_contain_text("The check of changes by organization is off")
    expect(block).to_contain_text("Reading by organization is off")
    block.get_by_role("link", name="Open the set-up of access").click()
    expect(page.get_by_role("heading", level=1, name="Access by organization")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="Set-up")).to_be_visible()
    expect(page.get_by_role("heading", level=3, name="Check of changes: off")).to_be_visible()


def test_e2e_an_administrator_gives_access_in_three_picks(page: Page, base_url: str, demo_database: str) -> None:
    health = str(_scalar(demo_database, "select id::text from party.party where external_id = 'demo-org-health'"))
    _admin(page, base_url)
    page.goto("/ui/access")
    expect(page.get_by_role("heading", level=1, name="Access by organization")).to_be_visible()
    form = page.get_by_role("form", name="Give access")
    # The task comes first, before the table of grants.
    first = page.locator("main section[id]").first
    expect(first).to_have_attribute("id", "give-access")

    # 1. Who
    expect(form.get_by_label("1. Who")).to_have_value("person")
    form.get_by_label("Find by name").fill("Gus")
    form.get_by_role("radio", name=re.compile(r"^Gus Dummy")).check()
    # 2. Organization
    form.get_by_label("2. Organization").select_option(health)
    # 3. Level, each with one line
    level = form.get_by_role("group", name="3. Level")
    expect(level.get_by_role("radio")).to_have_count(3)
    expect(level).to_contain_text("Sees the items of the organization")
    level.get_by_role("radio", name=re.compile(r"^Read")).check()
    form.get_by_label("Reason").fill("e2e-admin: Gus reads Health")
    form.get_by_role("button", name="Give access").click()
    expect(form.get_by_role("status")).to_have_text("The access is given.")

    table = page.get_by_role("table", name="Access by organization")
    row = table.get_by_role("row", name=re.compile(r"Gus Dummy"))
    expect(row).to_contain_text("Demo Health")
    expect(row.get_by_label("Access of Gus Dummy to Demo Health", exact=True)).to_have_value("read")
    changes = page.get_by_role("table", name="Recent changes of access, newest first")
    expect(changes.get_by_role("row", name=re.compile(r"Gus Dummy"))).to_contain_text("Given: Read")
    expect(changes).to_contain_text("e2e-admin: Gus reads Health")
    assert (
        _scalar(
            demo_database,
            "select g.level from rights.org_grant g join party.party p on p.id = g.party_id "
            "where p.external_id = 'demo-person-gus.dummy' and g.org_id = %s::uuid",
            health,
        )
        == "read"
    )


def test_e2e_the_matrix_is_folded_and_still_saves(page: Page, base_url: str, demo_database: str) -> None:
    _admin(page, base_url)
    page.goto("/ui/rights")
    expect(page.get_by_role("heading", level=2, name="Importer")).to_be_visible()
    expect(page.get_by_label("Importer, Host, Delete")).to_be_visible()
    expect(page.get_by_label("Importer, Server, Delete")).to_have_count(0)
    branch = page.get_by_role("button", name="Classes under Host, Importer")
    expect(branch).to_have_attribute("aria-expanded", "false")
    branch.click()
    expect(branch).to_have_attribute("aria-expanded", "true")
    cell = page.get_by_label("Importer, Server, Delete")
    expect(cell).to_have_value("")
    # A cell that keeps the right of the class above is quiet; one with its own right is not.
    expect(cell).to_have_class(re.compile(r"c-rights__inherited"))
    cell.select_option("yes")
    expect(cell).not_to_have_class(re.compile(r"c-rights__inherited"))
    page.get_by_label("Reason").fill("e2e-admin: importer deletes servers")
    page.get_by_role("button", name="Save the rights").click()
    expect(page.get_by_role("status").filter(has_text="The rights are saved.")).to_be_visible()
    changes = page.get_by_role("table", name="Recent changes of rights, newest first")
    expect(changes).to_contain_text("e2e-admin: importer deletes servers")
    with psycopg.connect(demo_database) as conn:
        row = conn.execute(
            b"select h.new_allowed from rights.class_right_history h join cmdb.change_set cs "
            b"on cs.id = h.change_set_id where cs.reason = 'e2e-admin: importer deletes servers'"
        ).fetchone()
    assert row == (True,)
    # "Open all classes" shows every class.
    page.get_by_role("button", name="Open all classes").click()
    expect(page.get_by_label("Importer, Virtual machine, Delete")).to_be_visible()


def test_e2e_the_data_model_has_tabs_and_its_old_links_hold(page: Page, base_url: str) -> None:
    _admin(page, base_url)
    page.goto("/ui/data-model?class=server")
    tabs = page.get_by_role("navigation", name="Parts of the data model")
    expect(tabs.get_by_role("link", name="Classes", exact=True)).to_have_attribute("aria-current", "page")
    tree = page.get_by_role("navigation", name="Classes")
    expect(tree.locator("a[aria-current=page]")).to_have_text("Server")
    expect(page.get_by_role("heading", level=2, name="Server")).to_be_visible()
    expect(page.get_by_role("button", name="Add a class under it")).to_be_visible()
    expect(page.get_by_role("button", name="Add an attribute")).to_have_count(0)

    tabs.get_by_role("link", name="Attributes", exact=True).click()
    expect(page).to_have_url(re.compile(r"/ui/data-model\?(?=.*tab=attributes)(?=.*class=server)"))
    expect(page.get_by_role("table", name="Attributes Server gets from the classes above it")).to_be_visible()
    expect(page.get_by_role("button", name="Add an attribute")).to_be_visible()
    # The tree keeps the tab.
    tree.get_by_role("link", name="Virtual machine", exact=True).click()
    expect(page).to_have_url(re.compile(r"(?=.*tab=attributes)(?=.*class=virtual_machine)"))
    expect(page.get_by_role("heading", level=2, name="Virtual machine")).to_be_visible()

    tabs.get_by_role("link", name="Relationship rules", exact=True).click()
    expect(page.get_by_role("table", name="Relationships allowed for Virtual machine")).to_be_visible()
    expect(page.get_by_role("button", name="Add a rule")).to_be_visible()

    tabs.get_by_role("link", name="Recent changes", exact=True).click()
    expect(page.get_by_role("heading", level=2, name="Recent changes")).to_be_visible()
    expect(tree).to_have_count(0)

    # Old links: a fragment opens its tab; `?class=` opens the class with its lifecycle rules.
    page.goto("/ui/data-model#rel-types")
    expect(tabs.get_by_role("link", name="Relationship types")).to_have_attribute("aria-current", "page")
    expect(page.locator("#rel-types + table")).to_be_visible()
    expect(page.get_by_role("button", name="Add a relationship type")).to_be_visible()
    page.goto("/ui/data-model?class=virtual_machine")
    expect(page.get_by_role("heading", level=2, name="Lifecycle")).to_be_visible()
    expect(tabs.get_by_role("link", name="Classes", exact=True)).to_have_attribute("aria-current", "page")


def test_e2e_jobs_open_on_failed_or_late_and_all_jobs_are_one_click_away(
    page: Page, base_url: str, demo_database: str
) -> None:
    _execute(
        demo_database,
        "insert into jobs.job (kind, created_by, state, attempts, error, finished_at) "
        "values ('e2e_admin.failed', 'test', 'failed', 3, 'e2e-admin: boom', now())",
    )
    _execute(
        demo_database,
        "insert into jobs.job (kind, created_by, state, attempts, finished_at, result) "
        "values ('e2e_admin.done', 'test', 'done', 1, now(), '{}')",
    )
    _execute(
        demo_database,
        "insert into jobs.job (kind, created_by, run_after) "
        "values ('e2e_admin.late', 'test', now() - interval '1 hour')",
    )
    _admin(page, base_url)
    page.goto("/ui/jobs")
    expect(page.get_by_role("heading", level=1, name="Jobs")).to_be_visible()
    expect(page.get_by_label("State")).to_have_value("attention")
    jobs = page.get_by_role("table", name="Recent jobs, newest first")
    expect(jobs.get_by_role("row", name=re.compile("e2e_admin.failed"))).to_contain_text("e2e-admin: boom")
    expect(jobs.get_by_role("row", name=re.compile("e2e_admin.late"))).to_contain_text("Waiting, late")
    expect(jobs.get_by_role("row", name=re.compile("e2e_admin.done"))).to_have_count(0)

    page.get_by_role("link", name="Show all jobs").click()
    expect(page).to_have_url(re.compile(r"/ui/jobs\?state=all"))
    expect(page.get_by_label("State")).to_have_value("all")
    expect(jobs.get_by_role("row", name=re.compile("e2e_admin.done"))).to_be_visible()
    page.get_by_role("link", name="Show only the jobs that failed or are late").click()
    expect(page).to_have_url(re.compile(r"/ui/jobs\?state=attention"))
    expect(jobs.get_by_role("row", name=re.compile("e2e_admin.done"))).to_have_count(0)


def test_e2e_the_item_page_links_to_the_api_calls_on_the_item(page: Page, base_url: str, demo_database: str) -> None:
    item = str(_scalar(demo_database, "select id::text from cmdb.ci where name = 'demo-app-portal'"))
    _execute(
        demo_database,
        "insert into audit.api_call (at, method, route, path_params, status, actor, origin, request_id, duration_ms) "
        "values (now(), 'PATCH', '/cis/{ci_id}', %s::jsonb, 200, 'e2e-admin-actor', 'api', %s, 3), "
        "(now(), 'PATCH', '/cis/{ci_id}', %s::jsonb, 200, 'e2e-admin-other', 'api', %s, 3)",
        json.dumps({"ci_id": item}),
        uuid.uuid4(),
        json.dumps({"ci_id": str(uuid.uuid4())}),
        uuid.uuid4(),
    )
    _admin(page, base_url)
    page.goto(f"/ui/cis/{item}?tab=activity")
    expect(page.get_by_role("heading", level=2, name="History")).to_be_visible()
    page.get_by_role("link", name="API calls on this item").click()
    expect(page.get_by_role("heading", level=1, name="API log")).to_be_visible()
    expect(page).to_have_url(re.compile(rf"/ui/api-log\?ci={item}"))
    expect(page.locator("#api-log-item")).to_contain_text("Only the calls on one item.")
    calls = page.get_by_role("table", name="Calls, newest first")
    expect(calls).to_contain_text("e2e-admin-actor")
    expect(calls).not_to_contain_text("e2e-admin-other")
    page.get_by_role("link", name="Back to the item").click()
    expect(page.get_by_role("heading", level=1, name="demo-app-portal")).to_be_visible()


def test_e2e_who_may_not_read_the_api_log_has_no_link_on_the_item(
    page: Page, base_url: str, demo_database: str
) -> None:
    item = str(_scalar(demo_database, "select id::text from cmdb.ci where name = 'demo-app-portal'"))
    sign_in_as(page, base_url, "ap-pia")
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()
    page.goto(f"/ui/cis/{item}?tab=activity")
    expect(page.get_by_role("heading", level=2, name="History")).to_be_visible()
    expect(page.get_by_role("table", name="History of this item, newest first")).to_be_visible()
    expect(page.get_by_role("link", name="API calls on this item")).to_have_count(0)
