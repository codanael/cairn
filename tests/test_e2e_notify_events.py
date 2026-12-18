"""End-to-end UI tests of the page "Events" (phase 7 step 4, ADR 0070).

An item is added, then gets a note, in SQL on the demo database; one pass of the collector (`notify.collect`, what
the job notify.pump runs) makes their events. An administrator opens "Events" from the Administration area: the
newest events come first, each with its item as a link; the type filter keeps one type and stays in the address;
the link of an item opens its page. A product owner has no link to the page in the navigation.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). The item is named `e2e-ne-app`.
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
from test_notify_triggers import listen_to_everything

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

pytestmark = pytest.mark.xdist_group("e2e_notify_events")


@pytest.fixture(scope="module", autouse=True)
def administrator() -> Iterator[None]:
    """`ne-ada`, an administrator, for the stub issuer of this module only."""
    USERS["ne-ada"] = User("sub-ne-ada", "ne-ada", "Ada Admin", ("admin",))
    try:
        yield
    finally:
        del USERS["ne-ada"]


@pytest.fixture(scope="module")
def item(demo_database: str) -> str:
    """e2e-ne-app, an application in the organization of demo-app-billing, with a note; then one pass of the
    collector makes the events of every pending change (the demo estate and these two). Since migration 0084 an event
    is built only when an enabled trigger listens to it: one listens to every type first."""
    listen_to_everything(demo_database)
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e-writer', 'Item for an e2e test', null, null, 'ui')")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) "
            b"select k.id, 'e2e-ne-app', 'active', (select c.org_id from cmdb.ci c where c.name = 'demo-app-billing') "
            b"from cmdb.ci_class k where k.code = 'application' returning id"
        ).fetchone()
        assert row is not None
        conn.commit()
        conn.execute(b"select cmdb.begin_change('e2e-writer', 'A note', null, null, 'ui')")
        conn.execute(b"select collab.add_note(%s, 'Checked the disks', null)", (row[0],))
        conn.commit()
        done = conn.execute(b"select notify.collect(100000)").fetchone()
    assert done is not None and done[0]["by_type"].get("note.added", 0) >= 1, done
    return str(row[0])


def test_e2e_an_administrator_reads_the_events_and_filters_them(page: Page, base_url: str, item: str) -> None:
    sign_in_as(page, base_url, "ne-ada")
    page.goto("/ui/administration")
    page.get_by_role("link", name="Events", exact=True).first.click()
    expect(page.get_by_role("heading", level=1, name="Events")).to_be_visible()
    expect(page).to_have_title("Events · Cairn")

    table = page.get_by_role("table", name="Events, newest first")
    first = table.get_by_role("row").nth(1)
    expect(first).to_contain_text("Note added")
    expect(first).to_contain_text("e2e-writer")
    expect(first).to_contain_text("Web UI")
    second = table.get_by_role("row").nth(2)
    expect(second).to_contain_text("Item created")
    expect(second.get_by_role("link", name="e2e-ne-app")).to_have_attribute("href", f"/ui/cis/{item}")

    page.get_by_label("Type").select_option(label="Note added")
    page.get_by_role("button", name="Show", exact=True).click()
    expect(page).to_have_url(re.compile(r"/ui/events\?type=note\.added$"))
    expect(table.get_by_role("row").nth(1)).to_contain_text("e2e-ne-app")
    # Wait for the filtered list: a snapshot of the cells (`.all()`) could be taken from the list before the filter.
    expect(table.locator("tbody tr td:nth-child(2)").filter(has_not_text="Note added")).to_have_count(0)

    table.get_by_role("link", name="e2e-ne-app").first.click()
    expect(page.get_by_role("heading", level=1, name="e2e-ne-app")).to_be_visible()


def test_e2e_a_product_owner_has_no_link_to_the_events(page: Page, base_url: str, item: str) -> None:
    sign_in_as(page, base_url, "ana")
    page.goto("/ui/")
    expect(page.get_by_role("navigation", name="Main")).to_be_visible()
    expect(page.get_by_role("navigation", name="Main").get_by_role("link", name="Events", exact=True)).to_have_count(0)
