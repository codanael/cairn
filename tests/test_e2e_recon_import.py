"""End-to-end UI tests of the CSV import with a column mapping (roadmap 4.4, part 1, ADR 0033).

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. A person sends a file to the import by hand, maps its columns, checks the plan and
imports it. The worker runs inside the test (the e2e server has none); the page reads the run until it is planned or
done.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import re
from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_ui
from test_recon_match import process

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


def _work(url: str) -> None:
    # The browser's event loop runs in this thread: the worker gets its own.
    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(asyncio.run, process(url)).result() >= 1


def _send(page: Page, csv: str) -> None:
    page.get_by_label("File").set_input_files({"name": "items.csv", "mimeType": "text/csv", "buffer": csv.encode()})
    page.get_by_role("button", name="Send the file").click()
    expect(page.get_by_role("status")).to_contain_text("2 rows received")


def test_e2e_a_file_in_the_old_format_is_checked_then_imported_all_or_nothing(page: Page, demo_database: str) -> None:
    csv = (
        "class,name,lifecycle,cpu_count\nvirtual_machine,e2e-map-vm-1,active,2\nvirtual_machine,e2e-map-vm-2,active,4\n"
    )
    page.goto("/ui/")
    # Changed for UX plan step U9: the action is in "More" now (idea 5), with the same name.
    page.get_by_role("button", name="More", exact=True).click()
    # Changed for UX plan step U16: one entry "Import", whose first step asks what the file is.
    page.get_by_role("menuitem", name="Import", exact=True).click()
    page.get_by_role("link", name="A file with other columns").click()
    expect(page.get_by_role("heading", level=1, name="Import a CSV file with a column mapping")).to_be_visible()
    _send(page, csv)
    # The columns named as in the old import need no mapping.
    expect(page.get_by_label("Field of column cpu_count")).to_have_value("cpu_count")
    expect(page.get_by_label("Field of column class")).to_have_value("class")
    page.get_by_role("button", name="Check the file").click()
    expect(page.get_by_role("status")).to_contain_text("checking")
    _work(demo_database)
    expect(page.get_by_role("status")).to_contain_text("2 new")
    expect(page.get_by_role("status")).to_contain_text("Nothing is imported yet.")
    assert _scalar(demo_database, "select count(*) from cmdb.ci where name like 'e2e-map-vm-%%'") == 0

    form = page.get_by_role("form", name="Import the file")
    expect(form.get_by_role("radio", name=re.compile("^All or nothing"))).to_be_checked()
    form.get_by_label("Reason").fill("e2e mapped import")
    form.get_by_role("button", name="Import 2 rows").click()
    expect(page.get_by_role("status")).to_contain_text("importing")
    _work(demo_database)
    expect(page.get_by_role("status")).to_contain_text("Imported.")
    page.get_by_role("link", name="e2e-map-vm-2", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="e2e-map-vm-2", exact=True)).to_be_visible()
    assert _scalar(demo_database, "select count(*) from cmdb.ci where name like 'e2e-map-vm-%%'") == 2
    origin = _scalar(demo_database, "select string_agg(distinct s.origin, ',') from cmdb.ci_history h "
                     "join cmdb.change_set s on s.id = h.change_set_id join cmdb.ci c on c.id = h.ci_id "
                     "where c.name like 'e2e-map-vm-%%'")  # fmt: skip
    assert origin == "csv"


def test_e2e_other_column_names_are_mapped_and_a_bad_row_stops_the_file(page: Page, demo_database: str) -> None:
    csv = "Host,CPUs\ne2e-mapb-1,2\ne2e-mapb-2,many\n"
    page.goto("/ui/import/file")
    _send(page, csv)
    page.get_by_label("Field of column Host").fill("name")
    page.get_by_label("Field of column CPUs").fill("cpu_count")
    page.get_by_role("button", name="Check the file").click()
    expect(page.get_by_role("alert")).to_contain_text("Choose the class of the rows")
    page.get_by_label("Class of every row").select_option("virtual_machine")
    page.get_by_role("button", name="Check the file").click()
    expect(page.get_by_role("status")).to_contain_text("checking")
    _work(demo_database)
    expect(page.get_by_role("status")).to_contain_text("1 with errors. Nothing was imported.")
    expect(page.get_by_role("row").filter(has_text="e2e-mapb-2")).to_contain_text("Error")
    expect(page.get_by_role("button", name="Import 1 row")).to_be_disabled()
    page.get_by_role("button", name="Give up this file").click()
    expect(page.get_by_role("status")).to_contain_text("This file was given up.")
    assert _scalar(demo_database, "select count(*) from cmdb.ci where name like 'e2e-mapb-%%'") == 0
