"""End-to-end UI tests of locations (roadmap 2.6, ADR 0019).

Same harness as tests/test_e2e_ui.py (sign-in off, the demo estate); the module-scoped fixtures give this file its own
database. Each test places the demo datacenter `demo-dc-north` in a building of a site, with a room in it, through SQL
(the demo estate has no other place). `ci/e2e` runs this file.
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

# Places around demo-dc-north, and a server in the room. Run once per database: a place that exists is skipped.
PLACES = b"""
select cmdb.begin_change('e2e', 'Places for the location tests', gen_random_uuid(), null);
insert into cmdb.ci (class_id, name, lifecycle, attrs)
select k.id, v.name, 'active', v.attrs::jsonb
from (values ('site', 'e2e-site', '{"city": "Lyon", "country": "FR"}'), ('building', 'e2e-building', '{}'),
             ('room', 'e2e-room', '{}'), ('server', 'e2e-loc-srv', '{}')) as v(cls, name, attrs)
join cmdb.ci_class k on k.code = v.cls
where not exists (select 1 from cmdb.ci c where c.name = v.name and c.deleted_at is null);
insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
select t.id, s.id, g.id
from (values ('e2e-building', 'e2e-site'), ('demo-dc-north', 'e2e-building'), ('e2e-room', 'demo-dc-north'),
             ('e2e-loc-srv', 'e2e-room')) as v(source, target)
join cmdb.rel_type t on t.code = 'located_in'
join cmdb.ci s on s.name = v.source and s.deleted_at is null
join cmdb.ci g on g.name = v.target and g.deleted_at is null
where not exists (select 1 from cmdb.ci_rel r where r.source_ci_id = s.id and r.rel_type_id = t.id
                  and r.deleted_at is null);
"""


@pytest.fixture
def places(demo_database: str) -> str:
    with psycopg.connect(demo_database) as conn:  # one transaction: every write needs a change set
        conn.execute(PLACES)
    return demo_database


def _ci(url: str, name: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select id from cmdb.ci where name = %s and deleted_at is null", (name,)).fetchone()
    assert row is not None
    return str(row[0])


def _location(page: Page) -> str:
    """The text of the Location fact of an item page."""
    return (
        page.locator("dl.facts dt", has_text=re.compile(r"^\s*Location\s*$"))
        .locator("xpath=following-sibling::dd[1]")
        .inner_text()
    )


def test_e2e_the_locations_page_shows_the_tree_of_places(page: Page, places: str) -> None:
    page.goto("/ui/")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Locations").click()
    expect(page).to_have_title("Locations · Cairn")
    expect(page.get_by_role("heading", level=1, name="Locations")).to_be_visible()
    tree = page.get_by_role("tree", name="Locations")
    site = tree.get_by_role("treeitem").filter(has=page.get_by_role("link", name="e2e-site", exact=True))
    expect(site).to_have_attribute("aria-expanded", "true")
    building = tree.get_by_role("treeitem").filter(has=page.get_by_role("link", name="e2e-building", exact=True))
    expect(building).to_contain_text("Building")
    expect(tree.get_by_role("link", name="demo-dc-north", exact=True)).to_have_count(0)  # under a closed branch
    building.focus()
    page.keyboard.press("ArrowRight")
    expect(tree.get_by_role("link", name="demo-dc-north", exact=True)).to_be_visible()
    page.get_by_role("button", name="Expand all").click()
    room = tree.get_by_role("treeitem").filter(has=page.get_by_role("link", name="e2e-room", exact=True))
    expect(room).to_contain_text("1 item")
    expect(room).to_have_attribute("aria-level", "4")
    # The other demo datacenter is in no place: a root.
    south = tree.get_by_role("treeitem").filter(has=page.get_by_role("link", name="demo-dc-south", exact=True))
    expect(south).to_have_attribute("aria-level", "1")
    tree.get_by_role("link", name="e2e-room", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="e2e-room")).to_be_visible()


def test_e2e_an_item_shows_its_full_location_and_links_to_each_place(page: Page, places: str) -> None:
    page.goto(f"/ui/cis/{_ci(places, 'e2e-loc-srv')}")
    expect(page.get_by_role("heading", level=1, name="e2e-loc-srv")).to_be_visible()
    expect(page.locator("dd.location-path")).to_be_visible()
    assert re.sub(r"\s+", " ", _location(page)).strip() == "e2e-site > e2e-building > demo-dc-north > e2e-room"
    page.locator("dd.location-path").get_by_role("link", name="e2e-building", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="e2e-building")).to_be_visible()
    assert _location(page).strip() == "e2e-site"
    page.goto(f"/ui/cis/{_ci(places, 'demo-app-billing')}")
    expect(page.get_by_role("heading", level=1, name="demo-app-billing")).to_be_visible()
    expect(page.locator("dd.location-path")).to_have_count(0)


def test_e2e_link_an_item_to_a_room_and_see_its_location(page: Page, places: str) -> None:
    page.goto("/ui/cis/new?class=virtual_machine")
    page.get_by_label("Name", exact=True).fill("e2e-loc-vm")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="e2e-loc-vm", exact=True)).to_be_visible()
    expect(page.locator("dd.location-path")).to_have_count(0)
    # Changed for UX plan U12: the form stays closed until its button is clicked.
    page.get_by_role("button", name="Add a relationship", exact=True).click()
    form = page.get_by_role("form", name="Add a relationship")
    form.get_by_label("Relationship", exact=True).select_option(label="is located in · Location")
    form.get_by_role("searchbox").fill("e2e-room")
    expect(form.get_by_role("radio")).to_have_count(1)
    form.get_by_role("radio", name=re.compile(r"e2e-room")).check()
    form.get_by_role("button", name="Add").click()
    expect(page.locator("dd.location-path")).to_contain_text("e2e-room")
    assert re.sub(r"\s+", " ", _location(page)).strip() == "e2e-site > e2e-building > demo-dc-north > e2e-room"
