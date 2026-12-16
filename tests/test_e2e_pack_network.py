"""End-to-end UI tests of the network class pack (roadmap 3.5, ADR 0026, migration 0026): the addresses of a subnet.

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. A subnet with two addresses is written through SQL (the small demo estate has no network);
the tests open its page, then link more addresses to it from the page of an address. They run in order. `ci/e2e` runs
this file.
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

# A subnet with two addresses, one assigned to the demo server demo-esx-01, and two addresses in no subnet. Run once
# per database: what exists is skipped.
NETWORK = b"""
select cmdb.begin_change('e2e', 'A subnet for the network tests', gen_random_uuid(), null);
insert into cmdb.ci (class_id, name, lifecycle, attrs)
select k.id, v.name, 'active', v.attrs::jsonb
from (values ('subnet', 'e2e-lan', '{"network": "10.7.0.0/24"}'),
             ('ip_address', 'e2e-ip-a', '{"address": "10.7.0.20", "allocation": "static"}'),
             ('ip_address', 'e2e-ip-b', '{"address": "10.7.0.3", "dns_name": "b.example.local"}'),
             ('ip_address', 'e2e-ip-c', '{"address": "10.7.0.9"}'),
             ('ip_address', 'e2e-ip-out', '{"address": "10.8.0.1"}')) as v(cls, name, attrs)
join cmdb.ci_class k on k.code = v.cls
where not exists (select 1 from cmdb.ci c where c.name = v.name and c.deleted_at is null);
insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
select t.id, s.id, g.id
from (values ('in_subnet', 'e2e-ip-a', 'e2e-lan'), ('in_subnet', 'e2e-ip-b', 'e2e-lan'),
             ('assigned_to', 'e2e-ip-a', 'demo-esx-01')) as v(rel, source, target)
join cmdb.rel_type t on t.code = v.rel
join cmdb.ci s on s.name = v.source and s.deleted_at is null
join cmdb.ci g on g.name = v.target and g.deleted_at is null
where not exists (select 1 from cmdb.ci_rel r where r.source_ci_id = s.id and r.rel_type_id = t.id
                  and r.deleted_at is null);
"""


@pytest.fixture
def network(demo_database: str) -> str:
    with psycopg.connect(demo_database) as conn:  # one transaction: every write needs a change set
        conn.execute(NETWORK)
    return demo_database


def _ci(url: str, name: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select id from cmdb.ci where name = %s and deleted_at is null", (name,)).fetchone()
        assert row is not None, name
        return str(row[0])


def _addresses(page: Page) -> list[str]:
    return [t.strip() for t in page.locator("#subnet-addresses tbody th").all_inner_texts()]


def test_e2e_the_page_of_a_subnet_lists_its_addresses_by_address(page: Page, network: str) -> None:
    page.goto(f"/ui/cis/{_ci(network, 'e2e-lan')}")
    expect(page.get_by_role("heading", level=2, name="Addresses")).to_be_visible()
    expect(page.locator("#subnet-usage")).to_have_text("2 of 256 addresses recorded")
    table = page.get_by_role("table", name="Addresses of 10.7.0.0/24, by address")
    expect(table.locator("tbody tr")).to_have_count(2)
    assert _addresses(page) == ["10.7.0.3", "10.7.0.20"]  # as addresses, not as text
    row = table.get_by_role("row", name=re.compile("10.7.0.20"))
    expect(row).to_contain_text("Static")
    row.get_by_role("link", name="demo-esx-01").click()
    expect(page.get_by_role("heading", level=1, name="demo-esx-01")).to_be_visible()
    expect(page.get_by_role("region", name="has IP address")).to_contain_text("e2e-ip-a")


def test_e2e_an_address_outside_the_network_is_refused_and_a_new_one_is_listed(page: Page, network: str) -> None:
    page.goto(f"/ui/cis/{_ci(network, 'e2e-ip-out')}")
    # Changed for UX plan U12: the form stays closed until its button is clicked.
    page.get_by_role("button", name="Add a relationship", exact=True).click()
    form = page.locator("app-rel-add form")
    form.get_by_label("Relationship").select_option(label="is in subnet · Subnet")
    form.get_by_role("searchbox", name="Subnet").fill("e2e-lan")
    form.get_by_role("radio", name=re.compile("e2e-lan")).check()
    form.get_by_role("button", name="Add").click()
    expect(form.get_by_role("alert")).to_contain_text("10.8.0.1 is not inside the network 10.7.0.0/24")

    page.goto(f"/ui/cis/{_ci(network, 'e2e-ip-c')}")
    # Changed for UX plan U12: the form stays closed until its button is clicked.
    page.get_by_role("button", name="Add a relationship", exact=True).click()
    form = page.locator("app-rel-add form")
    form.get_by_label("Relationship").select_option(label="is in subnet · Subnet")
    form.get_by_role("searchbox", name="Subnet").fill("e2e-lan")
    form.get_by_role("radio", name=re.compile("e2e-lan")).check()
    form.get_by_role("button", name="Add").click()
    expect(page.get_by_role("region", name="is in subnet")).to_contain_text("e2e-lan")

    page.goto(f"/ui/cis/{_ci(network, 'e2e-lan')}")
    expect(page.locator("#subnet-usage")).to_have_text("3 of 256 addresses recorded")
    assert _addresses(page) == ["10.7.0.3", "10.7.0.9", "10.7.0.20"]
