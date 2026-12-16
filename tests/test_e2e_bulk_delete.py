"""End-to-end UI tests, phase 6 step 13: delete preview and bulk delete (roadmap 6.7, part 1, ADR 0060).

Same harness as tests/test_e2e_ui.py (module scope: this file gets its own database, server and browser). The items
are written here with names that start with `e2e-bulk-`.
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


def _items(url: str, *names: str, cls: str = "application") -> list[str]:
    """Live items of class `cls` with these names, written in one change set."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Bulk delete e2e test', gen_random_uuid(), null)")
        rows = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle) select k.id, n, 'active' "
            b"from cmdb.ci_class k cross join unnest(%s::text[]) n where k.code = %s returning id::text",
            (list(names), cls),
        ).fetchall()
    return [str(r[0]) for r in rows]


def _deleted(url: str, *ids: str) -> list[tuple[object, ...]]:
    """For each deleted item of `ids`: the reason of the change set of its delete."""
    with psycopg.connect(url) as conn:
        return conn.execute(
            b"select h.ci_id::text, s.reason from cmdb.ci_history h join cmdb.change_set s on s.id = h.change_set_id "
            b"where h.ci_id = any (%s::uuid[]) and h.op = 'D' order by h.ci_id",
            (list(ids),),
        ).fetchall()


def _search(prefix: str) -> str:
    query = {"v": 1, "class": "application", "where": {"field": "name", "op": "starts_with", "value": prefix}}
    return f"/ui/search?query={quote(json.dumps(query, separators=(',', ':')))}"


def test_e2e_tick_results_preview_and_delete_them_with_a_reason(page: Page, demo_database: str) -> None:
    a, b, c = _items(demo_database, "e2e-bulk-a1", "e2e-bulk-a2", "e2e-bulk-a3")
    page.goto(_search("e2e-bulk-a"))
    results = page.get_by_role("table")
    expect(results).to_contain_text("e2e-bulk-a3")
    expect(page.locator("#s-delete-ticked")).to_be_disabled()
    page.get_by_role("checkbox", name="Tick e2e-bulk-a1").check()
    page.get_by_role("checkbox", name="Tick e2e-bulk-a2").check()
    page.locator("#s-delete-ticked").click()

    expect(page).to_have_url(re.compile(r"/ui/bulk/delete$"))
    expect(page.get_by_role("heading", level=1, name="Delete items")).to_be_visible()
    expect(page.locator("#bulk-chosen")).to_contain_text("The 2 items you ticked")
    page.get_by_role("button", name="Preview").click()
    expect(page.locator("#bulk-count")).to_have_text("2 items will be deleted.")
    expect(page.locator("#bulk-items")).to_contain_text("e2e-bulk-a2")
    expect(page.locator("#bulk-items")).not_to_contain_text("e2e-bulk-a3")
    expect(page.locator("#delete-rels")).to_have_text("None.")
    page.get_by_role("button", name="Continue").click()

    # The reason is required.
    delete = page.get_by_role("button", name="Delete 2 items")
    delete.click()
    expect(page.locator("#bulk-reason-err")).to_contain_text("Say why")
    assert _deleted(demo_database, a, b) == []
    page.get_by_label("Reason").fill("Retired with the old billing")
    delete.click()
    expect(page.locator("#bulk-done")).to_have_text(re.compile(r"2 items deleted\."))
    assert sorted(_deleted(demo_database, a, b, c)) == sorted(
        [(a, "Retired with the old billing"), (b, "Retired with the old billing")]
    )


def test_e2e_delete_every_result_of_a_search(page: Page, demo_database: str) -> None:
    ids = _items(demo_database, "e2e-bulk-b1", "e2e-bulk-b2", "e2e-bulk-b3")
    page.goto(_search("e2e-bulk-b"))
    expect(page.get_by_role("table")).to_contain_text("e2e-bulk-b3")
    page.get_by_role("button", name="Delete all 3 results").click()
    expect(page.locator("#bulk-chosen")).to_contain_text("Every result of")
    page.get_by_role("button", name="Preview").click()
    expect(page.locator("#bulk-count")).to_have_text("3 items will be deleted.")
    page.get_by_role("button", name="Continue").click()
    page.get_by_label("Reason").fill("Decommissioned")
    page.get_by_role("button", name="Delete 3 items").click()
    expect(page.locator("#bulk-done")).to_contain_text("3 items deleted.")
    assert len(_deleted(demo_database, *ids)) == 3


def test_e2e_a_set_that_changed_since_the_preview_is_not_deleted(page: Page, demo_database: str) -> None:
    a, b = _items(demo_database, "e2e-bulk-c1", "e2e-bulk-c2")
    page.goto("/ui/bulk/delete")
    page.get_by_label("Ids of the items, one per line").fill(f"{a}\n{b}")
    page.get_by_role("button", name="Preview").click()
    expect(page.locator("#bulk-count")).to_have_text("2 items will be deleted.")
    page.get_by_role("button", name="Continue").click()
    page.get_by_label("Reason").fill("Clean up")
    # Someone else deletes one of them meanwhile.
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('someone', 'gone', gen_random_uuid(), null)")
        conn.execute(b"update cmdb.ci set deleted_at = now() where id = %s", (b,))
    page.get_by_role("button", name="Delete 2 items").click()
    expect(page.get_by_role("alert")).to_contain_text("The items changed since the preview. Nothing was deleted.")
    expect(page.locator("#bulk-count")).to_have_text("1 item will be deleted.")
    expect(page.locator("#bulk-missing")).to_contain_text("1 item of the list is already deleted")
    assert _deleted(demo_database, a) == []


def test_e2e_deleting_one_item_shows_what_the_delete_does_first(page: Page, demo_database: str) -> None:
    (app,) = _items(demo_database, "e2e-bulk-d1")
    (inst,) = _items(demo_database, "e2e-bulk-d1-inst", cls="application_instance")
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'link', gen_random_uuid(), null)")
        conn.execute(
            b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id) "
            b"select t.id, %s, %s from cmdb.rel_type t where t.code = 'contains'",
            (app, inst),
        )
    # The application needs its instance: deleting the instance impacts it.
    page.goto(f"/ui/cis/{inst}")
    expect(page.get_by_role("heading", level=1, name="e2e-bulk-d1-inst", exact=True)).to_be_visible()
    # Changed for UX plan U11: the action is in "More" now (idea 5), with the same name.
    page.get_by_role("button", name="More", exact=True).click()
    page.locator("#delete-ci").click()
    expect(page.locator("#delete-rels")).to_contain_text("is contained in (1): e2e-bulk-d1")
    expect(page.locator("#delete-impact")).to_contain_text("1 item depends on it")
    page.locator("form.confirm").get_by_role("button", name="Delete", exact=True).click()
    expect(page).to_have_url(re.compile(r"/ui/$"))
    assert len(_deleted(demo_database, inst)) == 1
