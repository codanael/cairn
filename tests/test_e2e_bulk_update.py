"""End-to-end UI tests, phase 6 step 14: bulk modify (roadmap 6.7, part 2, ADR 0060).

Same harness as tests/test_e2e_ui.py (module scope: this file gets its own database, server and browser). The items
are written here with names that start with `e2e-bulkmod-`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import re
from urllib.parse import quote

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


def _items(url: str, *names: str) -> list[str]:
    """Live applications with these names, written in one change set by a sync (no lock by hand)."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Bulk modify e2e test', gen_random_uuid(), null, 'sync')")
        rows = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle) select k.id, n, 'active' "
            b"from cmdb.ci_class k cross join unnest(%s::text[]) n where k.code = 'application' "
            b"order by n returning id::text",
            (list(names),),
        ).fetchall()
    return [str(r[0]) for r in rows]


def _state(url: str, *ids: str) -> list[tuple[object, ...]]:
    """For each item of `ids`: its lifecycle, its criticality, and the reason of the change set of its last version."""
    with psycopg.connect(url) as conn:
        return conn.execute(
            b"select c.lifecycle, c.criticality, (select s.reason from cmdb.ci_history h "
            b"join cmdb.change_set s on s.id = h.change_set_id where h.ci_id = c.id "
            b"order by h.row_version desc limit 1) "
            b"from cmdb.ci c join unnest(%s::uuid[]) with ordinality u(id, n) on u.id = c.id order by u.n",
            (list(ids),),
        ).fetchall()


def _search(prefix: str) -> str:
    query = {"v": 1, "class": "application", "where": {"field": "name", "op": "starts_with", "value": prefix}}
    return f"/ui/search?query={quote(json.dumps(query, separators=(',', ':')))}"


def test_e2e_tick_results_choose_a_value_preview_and_change_them_with_a_reason(page: Page, demo_database: str) -> None:
    a, b, c = _items(demo_database, "e2e-bulkmod-a1", "e2e-bulkmod-a2", "e2e-bulkmod-a3")
    page.goto(_search("e2e-bulkmod-a"))
    expect(page.get_by_role("table")).to_contain_text("e2e-bulkmod-a3")
    expect(page.locator("#s-change-ticked")).to_be_disabled()
    page.get_by_role("checkbox", name="Tick e2e-bulkmod-a1").check()
    page.get_by_role("checkbox", name="Tick e2e-bulkmod-a2").check()
    page.locator("#s-change-ticked").click()

    expect(page).to_have_url(re.compile(r"/ui/bulk/update$"))
    expect(page.get_by_role("heading", level=1, name="Change items")).to_be_visible()
    expect(page.locator("#bulk-chosen")).to_contain_text("The 2 items you ticked")
    page.get_by_role("checkbox", name="Business criticality").check()
    page.get_by_label("New business criticality").select_option("high")
    page.get_by_role("button", name="Preview").click()
    expect(page.locator("#bulk-count")).to_have_text("2 items will change.")
    expect(page.locator("#bulk-items")).to_contain_text("e2e-bulkmod-a2")
    expect(page.locator("#bulk-items")).not_to_contain_text("e2e-bulkmod-a3")
    expect(page.locator("#bulk-locks")).to_contain_text("locks these fields against the sources on 2 items")
    page.get_by_role("button", name="Continue").click()

    change = page.get_by_role("button", name="Change 2 items")
    change.click()
    expect(page.locator("#bulk-reason-err")).to_contain_text("Say why")
    page.get_by_label("Reason").fill("Billing is critical now")
    change.click()
    expect(page.locator("#bulk-done")).to_have_text(re.compile(r"2 items changed\."))
    assert _state(demo_database, a, b, c) == [
        ("active", "high", "Billing is critical now"),
        ("active", "high", "Billing is critical now"),
        ("active", None, "Bulk modify e2e test"),
    ]


def test_e2e_an_item_the_rules_refuse_blocks_the_change_of_every_result(page: Page, demo_database: str) -> None:
    a, b = _items(demo_database, "e2e-bulkmod-b1", "e2e-bulkmod-b2")
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'plan one again', gen_random_uuid(), null, 'sync')")
        conn.execute(b"update cmdb.ci set lifecycle = 'planned' where id = %s", (b,))
        conn.execute(
            b"insert into metamodel.lifecycle_transition (class_id, from_state, to_state) "
            b"select id, 'active', 'maintenance' from cmdb.ci_class where code = 'application'"
        )
    try:
        page.goto(_search("e2e-bulkmod-b"))
        expect(page.get_by_role("table")).to_contain_text("e2e-bulkmod-b2")
        page.get_by_role("button", name="Change all 2 results").click()
        expect(page.locator("#bulk-chosen")).to_contain_text("Every result of")
        page.get_by_role("checkbox", name="Lifecycle").check()
        page.get_by_label("New lifecycle").select_option("maintenance")
        page.get_by_role("button", name="Preview").click()
        expect(page.locator("#bulk-refused")).to_contain_text("e2e-bulkmod-b2: the lifecycle cannot go from Planned")
        expect(page.get_by_role("button", name="Continue")).to_be_disabled()
    finally:
        with psycopg.connect(demo_database) as conn:
            conn.execute(b"select cmdb.begin_change('e2e', 'clean up', gen_random_uuid(), null)")
            conn.execute(
                b"delete from metamodel.lifecycle_transition where class_id = "
                b"(select id from cmdb.ci_class where code = 'application') and from_state = 'active' "
                b"and to_state = 'maintenance'"
            )
    assert [s[0] for s in _state(demo_database, a, b)] == ["active", "planned"]


def test_e2e_a_set_that_changed_since_the_preview_is_not_changed(page: Page, demo_database: str) -> None:
    a, b = _items(demo_database, "e2e-bulkmod-c1", "e2e-bulkmod-c2")
    page.goto("/ui/bulk/update")
    page.get_by_label("Ids of the items, one per line").fill(f"{a}\n{b}")
    page.get_by_role("checkbox", name="Business criticality").check()
    page.get_by_label("New business criticality").select_option("low")
    page.get_by_role("button", name="Preview").click()
    expect(page.locator("#bulk-count")).to_have_text("2 items will change.")
    page.get_by_role("button", name="Continue").click()
    page.get_by_label("Reason").fill("Clean up")
    # Someone else deletes one of them meanwhile.
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('someone', 'gone', gen_random_uuid(), null)")
        conn.execute(b"update cmdb.ci set deleted_at = now() where id = %s", (b,))
    page.get_by_role("button", name="Change 2 items").click()
    expect(page.get_by_role("alert")).to_contain_text("The items changed since the preview. Nothing was changed.")
    expect(page.locator("#bulk-count")).to_have_text("1 item will change.")
    expect(page.locator("#bulk-missing")).to_contain_text("1 item of the list is deleted")
    assert _state(demo_database, a)[0][1] is None
