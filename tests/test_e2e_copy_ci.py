"""End-to-end UI tests, phase 6 step 15: copy an item (roadmap 6.7, part 3; migration 0070).

Same harness as tests/test_e2e_ui.py (module scope: this file gets its own database, server and browser). The items
are written here with names that start with `e2e-copy-`.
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

demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page


def _write(url: str, sql: bytes, *params: object) -> object:
    with psycopg.connect(url) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Copy e2e test', gen_random_uuid(), null)")
        row = conn.execute(sql, params).fetchone()
    return None if row is None else row[0]


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return row[0]


def _vm_on_a_server(url: str) -> str:
    """A virtual machine `e2e-copy-vm` with 4 CPUs and a serial number, running on a server of the demo data."""
    vm = str(
        _write(
            url,
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs)"
            b" select k.id, 'e2e-copy-vm', 'active', '{\"os_family\": \"linux\", \"cpu_count\": 4}'::jsonb"
            b" from cmdb.ci_class k where k.code = 'virtual_machine' returning id",
        )
    )
    _write(
        url,
        b"insert into cmdb.ci_identifier (ci_id, kind, value, normalized) "
        b"values (%s, 'serial_number', 'E2E-COPY-1', 'E2E-COPY-1') returning id",
        vm,
    )
    _write(
        url,
        b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)"
        b" select t.id, %s, (select c.id from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id"
        b"                   where k.code = 'server' and c.deleted_at is null order by c.name limit 1)"
        b" from cmdb.rel_type t where t.code = 'runs_on' returning id",
        vm,
    )
    return vm


def test_e2e_copy_an_item_with_its_links_then_edit_the_copy(page: Page, demo_database: str) -> None:
    vm = _vm_on_a_server(demo_database)
    page.goto(f"/ui/cis/{vm}")
    # Changed for UX plan U11: the action is in "More" now (idea 5), with the same name.
    page.get_by_role("button", name="More", exact=True).click()
    page.get_by_role("menuitem", name="Copy", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Copy e2e-copy-vm")).to_be_visible()
    expect(page.get_by_label("Name", exact=True)).to_have_value("e2e-copy-vm (copy)")
    expect(page.get_by_label("Reason")).to_have_value("Copy of e2e-copy-vm")
    page.get_by_label("Name", exact=True).fill("e2e-copy-vm-2")
    page.get_by_label(re.compile(r'The relationships "runs on" \(1\)')).check()
    page.get_by_role("button", name="Copy", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Edit e2e-copy-vm-2")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/ui/cis/[0-9a-f-]{36}/edit$"))
    copy = str(_scalar(demo_database, "select id from cmdb.ci where name = 'e2e-copy-vm-2'"))
    assert copy != vm
    assert _scalar(demo_database, "select lifecycle from cmdb.ci where id = %s", copy) == "planned"
    assert _scalar(demo_database, "select attrs ->> 'cpu_count' from cmdb.ci where id = %s", copy) == "4"
    assert _scalar(demo_database, "select count(*) from cmdb.ci_identifier where ci_id = %s", copy) == 0
    assert _scalar(demo_database, "select count(*) from cmdb.ci_rel where source_ci_id = %s and deleted_at is null",
                   copy) == 1  # fmt: skip
    reason = _scalar(demo_database, "select cs.reason from cmdb.ci_history h join cmdb.change_set cs "
                                    "on cs.id = h.change_set_id where h.ci_id = %s", copy)  # fmt: skip
    assert reason == "Copy of e2e-copy-vm"
    # Cancel on the edit form opens the copy.
    page.get_by_role("link", name="Cancel").click()
    expect(page.get_by_role("heading", level=1, name="e2e-copy-vm-2", exact=True)).to_be_visible()
    expect(page.get_by_role("region", name="runs on")).to_be_visible()
