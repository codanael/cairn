"""End-to-end UI tests of the API log (roadmap 1.4): the page for administrators and the RSSI, and its filters.

The harness of tests/test_e2e_sign_in.py (the app in oidc mode, a stub issuer on a second origin, a browser that may
only reach these two origins), with two more test users: `ada`, an administrator, and `rosa`, the RSSI. A call
without a token is sent by the test itself, not by the browser. `ci/e2e` runs this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import time
import urllib.error
import urllib.request
from collections.abc import Iterator

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_sign_in
from test_e2e_sign_in import USERS, User, open_item_list, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url


@pytest.fixture(scope="module", autouse=True)
def log_readers() -> Iterator[None]:
    """`ada`, an administrator, and `rosa`, the RSSI, for the stub issuer of this module only."""
    USERS["ada"] = User("sub-ada", "ada", "Ada Admin", ("admin",))
    USERS["rosa"] = User("sub-rosa", "rosa", "Rosa Security", ("rssi",))
    try:
        yield
    finally:
        del USERS["ada"], USERS["rosa"]


def _count(url: str, sql: str, *params: object) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return int(row[0])


def _wait_for_log(url: str, where: str, *params: object) -> None:
    """The log is written just after the response: wait until the call is there."""
    deadline = time.monotonic() + 10
    sql = f"select count(*) from audit.api_call where {where}"  # noqa: S608 (constant test SQL)
    while _count(url, sql, *params) == 0:
        assert time.monotonic() < deadline, f"no call in the log where {where}"
        time.sleep(0.05)


def _post_without_token(base_url: str, path: str) -> int:
    request = urllib.request.Request(base_url + path, data=b"{}", method="POST")  # noqa: S310 (http on loopback)
    request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:  # noqa: S310
            return int(reply.status)
    except urllib.error.HTTPError as exc:
        return exc.code


def test_e2e_a_product_owner_has_no_api_log(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "ana")
    expect(page.get_by_role("banner")).to_contain_text("Ana Example")
    nav = page.get_by_role("navigation", name="Main")
    # Only the rights hide a link now (UX plan U2: short navigation per role).
    nav.get_by_role("switch", name="All pages").click()
    expect(nav.get_by_role("link", name="Jobs")).to_be_visible()
    expect(nav.get_by_role("link", name="API log")).to_have_count(0)
    page.goto("/ui/api-log")
    # Changed for UX plan step U9: the item list opens "My items" for an editor, so Ana's list shows no demo item.
    expect(page.get_by_role("button", name="View: My items")).to_be_visible()
    expect(page.get_by_role("heading", level=1, name="API log")).to_have_count(0)


def test_e2e_an_admin_sees_their_change_and_a_refused_call(page: Page, base_url: str, demo_database: str) -> None:
    sign_in_as(page, base_url, "ada")
    open_item_list(page)  # (UX plan U5: sign-in lands on Home)
    expect(page.get_by_role("banner")).to_contain_text("Ada Admin")
    page.get_by_role("link", name="New configuration item").click()
    label = _label(demo_database)
    page.get_by_label("Class").select_option(label=label)
    page.get_by_label("Name", exact=True).fill("e2e-api-log-app")
    page.get_by_label("Reason").fill("e2e api log")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="e2e-api-log-app", exact=True)).to_be_visible()
    change_set = _count(demo_database, "select id from cmdb.change_set where reason = 'e2e api log'")
    _wait_for_log(demo_database, "change_set_id = %s", change_set)
    assert _post_without_token(base_url, "/relationships") == 401
    _wait_for_log(demo_database, "route = '/relationships' and status = 401")

    # (UX plan U3: set-up pages in the Administration area)
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Administration", exact=True).click()
    page.get_by_role("navigation", name="Main").get_by_role("link", name="API log").click()
    expect(page.get_by_role("heading", level=1, name="API log")).to_be_visible()
    calls = page.get_by_role("table", name="Calls, newest first")
    mine = calls.get_by_role("row").filter(has_text="POST /cis").filter(has_text=str(change_set))
    expect(mine).to_contain_text("ada")
    expect(mine).to_contain_text("201")
    expect(mine).to_contain_text("Web UI")

    page.get_by_label("Result").select_option(label="Refused (401 or 403)")
    page.get_by_role("button", name="Show").click()
    expect(page).to_have_url(f"{base_url}/ui/api-log?result=refused")
    refused = calls.get_by_role("row").filter(has_text="POST /relationships")
    expect(refused).to_contain_text("401")
    expect(calls.get_by_role("row").filter(has_text="POST /cis")).to_have_count(0)

    page.get_by_label("Who").fill("ada")
    page.get_by_label("Result").select_option(label="All results")
    page.get_by_role("button", name="Show").click()
    expect(calls.get_by_role("row").filter(has_text=str(change_set))).to_have_count(1)
    expect(calls.get_by_role("row").filter(has_text="POST /relationships")).to_have_count(0)


def _label(url: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select label from cmdb.ci_class where code = 'application'").fetchone()
    assert row is not None
    return str(row[0])


def test_e2e_the_rssi_reads_the_log(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "rosa")
    expect(page.get_by_role("banner")).to_contain_text("Rosa Security")
    # "All pages" first: a link outside the profile (UX plan U2: short navigation per role).
    page.get_by_role("navigation", name="Main").get_by_role("switch", name="All pages").click()
    page.get_by_role("navigation", name="Main").get_by_role("link", name="API log").click()
    expect(page.get_by_role("heading", level=1, name="API log")).to_be_visible()
    expect(page.get_by_label("From (UTC)")).to_be_visible()
    expect(
        page.get_by_role("table", name="Calls, newest first").or_(page.get_by_text("No calls match."))
    ).to_be_visible()
