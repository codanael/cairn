"""End-to-end UI tests, phase 6 step 6: saved searches and favourites (design section 3.2, ADR 0055).

Plan: docs/e2e-ui-test-plan.md. Same harness as tests/test_e2e_ui.py (sign-in off, the demo estate); the
module-scoped fixtures give this file its own database. A person runs a search, saves it with "Save this search",
opens it from the link, stars it, finds it under "Starred searches" on Home (the item list has no block "My searches"
since UX plan U19), downloads its file, renames and deletes it. A search that names an attribute that is gone shows
"Needs a fix" in the list and says what is wrong on its page. `ci/e2e` runs this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import csv
import io
import json
import re
from pathlib import Path
from urllib.parse import quote

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect
from psycopg.types.json import Jsonb

import test_e2e_ui

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

QUERY = {"v": 1, "class": "server", "columns": ["name", "class"], "sort": [{"field": "name", "dir": "asc"}]}


def _servers(url: str) -> list[str]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select c.name from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "
            b"where k.code = 'server' and c.deleted_at is null "
            b"and c.lifecycle not in (select code from cmdb.lifecycle_state where is_obsolete) "
            b"order by lower(c.name), c.id"
        ).fetchall()
    return [str(r[0]) for r in rows]


def test_e2e_save_a_search_star_it_find_it_on_the_list_export_rename_and_delete_it(
    page: Page, demo_database: str, tmp_path: Path
) -> None:
    servers = _servers(demo_database)
    assert len(servers) >= 2
    page.goto(f"/ui/search?query={quote(json.dumps(QUERY, separators=(',', ':')))}")
    expect(page.get_by_text(re.compile(r"Showing 1–\d+ of \d+"))).to_be_visible()

    toggle = page.get_by_role("button", name="Save this search")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.click()
    form = page.get_by_role("form", name="Save this search")
    form.get_by_label("Name").fill("Servers by name")
    form.get_by_label("Description").fill("For the e2e test")
    expect(form.get_by_role("radio", name="Only me")).to_be_checked()
    form.get_by_role("button", name="Save").click()
    link = page.get_by_role("status").get_by_role("link", name="Servers by name")
    expect(link).to_be_visible()
    link.click()

    # The page of the search: its items now, its export address, and the link back to the filter.
    expect(page).to_have_url(re.compile(r"/ui/saved-searches/servers-by-name$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Servers by name")
    expect(page.get_by_text(f"Showing 1–{len(servers)} of {len(servers)}")).to_be_visible()
    first_column = page.locator("tbody tr th")
    expect(first_column.first).to_have_text(servers[0])
    expect(page.get_by_text("/saved-queries/servers-by-name/export?format=csv")).to_be_visible()
    edit = page.get_by_role("link", name="Edit the filter")
    assert "query=" in (edit.get_attribute("href") or "")

    with page.expect_download() as info:
        page.get_by_role("form", name="Export the items").get_by_role("button", name="Download").click()
    download = info.value
    assert re.fullmatch(r"cairn-servers-by-name-\d{4}-\d{2}-\d{2}\.csv", download.suggested_filename)
    saved = tmp_path / download.suggested_filename
    download.save_as(saved)
    rows = list(csv.reader(io.StringIO(saved.read_bytes().decode("utf-8")[1:], newline="")))
    assert rows[0] == ["name", "class"] and [r[0] for r in rows[1:]] == servers

    # A star puts it under "Starred searches" on Home. (Changed for UX plan U19: the item list no longer has the
    # block "My searches"; the saved searches are in its view picker.)
    page.get_by_role("button", name="Star this search").click()
    expect(page.get_by_role("button", name="Remove the star")).to_have_attribute("aria-pressed", "true")
    page.goto("/ui/")
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    expect(page.locator("main .c-loading")).to_have_count(0)
    expect(page.get_by_role("navigation", name="My searches")).to_have_count(0)
    page.goto("/ui/home")
    mine = (
        page.get_by_role("main")
        .locator("section")
        .filter(has=page.get_by_role("heading", level=2, name="Starred searches"))
    )
    expect(mine.get_by_role("link", name="Servers by name")).to_be_visible()
    mine.get_by_role("link", name="Servers by name").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Servers by name")

    # Rename, then delete after a confirmation.
    page.get_by_role("button", name="Change the name or who sees it").click()
    edit_form = page.get_by_role("form", name="Change the search")
    edit_form.get_by_label("Name").fill("Servers A to Z")
    edit_form.get_by_role("button", name="Save").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Servers A to Z")
    page.get_by_role("link", name="Saved searches", exact=True).first.click()
    row = page.get_by_role("row").filter(has_text="Servers A to Z")
    expect(row).to_contain_text("Starred")
    expect(row).to_contain_text("Only the owner")
    row.get_by_role("link", name="Servers A to Z").click()
    page.get_by_role("button", name="Delete this search").click()
    page.get_by_role("button", name="Delete", exact=True).click()
    expect(page).to_have_url(re.compile(r"/ui/saved-searches$"))
    expect(page.get_by_text("Servers A to Z")).to_have_count(0)
    with psycopg.connect(demo_database) as conn:
        assert conn.execute(b"select count(*) from reporting.saved_query").fetchone() == (0,)
        assert conn.execute(b"select count(*) from reporting.favourite").fetchone() == (0,)


def test_e2e_a_search_that_names_a_deleted_attribute_needs_a_fix(page: Page, demo_database: str) -> None:
    query = {"v": 1, "class": "server", "where": {"field": "attr:gone_slot", "op": "eq", "value": "a1"}}
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e')")
        # Stored while the attribute existed; it is gone now (the check of the trigger is what the model refuses today).
        conn.execute(b"alter table reporting.saved_query disable trigger saved_query_0_rules")
        conn.execute(
            b"insert into reporting.saved_query (code, name, query, owner, owner_name, updated_by) "
            b"values ('slot-a1', 'Slot A1', %s, 'e2e', 'e2e', 'e2e')",
            (Jsonb(query),),
        )
        conn.execute(b"alter table reporting.saved_query enable trigger saved_query_0_rules")
    page.goto("/ui/saved-searches")
    row = page.get_by_role("row").filter(has_text="Slot A1")
    expect(row).to_contain_text("Needs a fix")
    row.get_by_role("link", name="Slot A1").click()
    expect(page.get_by_role("alert").first).to_contain_text("This search needs a fix")
    expect(page.get_by_role("alert").first).to_contain_text("gone_slot")
    # The owner edits the filter and saves it back into the same search: the code (the export address) stays.
    edit = page.get_by_role("link", name="Edit the filter")
    assert "saved=slot-a1" in (edit.get_attribute("href") or "")
    page.goto(f"/ui/search?query={quote(json.dumps(QUERY, separators=(',', ':')))}&saved=slot-a1")
    expect(page.get_by_text(re.compile(r"Showing 1–\d+ of \d+"))).to_be_visible()
    page.get_by_role("button", name="Save the filter into the saved search").click()
    page.get_by_role("status").get_by_role("link", name="Slot A1").click()
    expect(page).to_have_url(re.compile(r"/ui/saved-searches/slot-a1$"))
    expect(page.get_by_text("This search needs a fix")).to_have_count(0)
    expect(page.get_by_text(re.compile(r"Showing 1–\d+ of \d+"))).to_be_visible()
    with psycopg.connect(demo_database) as conn:
        assert conn.execute(b"select query from reporting.saved_query where code = 'slot-a1'").fetchone() == (QUERY,)
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e')")
        conn.execute(b"delete from reporting.saved_query where code = 'slot-a1'")
