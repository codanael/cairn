"""End-to-end UI tests of lifecycle rules, retired items and deleted items (roadmap 3.6, ADR 0027).

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. Every item a test writes has a name that starts with `e2e-life-`. The tests run in order:
a retired item is hidden from the list until asked for, a deleted item is found on the "Deleted items" page and
restored, and lifecycle rules set on the data model page limit the states the form offers. `ci/e2e` runs this file.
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


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


def _make_vm(url: str, name: str, lifecycle: str) -> str:
    with psycopg.connect(url) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Item for an e2e test', gen_random_uuid(), null)")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs)"
            b' select k.id, %s, %s, \'{"os_family": "linux", "cpu_count": 2, "memory_mb": 4096}\'::jsonb'
            b" from cmdb.ci_class k where k.code = 'virtual_machine' returning id",
            (name, lifecycle),
        ).fetchone()
    assert row is not None
    return str(row[0])


def test_e2e_a_retired_item_is_hidden_until_asked_for(page: Page, demo_database: str) -> None:
    _make_vm(demo_database, "e2e-life-new", "active")
    old = _make_vm(demo_database, "e2e-life-old", "retired")
    page.goto("/ui/?q=e2e-life")
    expect(page.get_by_role("link", name="e2e-life-new", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="e2e-life-old", exact=True)).to_have_count(0)

    page.get_by_label("Show retired items").check()
    expect(page).to_have_url(re.compile(r"retired=show"))
    expect(page.get_by_role("link", name="e2e-life-old", exact=True)).to_be_visible()
    page.get_by_role("link", name="e2e-life-old", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="e2e-life-old", exact=True)).to_be_visible()
    expect(page).to_have_url(re.compile(old))
    expect(page.locator("dl.facts").first).to_contain_text("Retired")


def test_e2e_a_deleted_item_is_listed_and_restored(page: Page, demo_database: str) -> None:
    gone = _make_vm(demo_database, "e2e-life-gone", "active")
    page.goto(f"/ui/cis/{gone}")
    # Changed for UX plan U11: the action is in "More" now (idea 5), with the same name.
    page.get_by_role("button", name="More", exact=True).click()
    page.get_by_role("menuitem", name="Delete").click()
    page.locator("form.confirm").get_by_label("Reason").fill("e2e: no longer used")
    page.locator("form.confirm").get_by_role("button", name="Delete").click()
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()

    # Changed for UX plan step U9: the action is in "More" now (idea 5), with the same name.
    page.get_by_role("button", name="More", exact=True).click()
    page.get_by_role("menuitem", name="Deleted items").click()
    expect(page.get_by_role("heading", level=1, name="Deleted items")).to_be_visible()
    row = page.get_by_role("row", name=re.compile("e2e-life-gone"))
    expect(row).to_contain_text("e2e: no longer used")
    row.get_by_role("link", name="e2e-life-gone").click()

    expect(page.get_by_role("heading", level=1, name="e2e-life-gone", exact=True)).to_be_visible()
    page.get_by_role("button", name="Restore").click()
    expect(page.get_by_role("heading", level=2, name="Restore e2e-life-gone?")).to_be_visible()
    page.locator("form.confirm").get_by_label("Reason").fill("e2e: needed again")
    page.locator("form.confirm").get_by_role("button", name="Restore").click()
    expect(page.locator("#restore-result")).to_contain_text("The item is restored.")
    # Changed for UX plan U11: the action is in "More" now (idea 5), with the same name.
    page.get_by_role("button", name="More", exact=True).click()
    expect(page.get_by_role("menuitem", name="Delete")).to_be_visible()
    expect(page.locator("table").last).to_contain_text("Restored: CI")
    assert _scalar(demo_database, "select deleted_at is null from cmdb.ci where id = %s", gone) is True


def test_e2e_lifecycle_rules_limit_the_states_of_the_form(page: Page, demo_database: str) -> None:
    page.goto("/ui/data-model?class=virtual_machine")
    expect(page.get_by_role("heading", level=2, name="Lifecycle")).to_be_visible()
    expect(page.get_by_text("Items of this class may go from any lifecycle state to any other.")).to_be_visible()
    page.get_by_role("button", name="Set lifecycle rules for this class").click()
    form = page.get_by_role("form", name="Lifecycle rules")
    form.get_by_role("group", name="From Active").get_by_label("Retired").check()
    form.get_by_role("group", name="From Active").get_by_label("Maintenance").check()
    form.get_by_label("Reason").fill("e2e: lifecycle rules")
    form.get_by_role("button", name="Save the rules").click()
    expect(page.get_by_role("status")).to_contain_text("The lifecycle rules are saved.")
    rules = page.locator("#lifecycle-rules")
    expect(rules.get_by_role("row", name=re.compile("Active"))).to_contain_text("Maintenance, Retired")
    # (UX plan U17: the history of the data model is in its tab Recent changes)
    page.get_by_role("navigation", name="Parts of the data model").get_by_role("link", name="Recent changes").click()
    expect(page.get_by_text("Lifecycle transition added: virtual_machine: active to retired")).to_be_visible()

    new = str(_scalar(demo_database, "select id from cmdb.ci where name = 'e2e-life-new'"))
    page.goto(f"/ui/cis/{new}/edit")
    expect(page.locator("#f-lifecycle option")).to_have_text(["Active", "Maintenance", "Retired"])

    page.goto("/ui/data-model?class=virtual_machine")
    page.get_by_role("button", name="Remove the lifecycle rules of this class").click()
    expect(page.get_by_role("status")).to_contain_text("The lifecycle rules of this class are removed.")
    assert _scalar(demo_database, "select count(*) from metamodel.lifecycle_transition") == 0
