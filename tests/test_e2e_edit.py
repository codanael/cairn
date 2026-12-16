"""End-to-end UI tests, phase 2: create, edit and delete items, add relationships, import CSV files.

Plan: docs/e2e-ui-test-plan.md. Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its
own database, so what these tests write never reaches the read-only tests. Every item a test writes has a name that
starts with `e2e-` and the test's own word, so tests do not see each other's items. `ci/e2e` runs this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import re

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Browser, Page, expect

import test_e2e_ui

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


def _class_label(url: str, code: str) -> str:
    return str(_scalar(url, "select label from cmdb.ci_class where code = %s", code))


def _attr_label(url: str, code: str) -> str:
    return str(_scalar(url, "select label from cmdb.attr_def where code = %s order by class_id limit 1", code))


def _count(url: str, name: str) -> int:
    value = _scalar(url, "select count(*) from cmdb.ci where name = %s and deleted_at is null", name)
    assert isinstance(value, int)
    return value


def _make_vm(url: str, name: str) -> str:
    """Insert a virtual machine with 4 CPUs, as the demo data does, and return its id."""
    with psycopg.connect(url) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Item for an e2e test', gen_random_uuid(), null)")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs)"
            b' select k.id, %s, \'active\', \'{"os_family": "linux", "cpu_count": 4, "memory_mb": 8192}\'::jsonb'
            b" from cmdb.ci_class k where k.code = 'virtual_machine' returning id",
            (name,),
        ).fetchone()
    assert row is not None
    return str(row[0])


def test_e2e_create_an_item_and_find_it_in_the_list(page: Page, demo_database: str) -> None:
    page.goto("/ui/")
    page.get_by_role("link", name="New configuration item").click()
    expect(page.get_by_role("heading", level=1, name="New configuration item")).to_be_visible()
    page.get_by_label("Class").select_option(label=_class_label(demo_database, "virtual_machine"))
    page.get_by_label("Name", exact=True).fill("e2e-create-vm")
    page.get_by_label(_attr_label(demo_database, "cpu_count")).fill("6")
    page.get_by_label("Reason").fill("e2e test")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="e2e-create-vm", exact=True)).to_be_visible()
    expect(page).to_have_url(re.compile(r"/ui/cis/[0-9a-f-]{36}$"))
    expect(page.get_by_role("definition").filter(has_text=re.compile(r"^\s*6\s*$"))).to_be_visible()
    page.get_by_role("link", name="← All configuration items").click()
    page.get_by_label("Name", exact=True).fill("e2e-create")
    expect(page.get_by_role("link", name="e2e-create-vm", exact=True)).to_be_visible()
    assert _count(demo_database, "e2e-create-vm") == 1


def test_e2e_form_errors_are_shown_next_to_the_fields_and_nothing_is_saved(page: Page, demo_database: str) -> None:
    page.goto("/ui/cis/new")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("alert")).to_contain_text("Some fields need a fix before saving.")
    expect(page.get_by_text("Choose a class.")).to_be_visible()
    expect(page.get_by_text("Name is required.")).to_be_visible()
    page.get_by_label("Class").select_option(label=_class_label(demo_database, "virtual_machine"))
    page.get_by_label("Name", exact=True).fill("e2e-invalid-vm")
    cpu = page.get_by_label(_attr_label(demo_database, "cpu_count"))
    cpu.fill("many")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("alert")).to_contain_text("Some fields need a fix before saving.")
    expect(cpu).to_have_attribute("aria-invalid", "true")
    expect(page.get_by_role("heading", level=1, name="New configuration item")).to_be_visible()
    assert _count(demo_database, "e2e-invalid-vm") == 0


def test_e2e_edit_an_item_and_see_the_change_in_its_history(page: Page, demo_database: str) -> None:
    ci_id = _make_vm(demo_database, "e2e-edit-vm")
    page.goto(f"/ui/cis/{ci_id}")
    history = page.get_by_role("table", name="History of this item, newest first").get_by_role("row")
    expect(history).to_have_count(2)  # the header row and the creation
    page.get_by_role("link", name="Edit", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Edit e2e-edit-vm")).to_be_visible()
    cpu = page.get_by_label(_attr_label(demo_database, "cpu_count"))
    expect(cpu).to_have_value("4")
    cpu.fill("8")
    page.get_by_label("Reason").fill("e2e: more CPUs")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("heading", level=1, name="e2e-edit-vm", exact=True)).to_be_visible()
    expect(page.get_by_role("definition").filter(has_text=re.compile(r"^\s*8\s*$"))).to_be_visible()
    expect(history).to_have_count(3)
    expect(page.get_by_role("table", name="History of this item, newest first")).to_contain_text("e2e: more CPUs")


def test_e2e_saving_without_a_change_says_so(page: Page, demo_database: str) -> None:
    ci_id = _make_vm(demo_database, "e2e-nochange-vm")
    page.goto(f"/ui/cis/{ci_id}/edit")
    expect(page.get_by_label("Name", exact=True)).to_have_value("e2e-nochange-vm")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("status")).to_contain_text("There are no changes to save.")


def test_e2e_delete_an_item_after_confirming(page: Page, demo_database: str) -> None:
    ci_id = _make_vm(demo_database, "e2e-delete-vm")
    page.goto(f"/ui/cis/{ci_id}")
    # Changed for UX plan U11: the action is in "More" now (idea 5), with the same name.
    page.get_by_role("button", name="More", exact=True).click()
    page.get_by_role("menuitem", name="Delete").click()
    expect(page.get_by_role("heading", name="Delete e2e-delete-vm?")).to_be_visible()
    page.get_by_role("button", name="Cancel").click()
    expect(page.get_by_role("heading", name="Delete e2e-delete-vm?")).to_have_count(0)
    assert _count(demo_database, "e2e-delete-vm") == 1
    page.get_by_role("button", name="More", exact=True).click()
    page.get_by_role("menuitem", name="Delete").click()
    page.get_by_role("form").get_by_role("button", name="Delete").click()
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    page.get_by_label("Name", exact=True).fill("e2e-delete")
    expect(page.get_by_text("No configuration items match.")).to_be_visible()
    assert _count(demo_database, "e2e-delete-vm") == 0


def test_e2e_import_a_csv_file_after_checking_it(page: Page, demo_database: str) -> None:
    csv = (
        "class,name,lifecycle,cpu_count\n"
        "virtual_machine,e2e-import-vm-1,active,2\n"
        "virtual_machine,e2e-import-vm-2,active,4\n"
    )
    page.goto("/ui/")
    # Changed for UX plan step U9: the action is in "More" now (idea 5), with the same name.
    page.get_by_role("button", name="More", exact=True).click()
    # Changed for UX plan step U16: one entry "Import", whose first step asks what the file is.
    page.get_by_role("menuitem", name="Import", exact=True).click()
    page.get_by_role("link", name="A file with our column names").click()
    page.get_by_label("File").set_input_files({"name": "items.csv", "mimeType": "text/csv", "buffer": csv.encode()})
    page.get_by_role("button", name="Check the file").click()
    expect(page.get_by_role("status")).to_contain_text("2 rows: 2 new")
    expect(page.get_by_role("status")).to_contain_text("Nothing is imported yet.")
    assert _count(demo_database, "e2e-import-vm-1") == 0
    page.get_by_label("Reason").fill("e2e import")
    page.get_by_role("button", name="Import 2 rows").click()
    expect(page.get_by_role("heading", level=2, name="Imported")).to_be_visible()
    page.get_by_role("link", name=re.compile(r"\be2e-import-vm-2$")).click()
    expect(page.get_by_role("heading", level=1, name="e2e-import-vm-2", exact=True)).to_be_visible()
    assert _count(demo_database, "e2e-import-vm-1") == 1


def test_e2e_a_csv_file_with_errors_shows_the_rows_and_imports_nothing(page: Page, demo_database: str) -> None:
    csv = "class,name\nvirtual_machine,e2e-badfile-vm\nno_such_class,e2e-badfile-other\n"
    page.goto("/ui/import")
    page.get_by_label("File").set_input_files({"name": "bad.csv", "mimeType": "text/csv", "buffer": csv.encode()})
    page.get_by_role("button", name="Check the file").click()
    expect(page.get_by_role("status")).to_contain_text("1 with errors. Nothing was imported.")
    rows = page.get_by_role("row")
    expect(rows.filter(has_text="e2e-badfile-other")).to_contain_text("Error")
    expect(page.get_by_role("button", name=re.compile(r"^Import"))).to_have_count(0)
    assert _count(demo_database, "e2e-badfile-vm") == 0


def test_e2e_add_and_remove_a_relationship(page: Page) -> None:
    page.goto("/ui/cis/new?class=virtual_machine")
    page.get_by_label("Name", exact=True).fill("e2e-link-vm")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="e2e-link-vm", exact=True)).to_be_visible()
    expect(page.get_by_text("This item has no relationships.")).to_be_visible()
    # Changed for UX plan U12: the form stays closed until its button is clicked.
    page.get_by_role("button", name="Add a relationship", exact=True).click()
    form = page.get_by_role("form", name="Add a relationship")
    form.get_by_label("Relationship", exact=True).select_option(label="runs on · Server")
    form.get_by_role("searchbox").fill("demo-esx-02")
    expect(form.get_by_role("radio")).to_have_count(1)  # the search ran: only the match is left
    form.get_by_role("radio", name=re.compile(r"demo-esx-02")).check()
    form.get_by_role("button", name="Add").click()
    expect(page.get_by_role("link", name="demo-esx-02", exact=True)).to_be_visible()
    page.get_by_role("button", name=re.compile(r"^Remove .*demo-esx-02$")).click()
    page.get_by_role("form", name=re.compile(r"^Remove .*demo-esx-02")).get_by_role("button", name="Remove").click()
    expect(page.get_by_role("link", name="demo-esx-02", exact=True)).to_have_count(0)
    expect(page.get_by_text("This item has no relationships.")).to_be_visible()


def test_e2e_a_second_save_of_the_same_version_is_refused(
    page: Page, browser: Browser, base_url: str, demo_database: str
) -> None:
    ci_id = _make_vm(demo_database, "e2e-conflict-vm")
    cpu_label = _attr_label(demo_database, "cpu_count")
    page.goto(f"/ui/cis/{ci_id}/edit")
    expect(page.get_by_label(cpu_label)).to_have_value("4")
    other = browser.new_context(base_url=base_url)  # a second person, with the same form open
    other.route(re.compile(rf"^(?!{re.escape(base_url)}/)"), lambda route: route.abort())
    try:
        theirs = other.new_page()
        theirs.goto(f"/ui/cis/{ci_id}/edit")
        theirs.get_by_label(cpu_label).fill("6")
        theirs.get_by_role("button", name="Save").click()
        expect(theirs).to_have_url(re.compile(rf"/ui/cis/{ci_id}$"))  # saved: the form went back to the item
        expect(theirs.get_by_role("heading", level=1, name="e2e-conflict-vm", exact=True)).to_be_visible()
    finally:
        other.close()
    page.get_by_label(cpu_label).fill("8")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("alert")).to_contain_text("was changed by someone else since you opened it")
    value = _scalar(demo_database, "select attrs->>'cpu_count' from cmdb.ci where id = %s", ci_id)
    assert value == "6"
