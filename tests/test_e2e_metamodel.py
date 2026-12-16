"""End-to-end UI tests of the data model page (roadmap 3.1, ADR 0020).

Same harness as tests/test_e2e_ui.py (sign-in off, so the user may change the data model, as an administrator); the
module-scoped fixtures give this file its own database. An administrator adds a class with a web address attribute on
the Data model page, then creates an item of it with the usual form: no code change. `ci/e2e` runs this file.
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


def test_e2e_an_administrator_adds_a_class_with_a_web_address_and_creates_an_item_of_it(
    page: Page, demo_database: str
) -> None:
    page.goto("/ui/")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Data model").click()
    expect(page).to_have_title(re.compile(r"Data model · Cairn$"))
    expect(page.get_by_role("heading", level=1, name="Data model")).to_be_visible()
    classes = page.get_by_role("navigation", name="Classes")
    expect(classes.get_by_role("link", name="Server", exact=True)).to_be_visible()

    # A new class under the root.
    page.get_by_role("button", name="Add a class under it").click()
    form = page.get_by_role("form", name="Add a class")
    form.get_by_label("Code").fill("e2e_saas_app")
    form.get_by_label("Label").fill("E2E SaaS application")
    form.get_by_label("Reason").fill("new kind of item")
    form.get_by_role("button", name="Add the class").click()
    expect(page.get_by_role("status")).to_have_text("The class is added.")
    classes.get_by_role("link", name="E2E SaaS application").click()
    expect(page.get_by_role("heading", level=2, name="E2E SaaS application")).to_be_visible()
    expect(page).to_have_url(re.compile(r"class=e2e_saas_app"))

    # A web address attribute, with a help text (UX plan U17: in the tab Attributes).
    tabs = page.get_by_role("navigation", name="Parts of the data model")
    tabs.get_by_role("link", name="Attributes", exact=True).click()
    page.get_by_role("button", name="Add an attribute").click()
    form = page.get_by_role("form", name="Add an attribute")
    form.get_by_label("Code").fill("portal")
    form.get_by_label("Label").fill("Portal")
    form.get_by_label("Type").select_option(label="Web address")
    form.get_by_label("Help text").fill("The sign-in page of the vendor")
    form.get_by_role("button", name="Add the attribute").click()
    expect(page.get_by_role("status")).to_have_text("The attribute is saved.")
    own = page.get_by_role("table", name="Attributes of E2E SaaS application")
    expect(own.get_by_role("row", name=re.compile("Portal"))).to_contain_text("Web address")
    tabs.get_by_role("link", name="Recent changes").click()
    changes = page.get_by_role("table", name="Recent changes of the data model, newest first")
    expect(changes).to_contain_text("Attribute added: e2e_saas_app.portal")
    expect(changes).to_contain_text("Class added: e2e_saas_app")
    assert _scalar(demo_database, "select data_type from cmdb.attr_def where code = 'portal'") == "url"

    # The item form offers the new class and its attribute at once, and checks the web address.
    page.goto("/ui/cis/new?class=e2e_saas_app")
    page.get_by_label("Name", exact=True).fill("e2e-crm")
    portal = page.get_by_label("Portal")
    expect(page.get_by_text("The sign-in page of the vendor")).to_be_visible()
    portal.fill("javascript:alert(1)")
    page.get_by_role("button", name="Create").click()
    expect(portal).to_have_attribute("aria-invalid", "true")
    expect(page.get_by_text("Portal must be a web address that starts with http:// or https://.")).to_be_visible()
    portal.fill("https://crm.example.org/login")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="e2e-crm")).to_be_visible()
    link = page.locator("dl.facts").get_by_role("link", name="https://crm.example.org/login")
    expect(link).to_have_attribute("href", "https://crm.example.org/login")
    assert (
        _scalar(demo_database, "select attrs->>'portal' from cmdb.ci where name = 'e2e-crm'")
        == "https://crm.example.org/login"
    )


def test_e2e_markdown_text_is_shown_without_its_html(page: Page, demo_database: str) -> None:
    with psycopg.connect(demo_database) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Markdown notes', gen_random_uuid(), null)")
        conn.execute(
            b"insert into cmdb.attr_def (class_id, code, label, data_type) select id, 'e2e_notes', 'Notes', 'markdown' "
            b"from cmdb.ci_class where code = 'application' "
            b"and not exists (select 1 from cmdb.attr_def where code = 'e2e_notes')"
        )
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs) select id, 'e2e-md-app', 'active', %s::jsonb "
            b"from cmdb.ci_class where code = 'application'",
            (
                '{"e2e_notes": "# Runbook\\n\\nRestart **twice**. <img src=x onerror=\\"window.hit=1\\">\\n\\n'
                '- [wiki](https://wiki.example.org/app)\\n- [bad](javascript:window.hit=2)"}',
            ),
        )
        ci_id = conn.execute(b"select id from cmdb.ci where name = 'e2e-md-app'").fetchone()
    assert ci_id is not None
    page.goto(f"/ui/cis/{ci_id[0]}")
    expect(page.get_by_role("heading", level=1, name="e2e-md-app")).to_be_visible()
    notes = page.locator("dl.facts .markdown")
    expect(notes.locator("strong", has_text="twice")).to_be_visible()
    expect(notes).to_contain_text('<img src=x onerror="window.hit=1">')
    expect(notes.locator("img")).to_have_count(0)
    expect(notes.get_by_role("link", name="wiki")).to_have_attribute("href", "https://wiki.example.org/app")
    expect(notes.get_by_role("link", name="bad")).to_have_count(0)
    expect(notes).to_contain_text("[bad](javascript:window.hit=2)")
    assert page.evaluate("window.hit === undefined")
