"""End-to-end UI tests of the files of an item (phase 7 step 2, ADR 0068).

The files are in "Files and links", in the tab Activity of the item page. A writer adds a file (the file field of the
drop zone), sees its name, size, who and when and "Not scanned" (no scanner in the test), downloads it (the same
bytes, saved under its name), and a program is refused with the reason. A reader (risk manager) downloads but sees no
"Add a file" nor "Remove". A removed file goes from the list.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). The data is written in SQL on the
demo database; the item it writes is named `e2e-cf-app`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import re
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_sign_in
from test_e2e_sign_in import sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

# The item of the module fixture is shared by the tests of this file, in order.
pytestmark = pytest.mark.xdist_group("e2e_collab_files")

CONTENT = "Disk report of Monday\nété\n".encode() * 200


@pytest.fixture(scope="module")
def item(demo_database: str) -> str:
    """e2e-cf-app: an application in the organization of demo-app-billing, where Ana may write."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e collab files')")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) "
            b"select k.id, 'e2e-cf-app', 'active', (select c.org_id from cmdb.ci c where c.name = 'demo-app-billing') "
            b"from cmdb.ci_class k where k.code = 'application' returning id"
        ).fetchone()
    assert row is not None
    return str(row[0])


def _open(page: Page, base_url: str, user: str, item: str) -> None:
    sign_in_as(page, base_url, user)
    page.goto(f"/ui/cis/{item}?tab=activity")
    expect(page.get_by_role("heading", level=1, name="e2e-cf-app")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="Files and links")).to_be_visible()


def test_e2e_a_writer_adds_and_downloads_a_file(page: Page, base_url: str, item: str, tmp_path: Path) -> None:
    _open(page, base_url, "ana", item)
    expect(page.locator("#files-none")).to_have_text("No files are attached.")

    page.get_by_role("button", name="Add a file").click()
    expect(page.get_by_label("File", exact=True)).to_be_focused()
    expect(page.locator("#file-hint")).to_have_text("Up to 10 MB. Programs and scripts are refused.")
    # A program is refused by the server, with the reason.
    page.get_by_label("File", exact=True).set_input_files(
        {"name": "tool.pdf", "mimeType": "application/pdf", "buffer": b"\x7fELF\x02\x01\x01" + b"\x00" * 64}
    )
    page.get_by_role("button", name="Add file").click()
    expect(page.get_by_role("alert")).to_contain_text("programs and scripts are refused")
    expect(page.locator("#files-none")).to_be_visible()

    page.get_by_label("File", exact=True).set_input_files(
        {"name": "disk report.txt", "mimeType": "text/plain", "buffer": CONTENT}
    )
    expect(page.locator("#file-chosen")).to_have_text("disk report.txt")
    page.get_by_label("Reason").fill("weekly check")
    page.get_by_role("button", name="Add file").click()
    table = page.get_by_role("table", name="Files of this item")
    row = table.get_by_role("row").filter(has_text="disk report.txt")
    expect(row).to_contain_text("Not scanned")
    expect(row).to_contain_text("5.5 kB")
    expect(row.get_by_role("cell", name="ana", exact=True)).to_be_visible()
    expect(row).to_contain_text(re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d"))
    expect(page.get_by_role("button", name="Add a file")).to_be_focused()

    with page.expect_download() as info:
        row.get_by_role("button", name="Download disk report.txt").click()
    download = info.value
    assert download.suggested_filename == "disk report.txt"
    saved = tmp_path / "saved.txt"
    download.save_as(saved)
    assert saved.read_bytes() == CONTENT


def test_e2e_a_reader_downloads_but_cannot_add_or_remove(page: Page, base_url: str, item: str, tmp_path: Path) -> None:
    _open(page, base_url, "rita", item)
    table = page.get_by_role("table", name="Files of this item")
    expect(table.get_by_role("row").filter(has_text="disk report.txt")).to_be_visible()
    expect(page.get_by_role("button", name="Add a file")).to_have_count(0)
    expect(page.get_by_role("button", name=re.compile("^Remove the file"))).to_have_count(0)
    with page.expect_download() as info:
        table.get_by_role("button", name="Download disk report.txt").click()
    saved = tmp_path / "by-rita.txt"
    info.value.save_as(saved)
    assert saved.read_bytes() == CONTENT


def test_e2e_a_removed_file_goes_from_the_list(page: Page, base_url: str, item: str) -> None:
    _open(page, base_url, "ana", item)
    page.get_by_role("button", name="Remove the file disk report.txt").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("It is no longer listed nor downloaded.")
    dialog.get_by_role("button", name="Remove").click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.locator("#files-none")).to_have_text("No files are attached.")
    expect(page.get_by_role("button", name="Add a file")).to_be_focused()
