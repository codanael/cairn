"""End-to-end UI tests of mentions in notes (phase 7 step 9, ADR 0075).

A reader (`mn-rita`, risk manager) writes a note on an item and types `@mn-j`: the person picker suggests Joe
(`mn-joe`, a person of Cairn with that user name), Enter inserts `@mn-joe `, and the note shows the mention as a link
to his page; an unknown `@mn-ghost` stays text. One pass of the collector (`notify.collect`, what the job notify.pump
runs; no trigger is on for notes) writes one line for Joe. He sees the bell with 1 unread, and the line of the panel
opens the note on the tab Activity of the item. Sixty newer notes are added first, so the note is not on the first page
of notes: the page reads older notes until it is shown, then the note has the focus.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). Names start with `e2e-mn-`.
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

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

# The item and the note of this file are shared by its tests, in order.
pytestmark = pytest.mark.xdist_group("e2e_mentions")

APP = "e2e-mn-app"


@pytest.fixture(scope="module", autouse=True)
def users() -> Iterator[None]:
    """`mn-rita`, a reader, and `mn-joe`, a product owner; both people of Cairn; for this module only."""
    USERS["mn-rita"] = User("sub-mn-rita", "mn-rita", "Rita Mention", ("risk-manager",))
    USERS["mn-joe"] = User("sub-mn-joe", "mn-joe", "Joe Mention", ("product-owner",))
    try:
        yield
    finally:
        del USERS["mn-rita"]
        del USERS["mn-joe"]


@pytest.fixture(scope="module")
def item(demo_database: str) -> tuple[str, str]:
    """APP in the organization of demo-app-billing, and Joe and Rita in it. Returns (item id, Joe's person id)."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e-setup', 'People for an e2e test of mentions', null, null, 'ui')")
        org = conn.execute(b"select org_id from cmdb.ci where name = 'demo-app-billing'").fetchone()
        assert org is not None
        joe = conn.execute(
            b"insert into party.party (kind, name, parent_id, username, keycloak_subject) "
            b"values ('person', 'Joe Mention', %s, 'mn-joe', 'sub-mn-joe') returning id",
            (org[0],),
        ).fetchone()
        conn.execute(
            b"insert into party.party (kind, name, parent_id, username, keycloak_subject) "
            b"values ('person', 'Rita Mention', %s, 'mn-rita', 'sub-mn-rita')",
            (org[0],),
        )
        app = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) select k.id, %s, 'active', %s "
            b"from cmdb.ci_class k where k.code = 'application' returning id",
            (APP, org[0]),
        ).fetchone()
        assert joe is not None and app is not None
        conn.commit()
        conn.execute(b"select notify.collect(100000)")
    return str(app[0]), str(joe[0])


def test_e2e_a_reader_mentions_a_person_with_the_picker(page: Page, base_url: str, item: tuple[str, str]) -> None:
    app, joe = item
    sign_in_as(page, base_url, "mn-rita")
    page.goto(f"/ui/cis/{app}?tab=activity")
    expect(page.get_by_role("heading", level=1, name=APP)).to_be_visible()
    page.get_by_role("button", name="Add a note").click()
    box = page.get_by_label("Note", exact=True)
    expect(box).to_be_focused()
    box.press_sequentially("Please look, @mn-j")
    people = page.get_by_role("listbox", name="People to mention")
    expect(people.get_by_role("option")).to_have_count(1)
    expect(people.get_by_role("option").first).to_contain_text("Joe Mention")
    expect(people.get_by_role("option").first).to_have_attribute("aria-selected", "true")
    box.press("Enter")
    expect(people).to_be_hidden()
    expect(box).to_have_value("Please look, @mn-joe ")
    box.press_sequentially("and @mn-ghost too")
    page.get_by_role("button", name="Add note").click()

    notes = page.get_by_role("list", name="Notes, newest first")
    expect(notes.get_by_role("listitem")).to_have_count(1)
    link = notes.get_by_role("link", name="@mn-joe")
    expect(link).to_have_attribute("href", f"/ui/people/{joe}")
    expect(notes).to_contain_text("and @mn-ghost too")
    expect(notes.get_by_role("link", name="@mn-ghost")).to_have_count(0)


def test_e2e_the_person_mentioned_opens_the_note_from_the_bell(
    page: Page, base_url: str, demo_database: str, item: tuple[str, str]
) -> None:
    app, joe = item
    with psycopg.connect(demo_database) as conn:
        # Sixty newer notes (more than the first page of 50), written fast without the checks of the trigger.
        conn.execute(b"select cmdb.begin_change('e2e-setup', 'Newer notes', null, null, 'ui')")
        conn.execute(b"alter table collab.note disable trigger note_0_rules")
        conn.execute(
            b"insert into collab.note (ci_id, body, author, change_set_id) "
            b"select %s, 'newer note ' || n, 'e2e-setup', cmdb.current_change_set() from generate_series(1, 60) n",
            (app,),
        )
        conn.execute(b"alter table collab.note enable trigger note_0_rules")
        conn.commit()
        conn.execute(b"select notify.collect(100000)")
        conn.commit()
        found = conn.execute(
            b"select params ->> 'note_id' from notify.notification where person_id = %s and kind = 'mention'", (joe,)
        ).fetchall()
    assert len(found) == 1, found
    note = found[0][0]

    sign_in_as(page, base_url, "mn-joe")
    bell = page.get_by_role("button", name="Notifications, 1 unread")
    expect(bell).to_be_visible(timeout=15_000)
    bell.click()
    lines = page.get_by_role("group", name="Notifications").get_by_role("list", name="Latest notifications")
    expect(lines).to_contain_text(f"mn-rita mentioned you in a note on {APP}.")
    lines.get_by_role("link", name=APP).click()
    expect(page).to_have_url(re.compile(rf"/ui/cis/{app}\?tab=activity#note-{note}$"))
    target = page.locator(f"#note-{note}")
    expect(target).to_contain_text("Please look, @mn-joe and @mn-ghost too")
    expect(target).to_be_focused()
    assert page.evaluate("() => document.activeElement?.id") == f"note-{note}"
    expect(page.get_by_role("list", name="Notes, newest first").get_by_role("listitem")).to_have_count(61)
    expect(page.get_by_role("button", name="Notifications, 0 unread")).to_be_visible()
