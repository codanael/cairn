"""End-to-end UI tests of "To do" and of the Home of Data care (UX plan step U15).

A person of Data care (role `importer`) lands on Home with the "To do" counts as a row of number links, then "Runs that
need you" and "Sources with no recent successful run". Each number opens the page of today with the same things: the
number equals the rows of that page. "To do" is the first link of their navigation; its rows link to the same pages,
and nothing is decided there. Sync runs opens on the filter "Needs action" (waiting, held, failed and the newest of its
source) for them, in the address, with "all" one click away. A run page starts with one sentence. An administrator gets
"Platform" after the Data care blocks. Everything works from the keyboard.

The harness is the one of tests/test_e2e_home.py (tests/test_e2e_sign_in.py: a stub issuer, real sign-in). The data is
written in SQL on the demo database; every source it writes has a code that starts with `e2e-td`.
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
    "td-ivy": User("sub-td-ivy", "td-ivy", "Ivy Importer", ("importer",)),
    "td-ada": User("sub-td-ada", "td-ada", "Ada Admin", ("admin",)),
}
DATA_CARE = ["To do", "Runs that need you", "Sources with no recent successful run"]
HELD = "more than 10% of the records are missing"


@pytest.fixture(scope="module", autouse=True)
def users() -> Iterator[None]:
    USERS.update(NEW_USERS)
    try:
        yield
    finally:
        for name in NEW_USERS:
            del USERS[name]


@pytest.fixture(scope="module")
def estate(demo_database: str) -> dict[str, int]:
    """Two sources of the organization of demo-app-billing: e2e-td-hold has a run held by the safety stop (with 1,204
    records), e2e-td-fail an older failed run, a run done and a newest failed run. Three records wait for review (and
    have no item, so they are to link too). A data quality run found 5 errors."""
    runs: dict[str, int] = {}
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e todo')")
        org = b"(select c.org_id from cmdb.ci c where c.name = 'demo-app-billing')"
        conn.execute(
            b"insert into recon.source (code, label, kind, org_id, roles) values "
            b"('e2e-td-hold', 'E2E vCenter Paris', 'push', " + org + b", '{importer}'), "
            b"('e2e-td-fail', 'E2E Servers CSV', 'push', " + org + b", '{importer}')"
        )
        for name, code, state, stop, message in (
            ("old-failed", "e2e-td-fail", "failed", None, "the counts do not match"),
            ("done", "e2e-td-fail", "done", None, None),
            ("failed", "e2e-td-fail", "failed", None, "the source stopped sending"),
            ("held", "e2e-td-hold", "planned", HELD, None),
        ):
            row = conn.execute(
                b"insert into recon.run (source_id, state, stop_reason, message, run_as_roles, started_by, received, "
                b"counts) select s.id, %s, %s, %s, '{importer}', 'e2e', '{\"vm\": 1204}', "
                b'\'{"records": 1204, "create": 12, "update": 40, "missing": 3}\' '
                b"from recon.source s where s.code = %s returning id",
                (state, stop, message, code),
            ).fetchone()
            assert row is not None
            runs[name] = int(str(row[0]))
        for key in ("e2e-td-vm-1", "e2e-td-vm-2", "e2e-td-vm-3"):
            conn.execute(
                b"insert into recon.source_record (source_id, record_type, external_key, payload, payload_hash, "
                b"first_seen_run, last_seen_run, last_changed_run, status) "
                b"select s.id, 'vm', %s, '{}'::jsonb, sha256(%s::bytea), %s, %s, %s, 'unmatched' "
                b"from recon.source s where s.code = 'e2e-td-hold'",
                (key, key.encode(), runs["held"], runs["held"], runs["held"]),
            )
    return runs


def _block(page: Page, heading: str) -> Locator:
    return page.get_by_role("main").locator("section").filter(has=page.get_by_role("heading", level=2, name=heading))


def _home(page: Page, base_url: str, user: str) -> None:
    sign_in_as(page, base_url, user)
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()
    expect(page.locator("main .c-loading")).to_have_count(0)


def _tile(page: Page, kind: str) -> Locator:
    return page.locator(f"#home-todo-tiles [data-tile={kind}] .c-tile__value a")


def _nav(page: Page) -> Locator:
    return page.get_by_role("navigation", name="Main")


def _count(tile: Locator) -> int:
    return int(tile.inner_text().replace(",", ""))


def test_e2e_data_care_lands_on_home_with_the_to_do_counts_first(
    page: Page, base_url: str, estate: dict[str, int]
) -> None:
    _home(page, base_url, "td-ivy")
    main = page.get_by_role("main")
    headings = [t.strip() for t in main.get_by_role("heading", level=2).all_inner_texts()]
    assert headings[:3] == DATA_CARE, headings
    assert "Platform" not in headings
    expect(_tile(page, "runs")).to_have_attribute("href", "/ui/sync-runs?state=needs_action")
    # The demo estate has runs of its own: at least the held run and the newest failed one; never the older failure.
    assert _count(_tile(page, "runs")) >= 2
    runs = _block(page, "Runs that need you")
    expect(runs.get_by_role("link", name=f"Run {estate['held']} of E2E vCenter Paris")).to_be_visible()
    expect(runs).to_contain_text("1,204 records · held by the safety stop")
    expect(runs.get_by_role("link", name=f"Run {estate['failed']} of E2E Servers CSV")).to_be_visible()
    expect(runs.get_by_role("link", name=f"Run {estate['old-failed']} of E2E Servers CSV")).to_have_count(0)
    expect(page.get_by_role("alert")).to_have_count(0)


def test_e2e_each_number_opens_the_page_with_the_same_count(page: Page, base_url: str, estate: dict[str, int]) -> None:
    _home(page, base_url, "td-ivy")
    review = _count(_tile(page, "review"))
    assert review >= 3
    _tile(page, "review").click()
    expect(page.get_by_role("heading", level=1, name="Records to review")).to_be_visible()
    expect(page.locator("#review tbody tr")).to_have_count(review)
    page.go_back()
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()
    runs = _count(_tile(page, "runs"))
    _tile(page, "runs").click()
    expect(page.get_by_role("heading", level=1, name="Sync runs")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/ui/sync-runs\?state=needs_action$"))
    expect(page.locator("#sync-runs tbody tr")).to_have_count(runs)


def test_e2e_to_do_is_first_in_the_navigation_and_links_to_the_pages(
    page: Page, base_url: str, estate: dict[str, int]
) -> None:
    _home(page, base_url, "td-ivy")
    links = _nav(page).locator("a.c-nav__link")
    expect(links.first).to_have_text("To do")
    for gone in ("Records to review", "Records to link", "Duplicates"):
        expect(_nav(page).get_by_role("link", name=gone, exact=True)).to_have_count(0)
    _nav(page).get_by_role("link", name="To do", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="To do")).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/todo")
    table = page.locator("#todo-table")
    rows = table.locator("tbody tr")
    expect(rows).to_have_count(5)
    expect(rows.locator("th")).to_have_text(
        ["Runs that need you", "Records to review", "Records to link", "Possible duplicates", "Data quality errors"]
    )
    expect(page.locator("#todo-run-list")).to_contain_text(f"Run {estate['held']} of E2E vCenter Paris")
    # Nothing is decided on To do: no button in the page.
    expect(page.get_by_role("main").get_by_role("button")).to_have_count(0)
    link = rows.filter(has_text="Records to link")
    count = int(link.locator("td.number").inner_text().replace(",", ""))
    link.get_by_role("link", name="Records to link").click()
    expect(page.get_by_role("heading", level=1, name="Records to link")).to_be_visible()
    expect(page.get_by_role("button", name="Ignore e2e-td-vm-1")).to_be_visible()
    assert count >= 3
    expect(page.locator("#records-to-link > tbody > tr")).to_have_count(count)


def test_e2e_sync_runs_opens_on_needs_action_and_all_is_one_click_away(
    page: Page, base_url: str, estate: dict[str, int]
) -> None:
    _home(page, base_url, "td-ivy")
    _nav(page).get_by_role("link", name="Sync runs", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Sync runs")).to_be_visible()
    expect(page.get_by_label("State")).to_have_value("needs_action")
    table = page.locator("#sync-runs")
    expect(table.get_by_role("link", name=f"Run {estate['held']}", exact=True)).to_be_visible()
    expect(table.get_by_role("link", name=f"Run {estate['failed']}", exact=True)).to_be_visible()
    expect(table.get_by_role("link", name=f"Run {estate['done']}", exact=True)).to_have_count(0)
    expect(table.get_by_role("link", name=f"Run {estate['old-failed']}", exact=True)).to_have_count(0)
    page.get_by_role("link", name="Show all runs").click()
    expect(page).to_have_url(re.compile(r"/ui/sync-runs\?state=all$"))
    expect(page.get_by_label("State")).to_have_value("all")
    expect(table.get_by_role("link", name=f"Run {estate['done']}", exact=True)).to_be_visible()
    expect(table.get_by_role("link", name=f"Run {estate['old-failed']}", exact=True)).to_be_visible()
    # The run page starts with one sentence.
    table.get_by_role("link", name=f"Run {estate['held']}", exact=True).click()
    expect(page.get_by_role("heading", level=1, name=f"Run {estate['held']} of E2E vCenter Paris")).to_be_visible()
    expect(page.locator("#run-summary")).to_have_text(
        f"1,204 records: 12 to create, 40 to change, 3 missing. Held: {HELD}."
    )
    expect(page.get_by_role("button", name=f"Cancel run {estate['held']}")).to_be_visible()


def test_e2e_the_links_to_every_run_keep_every_run(page: Page, base_url: str, estate: dict[str, int]) -> None:
    """Review of U15: a link that means "all runs" (the page of a source, the way back from a run) names `state=all`,
    or Sync runs would open on "Needs action" for Data care."""
    _home(page, base_url, "td-ivy")
    page.goto(f"{base_url}/ui/sources/e2e-td-fail")
    expect(page.get_by_role("heading", level=1, name="E2E Servers CSV")).to_be_visible()
    page.get_by_role("link", name="All runs of this source, with their records").click()
    expect(page.get_by_role("heading", level=1, name="Sync runs")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/ui/sync-runs\?source=e2e-td-fail&state=all$"))
    expect(page.get_by_label("State")).to_have_value("all")
    table = page.locator("#sync-runs")
    expect(table.locator("tbody tr")).to_have_count(3)
    for name in ("failed", "done", "old-failed"):
        expect(table.get_by_role("link", name=f"Run {estate[name]}", exact=True)).to_be_visible()
    table.get_by_role("link", name=f"Run {estate['done']}", exact=True).click()
    expect(page.get_by_role("heading", level=1, name=f"Run {estate['done']} of E2E Servers CSV")).to_be_visible()
    page.get_by_role("link", name="← All sync runs").click()
    expect(page).to_have_url(re.compile(r"/ui/sync-runs\?state=all$"))
    expect(page.get_by_label("State")).to_have_value("all")
    expect(table.get_by_role("link", name=f"Run {estate['old-failed']}", exact=True)).to_be_visible()


def test_e2e_each_number_link_is_named_by_what_it_counts(page: Page, base_url: str, estate: dict[str, int]) -> None:
    """Review of U15: a number link of Home is named by its label and its number ("Records to review 3"), not by the
    number alone."""
    _home(page, base_url, "td-ivy")
    review = _count(_tile(page, "review"))
    expect(page.get_by_role("link", name=f"Records to review {review:,}", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name=re.compile(r"^Runs that need you \d+$"))).to_have_count(1)


def test_e2e_an_administrator_gets_platform_after_the_data_care_blocks(
    page: Page, base_url: str, estate: dict[str, int]
) -> None:
    _home(page, base_url, "td-ada")
    headings = [t.strip() for t in page.get_by_role("main").get_by_role("heading", level=2).all_inner_texts()]
    assert headings[:4] == [*DATA_CARE, "Platform"], headings
    platform = _block(page, "Platform")
    expect(platform).to_contain_text("in the last 24 hours")
    expect(platform.get_by_role("link", name="Open the failed jobs")).to_have_attribute("href", "/ui/jobs?state=failed")
    expect(platform.get_by_role("link", name="Open the feeds")).to_be_visible()
    expect(_nav(page).locator("a.c-nav__link").first).to_have_text("To do")


def test_e2e_to_do_works_from_the_keyboard(page: Page, base_url: str, estate: dict[str, int]) -> None:
    _home(page, base_url, "td-ivy")
    first = _tile(page, "runs")
    first.focus()
    expect(first).to_be_focused()
    page.keyboard.press("Tab")
    expect(_tile(page, "review")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1, name="Records to review")).to_be_visible()
    expect(page.locator("#review tbody tr").first).to_be_visible()
