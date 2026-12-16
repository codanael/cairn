"""End-to-end UI tests of the racks and power class pack (roadmap 3.5, ADR 0026, migration 0028): units of a rack.

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. A rack in a room, with a server in two units and a PDU with no position, is written
through SQL (the small demo estate has no rack). The tests run in order. `ci/e2e` runs this file.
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
RACK = b"""
select cmdb.begin_change('e2e', 'A rack for the rack tests', gen_random_uuid(), null);
insert into cmdb.ci (class_id, name, lifecycle, attrs)
select k.id, v.name, 'active', v.attrs::jsonb
from (values ('room', 'e2e-room', '{}'), ('rack', 'e2e-rack', '{"height_u": 12}'), ('server', 'e2e-srv', '{}'),
             ('pdu', 'e2e-pdu', '{}'), ('network_switch', 'e2e-sw', '{}')) as v(cls, name, attrs)
join cmdb.ci_class k on k.code = v.cls
where not exists (select 1 from cmdb.ci c where c.name = v.name and c.deleted_at is null);
insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id, attrs)
select t.id, s.id, g.id, v.attrs::jsonb
from (values ('e2e-rack', 'e2e-room', '{}'), ('e2e-srv', 'e2e-rack', '{"position_u": 3, "height_units": 2}'),
             ('e2e-pdu', 'e2e-rack', '{}')) as v(source, target, attrs)
join cmdb.rel_type t on t.code = 'located_in'
join cmdb.ci s on s.name = v.source and s.deleted_at is null
join cmdb.ci g on g.name = v.target and g.deleted_at is null
where not exists (select 1 from cmdb.ci_rel r where r.source_ci_id = s.id and r.rel_type_id = t.id
                  and r.deleted_at is null);
"""


@pytest.fixture
def rack(demo_database: str) -> str:
    with psycopg.connect(demo_database) as conn:  # one transaction: every write needs a change set
        conn.execute(RACK)
    return demo_database


def _ci(url: str, name: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select id from cmdb.ci where name = %s and deleted_at is null", (name,)).fetchone()
        assert row is not None, name
        return str(row[0])


def test_e2e_the_page_of_a_rack_shows_its_units_from_the_top(page: Page, rack: str) -> None:
    page.goto(f"/ui/cis/{_ci(rack, 'e2e-rack')}")
    expect(page.get_by_role("heading", level=2, name="Units")).to_be_visible()
    expect(page.locator("#rack-usage")).to_have_text("2 of 12 units taken")
    table = page.get_by_role("table", name="Units of e2e-rack, from the top")
    expect(table.locator("tbody tr")).to_have_count(12)
    expect(table.locator("tbody tr").first.locator("th")).to_have_text("12")
    server = table.get_by_role("link", name="e2e-srv")
    expect(server).to_be_visible()
    expect(table.locator("td[rowspan='2']")).to_contain_text("e2e-srv")
    expect(page.locator("#rack-unplaced")).to_contain_text("e2e-pdu")
    server.click()
    expect(page.locator(".location-path")).to_contain_text("e2e-room > e2e-rack")


def test_e2e_an_item_goes_to_free_units_and_taken_units_are_refused(page: Page, rack: str) -> None:
    page.goto(f"/ui/cis/{_ci(rack, 'e2e-sw')}")
    # Changed for UX plan U12: the form stays closed until its button is clicked.
    page.get_by_role("button", name="Add a relationship", exact=True).click()
    form = page.locator("app-rel-add form")
    form.get_by_label("Relationship").select_option(label="is located in · Location")
    form.get_by_role("searchbox", name="Location").fill("e2e-rack")
    form.get_by_role("radio", name=re.compile("e2e-rack")).check()
    form.get_by_role("textbox", name="Position (lowest unit)").fill("4")
    form.get_by_role("button", name="Add").click()
    expect(form.get_by_role("alert")).to_contain_text("units 4 to 4 of the rack are taken by e2e-srv")
    form.get_by_role("textbox", name="Position (lowest unit)").fill("7")
    form.get_by_role("button", name="Add").click()
    expect(page.get_by_role("region", name="is located in")).to_contain_text("e2e-rack")

    page.goto(f"/ui/cis/{_ci(rack, 'e2e-rack')}")
    expect(page.locator("#rack-usage")).to_have_text("3 of 12 units taken")
    row = page.get_by_role("table", name="Units of e2e-rack, from the top").get_by_role("row", name=re.compile("^7"))
    expect(row).to_contain_text("e2e-sw")
