"""End-to-end UI tests of the notes and web links of an item (phase 7 step 1, ADR 0067).

The sections "Notes" and "Files and links" are in the tab Activity of the item page and in "All sections" (UX plan,
"How phase 7 fits"). A writer adds a note and a link; a `javascript:` address is refused; a reader (risk manager)
adds a note but sees no "Add a link"; a removed note shows who removed it and when, without its text.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). The data is written in SQL on the
demo database; the item it writes is named `e2e-cn-app`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import re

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
pytestmark = pytest.mark.xdist_group("e2e_collab_notes")

TABS = "Views of this item"


@pytest.fixture(scope="module")
def item(demo_database: str) -> str:
    """e2e-cn-app: an application in the organization of demo-app-billing, where Ana may write."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e collab notes')")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) "
            b"select k.id, 'e2e-cn-app', 'active', (select c.org_id from cmdb.ci c where c.name = 'demo-app-billing') "
            b"from cmdb.ci_class k where k.code = 'application' returning id"
        ).fetchone()
    assert row is not None
    return str(row[0])


def _open(page: Page, base_url: str, user: str, item: str, tab: str = "activity") -> None:
    sign_in_as(page, base_url, user)
    page.goto(f"/ui/cis/{item}?tab={tab}")
    expect(page.get_by_role("heading", level=1, name="e2e-cn-app")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="Notes")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="Files and links")).to_be_visible()


def test_e2e_a_writer_adds_a_note_and_a_link_in_the_activity_tab(page: Page, base_url: str, item: str) -> None:
    _open(page, base_url, "ana", item)
    expect(page.locator("#notes-none")).to_have_text("No notes yet.")
    expect(page.locator("#links-none")).to_have_text("No web links are recorded.")

    page.get_by_role("button", name="Add a note").click()
    expect(page.get_by_label("Note", exact=True)).to_be_focused()
    page.get_by_label("Note", exact=True).fill("Disk **full** on Monday <b>not html</b>")
    page.get_by_role("button", name="Add note").click()
    notes = page.get_by_role("list", name="Notes, newest first")
    expect(notes.get_by_role("listitem")).to_have_count(1)
    expect(notes).to_contain_text("ana ·")
    expect(notes.locator("strong")).to_have_text("full")
    expect(notes).to_contain_text("<b>not html</b>")
    expect(page.get_by_role("button", name="Add a note")).to_be_focused()

    page.get_by_role("button", name="Add a link").click()
    page.get_by_label("Label", exact=True).fill("Runbook")
    page.get_by_label("Address", exact=True).fill("javascript:alert(1)")
    page.get_by_role("button", name="Add link").click()
    expect(page.get_by_role("alert")).to_contain_text("must start with http:// or https://")
    expect(page.locator("#links-none")).to_be_visible()
    page.get_by_label("Address", exact=True).fill("https://wiki.example/runbook")
    page.get_by_role("button", name="Add link").click()
    link = page.get_by_role("table", name="Web links of this item").get_by_role("link", name="Runbook")
    expect(link).to_have_attribute("href", "https://wiki.example/runbook")

    # "All sections" shows them too; the Overview does not.
    page.get_by_role("navigation", name=TABS).get_by_role("link", name="All sections").click()
    expect(page.get_by_role("heading", level=2, name="Notes")).to_be_visible()
    expect(page.get_by_role("table", name="Web links of this item")).to_be_visible()
    page.get_by_role("navigation", name=TABS).get_by_role("link", name="Overview").click()
    expect(page.get_by_role("complementary", name="Key facts")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="Notes")).to_have_count(0)


def test_e2e_a_reader_adds_a_note_but_no_link(page: Page, base_url: str, item: str) -> None:
    _open(page, base_url, "rita", item)
    expect(page.get_by_role("link", name="Runbook")).to_be_visible()
    expect(page.get_by_role("button", name="Add a link")).to_have_count(0)
    expect(page.get_by_role("button", name=re.compile("^Remove the link"))).to_have_count(0)
    page.get_by_role("button", name="Add a note").click()
    page.get_by_label("Note", exact=True).fill("Audit finding 12")
    page.get_by_role("button", name="Add note").click()
    notes = page.get_by_role("list", name="Notes, newest first")
    expect(notes.get_by_role("listitem")).to_have_count(2)
    expect(notes.get_by_role("listitem").first).to_contain_text("Audit finding 12")
    # Rita may remove her own note only.
    expect(notes.get_by_role("listitem").first.get_by_role("button", name=re.compile("^Remove"))).to_be_visible()
    expect(notes.get_by_role("listitem").nth(1).get_by_role("button", name=re.compile("^Remove"))).to_have_count(0)


def test_e2e_a_removed_note_shows_who_and_when_and_no_text(page: Page, base_url: str, item: str) -> None:
    _open(page, base_url, "ana", item)
    notes = page.get_by_role("list", name="Notes, newest first")
    mine = notes.get_by_role("listitem").filter(has_text="Monday")
    mine.get_by_role("button", name=re.compile("^Remove the note of ana")).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Its text is erased for good.")
    dialog.get_by_role("button", name="Remove").click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(notes).to_contain_text(re.compile(r"Note removed by ana on \d{4}-\d\d-\d\d \d\d:\d\d\."))
    expect(notes).not_to_contain_text("Monday")
    expect(notes.get_by_role("listitem")).to_have_count(2)
