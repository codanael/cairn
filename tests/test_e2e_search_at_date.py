"""End-to-end UI tests, phase 6 step 10: search and export at a past date (roadmap 6.5, ADR 0057).

Same harness as tests/test_e2e_ui.py (module scope: this file gets its own database, server and browser). The item
is written here with names that start with `e2e-asof-`; its first version is moved 20 days back in the history (the
history is written by triggers with the clock of the database; the owner of the tables may change it in a test).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import csv
import io
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_ui

demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

QUERY = {"v": 1, "text": "e2e-asof"}
TEN_DAYS_AGO = (datetime.now(UTC) - timedelta(days=10)).replace(hour=12, minute=0, second=0, microsecond=0)


@pytest.fixture(scope="module", autouse=True)
def renamed_server(demo_database: str) -> str:
    """A server `e2e-asof-old`, renamed `e2e-asof-new`; the old name was valid from 20 days ago until now."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Search at a date e2e test', gen_random_uuid(), null)")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle) select k.id, 'e2e-asof-old', 'active' "
            b"from cmdb.ci_class k where k.code = 'server' returning id"
        ).fetchone()
    assert row is not None
    ci = str(row[0])
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Search at a date e2e test', gen_random_uuid(), null)")
        conn.execute(b"update cmdb.ci set name = 'e2e-asof-new' where id = %s", (ci,))
    with psycopg.connect(demo_database) as conn:
        conn.execute(
            b"update cmdb.ci_history set valid_from = valid_from - interval '20 days' "
            b"where ci_id = %s and row_version = 1",
            (ci,),
        )
    return ci


def _search_page(page: Page) -> None:
    page.goto(f"/ui/search?query={quote(json.dumps(QUERY, separators=(',', ':')))}")
    expect(page.get_by_role("table").get_by_role("link", name="e2e-asof-new", exact=True)).to_be_visible()


def test_e2e_search_as_of_a_date_opens_the_item_then_and_goes_back_to_today(page: Page, renamed_server: str) -> None:
    _search_page(page)
    page.get_by_label("As of").fill(TEN_DAYS_AGO.strftime("%Y-%m-%dT%H:%M:%S"))
    page.get_by_role("button", name="Search", exact=True).click()
    expect(page).to_have_url(re.compile(r"%22at%22"))
    expect(page.locator("#s-as-of")).to_contain_text("The CMDB as it was on")
    expect(page.locator("#s-sentence")).to_contain_text("as they were on")
    table = page.get_by_role("table")
    expect(table.get_by_role("link", name="e2e-asof-old", exact=True)).to_be_visible()
    expect(table.get_by_role("link", name="e2e-asof-new", exact=True)).to_have_count(0)

    # The address keeps the date: a reload shows the same search.
    page.reload()
    expect(page.locator("#s-as-of")).to_contain_text("The CMDB as it was on")
    expect(page.get_by_label("As of")).not_to_have_value("")

    # An item of the list opens as it was then.
    page.get_by_role("table").get_by_role("link", name="e2e-asof-old", exact=True).click()
    expect(page).to_have_url(re.compile(rf"/ui/cis/{renamed_server}/at\?at="))
    expect(page.get_by_role("heading", level=1, name="e2e-asof-old", exact=True)).to_be_visible()
    page.go_back()

    page.get_by_role("button", name="Back to today").click()
    expect(page.locator("#s-as-of")).to_have_count(0)
    expect(page.get_by_role("table").get_by_role("link", name="e2e-asof-new", exact=True)).to_be_visible()
    expect(page.get_by_label("As of")).to_have_value("")


def test_e2e_export_as_of_a_date(page: Page, tmp_path: Path) -> None:
    query = {**QUERY, "at": TEN_DAYS_AGO.isoformat().replace("+00:00", "Z"), "columns": ["name", "class"]}
    page.goto(f"/ui/search?query={quote(json.dumps(query, separators=(',', ':')))}")
    expect(page.get_by_role("table").get_by_role("link", name="e2e-asof-old", exact=True)).to_be_visible()
    page.get_by_role("button", name="Export", exact=True).click()
    panel = page.get_by_role("form", name="Export the items")
    with page.expect_download() as info:
        panel.get_by_role("button", name="Download").click()
    download = info.value
    assert download.suggested_filename == f"cairn-items-{TEN_DAYS_AGO.date().isoformat()}.csv"
    saved = tmp_path / download.suggested_filename
    download.save_as(saved)
    rows = list(csv.reader(io.StringIO(saved.read_bytes().decode("utf-8")[1:], newline="")))
    assert rows == [["name", "class"], ["e2e-asof-old", "server"]]


def test_e2e_a_contact_condition_as_of_a_date_is_refused_in_words(page: Page) -> None:
    query = {**QUERY, "at": "2026-01-01", "where": {"contact": "owner"}}
    page.goto(f"/ui/search?query={quote(json.dumps(query, separators=(',', ':')))}")
    expect(page.get_by_role("alert")).to_contain_text("not kept as of a date")
