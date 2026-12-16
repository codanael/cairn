"""End-to-end UI tests, roadmap 8.10 (ADR 0051, migration 0055): the API map, by hand.

- On the page of a component, a person declares an API it consumes, with the criticality and the protocol of the
  link, in the "APIs" section; the section lists it, and the person removes it again.
- The page of an API lists its providers, its consumers with the attributes of each link, and its other versions,
  and draws the API map on demand.
- The impact of an API reaches a blocking consumer, not an optional one.

Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database. Every item a test
writes has a name that starts with `e2e-api`. `ci/e2e` runs this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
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


def _make(url: str, cls: str, name: str, attrs: dict[str, object] | None = None) -> str:
    """Insert an item and return its id; an item of the same name is reused."""
    with psycopg.connect(url) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Item for an e2e test', gen_random_uuid(), null)")
        row = (
            conn.execute(b"select id from cmdb.ci where name = %s and deleted_at is null", (name,)).fetchone()
            or conn.execute(
                b"insert into cmdb.ci (class_id, name, lifecycle, attrs)"
                b" select k.id, %s, 'active', %s::jsonb from cmdb.ci_class k where k.code = %s returning id",
                (name, json.dumps(attrs or {}), cls),
            ).fetchone()
        )
    assert row is not None
    return str(row[0])


def _link(url: str, rel: str, source: str, target: str, attrs: dict[str, object] | None = None) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Link for an e2e test', gen_random_uuid(), null)")
        conn.execute(
            b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id, attrs)"
            b" select t.id, %s, %s, %s::jsonb from cmdb.rel_type t where t.code = %s",
            (source, target, json.dumps(attrs or {}), rel),
        )


def _identify(url: str, ci: str, kind: str, value: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Identifier for an e2e test', gen_random_uuid(), null)")
        conn.execute(b"insert into cmdb.ci_identifier (ci_id, kind, value) values (%s, %s, %s)", (ci, kind, value))


def test_e2e_a_person_declares_an_api_a_component_consumes_and_removes_it(page: Page, demo_database: str) -> None:
    _make(demo_database, "api", "e2e-api-orders v1", {"style": "rest", "version_major": 1})
    comp = _make(demo_database, "component", "e2e-api-shop-backend", {"component_kind": "backend"})

    page.goto(f"/ui/cis/{comp}")
    section = page.locator("app-ci-apis")
    expect(section.get_by_role("heading", level=2, name="APIs", exact=True)).to_be_visible()
    expect(section.locator("#apis-provides-none")).to_contain_text("provides no API")
    expect(section.locator("#apis-consumes-none")).to_contain_text("consumes no API")

    # Changed for UX plan U12: the form stays closed until its button is clicked.
    page.get_by_role("button", name="Add an API it provides or consumes", exact=True).click()
    form = section.locator("app-rel-add form")
    expect(form.get_by_role("heading", name="Add an API it provides or consumes")).to_be_visible()
    form.get_by_label("Relationship").select_option(label="consumes · API")
    form.get_by_role("searchbox").fill("e2e-api-orders")
    form.get_by_role("radio", name=re.compile("e2e-api-orders v1")).check()
    form.get_by_label("Criticality").select_option(label="Optional")
    form.get_by_label("Protocol").select_option(label="HTTPS")
    form.get_by_label("Since version").fill("2.4")
    form.get_by_label("Reason").fill("e2e test")
    form.get_by_role("button", name="Add").click()

    row = section.locator("#apis-consumes tbody tr").filter(has_text="e2e-api-orders v1")
    expect(row).to_contain_text("version 1")
    expect(row).to_contain_text("Optional")
    expect(row).to_contain_text("HTTPS")
    expect(row).to_contain_text("2.4")
    # The relationships of the page show the new link too.
    expect(page.get_by_role("region", name="consumes", exact=True)).to_contain_text("e2e-api-orders v1")

    row.get_by_role("button", name="Remove: consumes e2e-api-orders v1").click()
    row.locator("form").get_by_role("button", name="Remove", exact=True).click()
    expect(section.locator("#apis-consumes-none")).to_be_visible()


def test_e2e_the_page_of_an_api_lists_providers_consumers_versions_and_draws_the_map(
    page: Page, demo_database: str
) -> None:
    v1 = _make(demo_database, "api", "e2e-api-pay v1", {"version_major": 1})
    v2 = _make(demo_database, "api", "e2e-api-pay v2", {"version_major": 2, "style": "rest"})
    _identify(demo_database, v1, "api_id", "e2e-api-pay")
    _identify(demo_database, v2, "api_id", "e2e-api-pay")
    provider = _make(demo_database, "component", "e2e-api-pay-backend")
    blocking = _make(demo_database, "component", "e2e-api-checkout-ui")
    optional = _make(demo_database, "component", "e2e-api-report-batch")
    _link(demo_database, "provides", provider, v2)
    _link(demo_database, "consumes", blocking, v2, {"criticality": "blocking", "auth": "oauth2"})
    _link(demo_database, "consumes", optional, v2, {"criticality": "optional"})

    page.goto(f"/ui/cis/{v2}")
    section = page.locator("app-ci-apis")
    expect(section.locator("#apis-providers").get_by_role("link", name="e2e-api-pay-backend")).to_be_visible()
    row = section.locator("#apis-consumers tbody tr").filter(has_text="e2e-api-checkout-ui")
    expect(row).to_contain_text("Blocking")
    expect(row).to_contain_text("OAuth 2")
    expect(section.locator("#apis-consumers tbody tr").filter(has_text="e2e-api-report-batch")).to_contain_text(
        "Optional"
    )
    expect(section.locator("#apis-versions")).to_contain_text("e2e-api-pay v1 · version 1")

    section.get_by_role("button", name="Show the API map").click()
    graph = section.get_by_role("group", name="API map of e2e-api-pay v2, as a graph")
    expect(graph).to_be_visible()
    for name in ("e2e-api-pay-backend", "e2e-api-checkout-ui", "e2e-api-report-batch"):
        expect(graph.get_by_role("link", name=name)).to_be_visible()
    expect(graph.locator("path.edge.optional")).to_have_count(1)

    # What breaks if this API is down: the blocking consumer, not the optional one.
    page.goto(f"/ui/cis/{v2}?view=impact")
    table = page.locator("table.walk")
    expect(table.get_by_role("link", name="e2e-api-checkout-ui")).to_be_visible()
    expect(table.get_by_role("link", name="e2e-api-report-batch")).to_have_count(0)

    # An application shows only the map.
    app = _make(demo_database, "application", "e2e-api-checkout")
    _link(demo_database, "contains", app, blocking)
    page.goto(f"/ui/cis/{app}")
    section = page.locator("app-ci-apis")
    expect(section.locator("#apis-provides")).to_have_count(0)
    section.get_by_role("button", name="Show the API map").click()
    graph = section.get_by_role("group", name="API map of e2e-api-checkout, as a graph")
    expect(graph.get_by_role("link", name="e2e-api-checkout-ui")).to_be_visible()
    expect(graph.get_by_role("link", name="e2e-api-pay v2")).to_be_visible()
