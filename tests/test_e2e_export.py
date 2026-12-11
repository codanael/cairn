"""End-to-end UI tests, phase 6 step 5: the Export panel of the search screen (design section 3.1).

Plan: docs/e2e-ui-test-plan.md. Same harness as tests/test_e2e_ui.py (sign-in off, the demo estate); the
module-scoped fixtures give this file its own database. A person opens a search, opens the Export panel, chooses the
format, the separator and the column names, and the browser saves the file: CSV with code headers, then Excel. The
export is in the log of API calls. `ci/e2e` runs this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import csv
import io
import json
import re
import zipfile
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

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

QUERY = {
    "v": 1,
    "class": "server",
    "columns": ["name", "class", "lifecycle", "organization"],
    "sort": [{"field": "name", "dir": "desc"}],
}


def _servers(url: str) -> list[str]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select c.name from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "
            b"where k.code = 'server' and c.deleted_at is null "
            b"and c.lifecycle not in (select code from cmdb.lifecycle_state where is_obsolete) "
            b"order by lower(c.name) desc, c.id"
        ).fetchall()
    return [str(r[0]) for r in rows]


def _open_panel(page: Page) -> None:
    page.goto(f"/ui/search?query={quote(json.dumps(QUERY, separators=(',', ':')))}")
    expect(page.get_by_text(re.compile(r"Showing 1–\d+ of \d+"))).to_be_visible()
    toggle = page.get_by_role("button", name="Export", exact=True)
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(page.get_by_role("form", name="Export the items")).to_be_visible()


def test_e2e_export_the_search_as_csv_then_as_excel(page: Page, demo_database: str, tmp_path: Path) -> None:
    servers = _servers(demo_database)
    assert len(servers) >= 2
    _open_panel(page)
    panel = page.get_by_role("form", name="Export the items")
    expect(panel.get_by_role("radio", name="CSV", exact=True)).to_be_checked()
    expect(panel.get_by_role("radio", name="Codes, to import the file again")).to_be_checked()
    panel.get_by_role("radio", name="Semicolon (Excel in French)").check()

    with page.expect_download() as info:
        panel.get_by_role("button", name="Download").click()
    download = info.value
    assert re.fullmatch(r"cairn-server-\d{4}-\d{2}-\d{2}\.csv", download.suggested_filename)
    saved = tmp_path / download.suggested_filename
    download.save_as(saved)
    expect(panel.get_by_role("status")).to_have_text(f"Downloaded {download.suggested_filename}.")
    text = saved.read_bytes().decode("utf-8")
    assert text.startswith("﻿") and "\r\n" in text
    rows = list(csv.reader(io.StringIO(text[1:], newline=""), delimiter=";"))
    assert rows[0] == ["name", "class", "lifecycle", "organization"]
    assert [r[0] for r in rows[1:]] == servers, "the items of the search, in its order"
    assert all(r[1] == "server" for r in rows[1:])

    # Excel, with the labels: the separator is a CSV choice only.
    panel.get_by_role("radio", name="Excel", exact=True).check()
    expect(panel.get_by_role("radio", name="Comma", exact=True)).to_have_count(0)
    panel.get_by_role("radio", name="Labels", exact=True).check()
    with page.expect_download() as info:
        panel.get_by_role("button", name="Download").click()
    book = info.value
    assert book.suggested_filename.endswith(".xlsx")
    saved = tmp_path / book.suggested_filename
    book.save_as(saved)
    with zipfile.ZipFile(saved) as z:
        assert {"[Content_Types].xml", "xl/workbook.xml", "xl/worksheets/sheet1.xml", "xl/styles.xml"} <= set(
            z.namelist()
        )
        sheet = z.read("xl/worksheets/sheet1.xml").decode()
    assert ">Name</t>" in sheet and ">Organization</t>" in sheet
    assert all(f">{name}</t>" in sheet for name in servers)

    # The log of API calls keeps the two exports (it is written after the response).
    def logged() -> int:
        with psycopg.connect(demo_database) as conn:
            row = conn.execute(
                b"select count(*) from audit.api_call where route = '/exports/cis' and status = 200"
            ).fetchone()
        return int(row[0]) if row else 0

    for _ in range(50):
        if logged() >= 2:
            break
        page.wait_for_timeout(100)
    assert logged() >= 2


def test_e2e_export_says_why_a_file_cannot_be_made(page: Page, base_url: str) -> None:
    page.route(
        re.compile(rf"^{re.escape(base_url)}/exports/cis"),
        lambda route: route.fulfill(
            status=422,
            content_type="application/json",
            body=json.dumps({"detail": "the search finds more than 100,000 items: add a condition to export it"}),
        ),
    )
    _open_panel(page)
    panel = page.get_by_role("form", name="Export the items")
    panel.get_by_role("button", name="Download").click()
    expect(panel.get_by_role("alert")).to_contain_text("more than 100,000 items")
    expect(panel.get_by_role("button", name="Download")).to_be_enabled()
