"""End-to-end UI tests of the CI groups class pack (roadmap 3.5, ADR 0026, migration 0030): members of a group.

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. A group with two VMs is written through SQL (the small demo estate has no group). The tests
run in order. `ci/e2e` runs this file.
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

# Run once per database: what exists is skipped.
GROUP = b"""
select cmdb.begin_change('e2e', 'A group for the group tests', gen_random_uuid(), null);
insert into cmdb.ci (class_id, name, lifecycle, attrs)
select k.id, v.name, 'active', v.attrs::jsonb
from (values ('ci_group', 'e2e-wave-1', '{"group_kind": "patch_group"}'), ('virtual_machine', 'e2e-vm-a', '{}'),
             ('virtual_machine', 'e2e-vm-b', '{}'), ('virtual_machine', 'e2e-vm-c', '{}')) as v(cls, name, attrs)
join cmdb.ci_class k on k.code = v.cls
where not exists (select 1 from cmdb.ci c where c.name = v.name and c.deleted_at is null);
insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
select t.id, s.id, g.id
from (values ('e2e-vm-a'), ('e2e-vm-b')) as v(source)
join cmdb.rel_type t on t.code = 'in_group'
join cmdb.ci s on s.name = v.source and s.deleted_at is null
join cmdb.ci g on g.name = 'e2e-wave-1' and g.deleted_at is null
where not exists (select 1 from cmdb.ci_rel r where r.source_ci_id = s.id and r.rel_type_id = t.id
                  and r.deleted_at is null);
"""


@pytest.fixture
def group(demo_database: str) -> str:
    with psycopg.connect(demo_database) as conn:  # one transaction: every write needs a change set
        conn.execute(GROUP)
    return demo_database


def _ci(url: str, name: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select id from cmdb.ci where name = %s and deleted_at is null", (name,)).fetchone()
        assert row is not None, name
        return str(row[0])


def test_e2e_the_page_of_a_group_shows_its_members_by_class(page: Page, group: str) -> None:
    page.goto(f"/ui/cis/{_ci(group, 'e2e-wave-1')}")
    expect(page.get_by_role("heading", level=2, name="Members")).to_be_visible()
    expect(page.locator("#group-count")).to_have_text("2 members")
    table = page.get_by_role("table", name="Members of e2e-wave-1, by class")
    expect(table.locator("tbody tr")).to_have_count(1)
    expect(table.locator("tbody tr th")).to_have_text("Virtual machine")
    table.get_by_role("link", name="e2e-vm-a").click()
    expect(page.get_by_role("region", name="is in group")).to_contain_text("e2e-wave-1")


def test_e2e_a_ci_joins_a_group_from_its_page(page: Page, group: str) -> None:
    page.goto(f"/ui/cis/{_ci(group, 'e2e-vm-c')}")
    # Changed for UX plan U12: the form stays closed until its button is clicked.
    page.get_by_role("button", name="Add a relationship", exact=True).click()
    form = page.locator("app-rel-add form")
    form.get_by_label("Relationship").select_option(label="is in group · CI group")
    form.get_by_role("searchbox", name="CI group").fill("e2e-wave")
    form.get_by_role("radio", name=re.compile("e2e-wave-1")).check()
    form.get_by_role("button", name="Add").click()
    expect(page.get_by_role("region", name="is in group")).to_contain_text("e2e-wave-1")

    page.goto(f"/ui/cis/{_ci(group, 'e2e-wave-1')}")
    expect(page.locator("#group-count")).to_have_text("3 members")
    expect(page.get_by_role("table", name="Members of e2e-wave-1, by class")).to_contain_text("e2e-vm-c")
