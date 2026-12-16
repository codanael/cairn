"""End-to-end UI tests of the overlays (UI overhaul step 8, ADR 0061): the dialogs of the confirmations and the side
panel "Where does this value come from".

A confirmation opens in a native modal `<dialog>` that holds the same `form.confirm` as before: the focus goes in and
stays in, Escape cancels, a click on the backdrop does nothing, and the focus goes back to the button that opened it.
Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database. Every item a test
writes has a name that starts with `e2e-dlg-`.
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

import test_e2e_ui

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

FOCUS_IN_OPEN_DIALOG = (
    "() => { const d = document.querySelector('dialog[open]'); return !!d && d.contains(document.activeElement); }"
)


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


def _make_vm(url: str, name: str) -> str:
    """Insert a virtual machine with 4 CPUs and return its id."""
    with psycopg.connect(url) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Item for an e2e test', gen_random_uuid(), null)")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs)"
            b' select k.id, %s, \'active\', \'{"os_family": "linux", "cpu_count": 4}\'::jsonb'
            b" from cmdb.ci_class k where k.code = 'virtual_machine' returning id",
            (name,),
        ).fetchone()
    assert row is not None
    return str(row[0])


def _feed_from_source(url: str, ci_id: str) -> None:
    """A source says 4 CPUs too: the field gets "Where does the value come from" (UX plan U12)."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('e2e setup')")
        conn.execute(
            b"insert into recon.source (code, label, kind, org_id) select 'e2e-dlg-vc', 'E2E vCenter', 'push', p.id"
            b" from party.party p where p.kind = 'organization' and p.name = 'Demo IT'"
        )
        conn.execute(
            b"insert into recon.ci_attr_claim (ci_id, attr, source_id, value, observed_at)"
            b" select %s, 'attr:cpu_count', s.id, '4', now() from recon.source s where s.code = 'e2e-dlg-vc'",
            (ci_id,),
        )


def _count(url: str, name: str) -> int:
    value = _scalar(url, "select count(*) from cmdb.ci where name = %s and deleted_at is null", name)
    assert isinstance(value, int)
    return value


def _cpu_label(url: str) -> str:
    return str(_scalar(url, "select label from cmdb.attr_def where code = 'cpu_count' order by class_id limit 1"))


def test_e2e_the_focus_goes_into_the_dialog_stays_there_and_escape_cancels(page: Page, demo_database: str) -> None:
    ci_id = _make_vm(demo_database, "e2e-dlg-escape")
    page.goto(f"/ui/cis/{ci_id}")
    # Changed for UX plan U11: the action is in "More" now (idea 5), with the same name.
    more = page.get_by_role("button", name="More", exact=True)
    more.click()
    page.locator("#delete-ci").click()
    dialog = page.get_by_role("dialog", name="Delete e2e-dlg-escape?")
    expect(dialog).to_be_visible()
    # The same form as before the dialog, with its title, fields and buttons.
    form = dialog.locator("form.confirm")
    expect(form).to_have_attribute("aria-labelledby", "del-title")
    expect(form.get_by_label("Reason")).to_be_visible()
    expect(form.get_by_role("button", name="Delete", exact=True)).to_be_visible()
    # The focus is in the dialog: on its title.
    expect(dialog.get_by_role("heading", name="Delete e2e-dlg-escape?")).to_be_focused()

    # Tab and Shift+Tab go round inside the dialog, never back to the page under it.
    stops = set()
    for _ in range(12):
        page.keyboard.press("Tab")
        assert page.evaluate(FOCUS_IN_OPEN_DIALOG), "Tab left the dialog"
        stops.add(page.evaluate("() => document.activeElement.outerHTML.slice(0, 60)"))
    assert len(stops) >= 3, "Tab goes through the fields and the buttons"
    for _ in range(12):
        page.keyboard.press("Shift+Tab")
        assert page.evaluate(FOCUS_IN_OPEN_DIALOG), "Shift+Tab left the dialog"

    # Escape cancels: the dialog goes, nothing is deleted, and the focus is back on "More", the button that holds
    # Delete (changed for UX plan U11).
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.locator("form.confirm")).to_have_count(0)
    expect(more).to_be_focused()
    assert _count(demo_database, "e2e-dlg-escape") == 1


def test_e2e_a_click_on_the_backdrop_does_nothing(page: Page, demo_database: str) -> None:
    ci_id = _make_vm(demo_database, "e2e-dlg-backdrop")
    page.goto(f"/ui/cis/{ci_id}")
    url = page.url
    # Changed for UX plan U11: the action is in "More" now (idea 5), with the same name.
    page.get_by_role("button", name="More", exact=True).click()
    page.locator("#delete-ci").click()
    dialog = page.get_by_role("dialog", name="Delete e2e-dlg-backdrop?")
    expect(dialog).to_be_visible()
    dialog.get_by_label("Reason").fill("e2e: typed text stays")
    # A click beside the dialog, on the backdrop: the dialog and what was typed stay.
    box = dialog.bounding_box()
    assert box is not None
    page.mouse.click(max(box["x"] - 20, 2), max(box["y"] - 20, 2))
    expect(dialog).to_be_visible()
    expect(dialog.get_by_label("Reason")).to_have_value("e2e: typed text stays")
    # The page under it does not take the click.
    assert page.url == url
    # Cancel closes it, and the focus goes back to the button that opened it.
    dialog.get_by_role("button", name="Cancel").click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.get_by_role("button", name="More", exact=True)).to_be_focused()  # holds Delete (UX plan U11)
    assert _count(demo_database, "e2e-dlg-backdrop") == 1


def test_e2e_removing_a_relationship_asks_in_a_dialog(page: Page, demo_database: str) -> None:
    ci_id = _make_vm(demo_database, "e2e-dlg-rel")
    page.goto(f"/ui/cis/{ci_id}")
    # Changed for UX plan U12: the form stays closed until its button is clicked.
    page.get_by_role("button", name="Add a relationship", exact=True).click()
    form = page.get_by_role("form", name="Add a relationship")
    form.get_by_label("Relationship", exact=True).select_option(label="runs on · Server")
    form.get_by_role("searchbox").fill("demo-esx-02")
    expect(form.get_by_role("radio")).to_have_count(1)
    form.get_by_role("radio", name="demo-esx-02").check()
    form.get_by_role("button", name="Add").click()
    expect(page.get_by_role("link", name="demo-esx-02", exact=True)).to_be_visible()

    remove = page.get_by_role("button", name=re.compile(r"^Remove .*demo-esx-02$"))
    remove.click()
    dialog = page.get_by_role("dialog", name=re.compile(r'^Remove ".*demo-esx-02"\?$'))
    expect(dialog).to_be_visible()
    # The same named form as before, inside the dialog.
    expect(dialog.get_by_role("form", name=re.compile(r"^Remove .*demo-esx-02"))).to_be_visible()
    assert page.evaluate(FOCUS_IN_OPEN_DIALOG)
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.get_by_role("link", name="demo-esx-02", exact=True)).to_be_visible()
    expect(remove).to_be_focused()

    remove.click()
    page.get_by_role("dialog").get_by_role("button", name="Remove", exact=True).click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.get_by_text("This item has no relationships.")).to_be_visible()


def test_e2e_where_a_value_comes_from_opens_in_a_side_panel(page: Page, demo_database: str) -> None:
    ci_id = _make_vm(demo_database, "e2e-dlg-origin")
    # Changed for UX plan U12: only a field that a source feeds has the button.
    _feed_from_source(demo_database, ci_id)
    label = _cpu_label(demo_database)
    page.goto(f"/ui/cis/{ci_id}")
    expect(page.get_by_role("heading", level=1, name="e2e-dlg-origin", exact=True)).to_be_visible()
    origin = page.locator("#origin-cpu_count")
    # The name says which attribute: the buttons of a page are told apart in a list of its controls.
    expect(origin).to_have_accessible_name(f"Where does the value of {label} come from")
    origin.click()
    panel = page.get_by_role("dialog", name=label)
    expect(panel).to_be_visible()
    expect(panel).to_have_accessible_description("Where this value comes from")
    expect(panel).to_contain_text("On the item: 4")
    # Changed for UX plan U12: the field is set by hand over a source now, so the panel says how to give it back.
    expect(panel).to_contain_text("E2E vCenter")
    expect(panel).to_contain_text("To give the field back to the sources, unlock it")
    assert page.evaluate(FOCUS_IN_OPEN_DIALOG)
    # The panel is beside the page, on the right edge of the window, once it has slid in.
    panel.evaluate("d => Promise.all(d.getAnimations().map((a) => a.finished))")
    box = panel.bounding_box()
    viewport = page.viewport_size
    assert box is not None and viewport is not None
    assert box["x"] + box["width"] == pytest.approx(viewport["width"], abs=1)
    # Escape closes it and the focus is back on the button; the close button does the same.
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(origin).to_be_focused()
    origin.click()
    page.get_by_role("dialog").get_by_role("button", name="Close").click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(origin).to_be_focused()
