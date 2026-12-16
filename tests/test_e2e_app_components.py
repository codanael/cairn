"""End-to-end UI tests, roadmap 8.1 (ADR 0049, migration 0053): components of an application.

- A person makes a component from the page of an application ("New component"), adds it to the application and links
  an instance to it; the "Components" section of the application shows the component and its instance.
- The section shows the kind, the keys in the delivery tools (a Git URL) and the instances not linked to a component.

Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database. Every item a test
writes has a name that starts with `e2e-comp`. `ci/e2e` runs this file.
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


def _link(url: str, rel: str, source: str, target: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Link for an e2e test', gen_random_uuid(), null)")
        conn.execute(
            b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)"
            b" select t.id, %s, %s from cmdb.rel_type t where t.code = %s",
            (source, target, rel),
        )


def _identify(url: str, ci: str, kind: str, value: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Identifier for an e2e test', gen_random_uuid(), null)")
        conn.execute(b"insert into cmdb.ci_identifier (ci_id, kind, value) values (%s, %s, %s)", (ci, kind, value))


def _add_link(page: Page, choice: str, other: str) -> None:
    # The form "Add a relationship" of the item page: an application page also has the form of its APIs.
    # Changed for UX plan U12: the form stays closed until its button is clicked.
    page.get_by_role("button", name="Add a relationship", exact=True).click()
    form = page.locator("app-rel-add form").filter(
        has=page.get_by_role("heading", name="Add a relationship", exact=True)
    )
    form.get_by_label("Relationship").select_option(label=choice)
    form.get_by_role("searchbox").fill(other)
    form.get_by_role("radio", name=re.compile(other)).check()
    form.get_by_role("button", name="Add").click()


def test_e2e_a_person_makes_a_component_and_sees_it_with_its_instance(page: Page, demo_database: str) -> None:
    app = _make(demo_database, "application", "e2e-comp-shop")
    inst = _make(demo_database, "application_instance", "e2e-comp-shop-prod", {"environment": "production"})
    _link(demo_database, "contains", app, inst)

    page.goto(f"/ui/cis/{app}")
    section = page.locator("app-app-components")
    expect(section.get_by_role("heading", level=2, name="Components")).to_be_visible()
    expect(section.get_by_text("No components are recorded.")).to_be_visible()

    section.get_by_role("link", name="New component").click()
    expect(page.get_by_role("heading", level=1, name="New configuration item")).to_be_visible()
    expect(page.get_by_label("Class")).to_have_value("component")
    page.get_by_label("Name", exact=True).fill("e2e-comp-shop-api")
    page.get_by_label("Kind").select_option(label="Back end")
    page.get_by_label("Language").select_option(label="Java")
    page.get_by_label("Reason").fill("e2e test")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="e2e-comp-shop-api", exact=True)).to_be_visible()

    page.goto(f"/ui/cis/{app}")
    _add_link(page, "contains · Component", "e2e-comp-shop-api")
    expect(page.get_by_role("region", name="contains")).to_contain_text("e2e-comp-shop-api")

    page.goto(f"/ui/cis/{inst}")
    _add_link(page, "is an instance of · Component", "e2e-comp-shop-api")
    expect(page.get_by_role("region", name="is an instance of")).to_contain_text("e2e-comp-shop-api")

    page.goto(f"/ui/cis/{app}")
    row = page.locator("#components tbody tr").filter(has_text="e2e-comp-shop-api")
    expect(row).to_contain_text("Back end · Java")
    expect(row.get_by_role("link", name="e2e-comp-shop-prod")).to_be_visible()
    expect(row).to_contain_text("e2e-comp-shop-prod · production")
    expect(page.locator("#components-other")).to_have_count(0)
    row.get_by_role("link", name="e2e-comp-shop-api").click()
    expect(page.get_by_role("heading", level=1, name="e2e-comp-shop-api", exact=True)).to_be_visible()
    expect(page.get_by_role("region", name="has instance")).to_contain_text("e2e-comp-shop-prod")


def test_e2e_the_section_shows_keys_and_the_instances_without_a_component(page: Page, demo_database: str) -> None:
    app = _make(demo_database, "application", "e2e-comp-pay")
    comp = _make(demo_database, "component", "e2e-comp-pay-ui", {"component_kind": "frontend", "build_tool": "npm"})
    test = _make(demo_database, "application_instance", "e2e-comp-pay-test", {"environment": "test"})
    _link(demo_database, "contains", app, comp)
    _link(demo_database, "contains", app, test)
    _identify(demo_database, comp, "git_url", "git@git.example:pay/pay-ui.git")

    page.goto(f"/ui/cis/{app}")
    row = page.locator("#components tbody tr").filter(has_text="e2e-comp-pay-ui")
    expect(row).to_contain_text("Front end · npm")
    expect(row).to_contain_text("Git URL: git@git.example:pay/pay-ui.git")
    expect(row).to_contain_text("No instance is recorded.")
    expect(page.locator("#components-other")).to_contain_text("not linked to one of its components")
    expect(page.locator("#components-other + ul").get_by_role("link", name="e2e-comp-pay-test")).to_be_visible()

    # Not an application: no section.
    page.goto(f"/ui/cis/{test}")
    expect(page.get_by_role("heading", level=1, name="e2e-comp-pay-test", exact=True)).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="History")).to_be_visible()
    expect(page.locator("app-app-components")).to_have_count(0)
