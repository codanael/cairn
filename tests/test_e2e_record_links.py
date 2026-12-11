"""End-to-end UI tests, roadmap 8.2 (ADR 0050, migration 0054): links from a record to an item, by hand.

- On the page of a component, a person opens "Link a source", picks the tool, finds a repository, picks it and links
  it; the "Linked records" section shows it with its role and who linked it. They unlink it as wrong: it is listed
  under "Links marked wrong".
- The page of the application shows the link of its component, read only.
- The page "Records to link" lists the records with no item; a person links one to an item, and ignores another.

Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database. Every item and
record a test writes has a name that starts with `e2e-rl`. `ci/e2e` runs this file.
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


def _make(url: str, cls: str, name: str) -> str:
    """Insert an item and return its id; an item of the same name is reused."""
    with psycopg.connect(url) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Item for an e2e test', gen_random_uuid(), null)")
        row = (
            conn.execute(b"select id from cmdb.ci where name = %s and deleted_at is null", (name,)).fetchone()
            or conn.execute(
                b"insert into cmdb.ci (class_id, name, lifecycle, attrs)"
                b" select k.id, %s, 'active', '{}' from cmdb.ci_class k where k.code = %s returning id",
                (name, cls),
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


def _records(url: str, source: str, label: str, *keys: str) -> None:
    """A source (made once) and a done run of it with one repository record per key."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Source for an e2e test', gen_random_uuid(), null)")
        conn.execute(
            b"insert into recon.source (code, label, kind, priority, org_id)"
            b" select %s, %s, 'push', 100, (select id from party.organization_info order by name limit 1)"
            b" where not exists (select 1 from recon.source where code = %s)",
            (source, label, source),
        )
        row = conn.execute(
            b"insert into recon.run (source_id, state, run_as_roles, started_by)"
            b" select s.id, 'done', '{importer}', 'e2e' from recon.source s where s.code = %s returning id",
            (source,),
        ).fetchone()
        assert row is not None
        for key in keys:
            payload = json.dumps({"name": key, "url": f"https://git.example/{key}", "default_branch": "main"})
            conn.execute(
                b"insert into recon.source_record (source_id, record_type, external_key, payload, payload_hash,"
                b" first_seen_run, last_seen_run, last_changed_run, status)"
                b" select s.id, 'repository', %s, %s::jsonb, sha256(%s::bytea), %s, %s, %s, 'unmatched'"
                b" from recon.source s where s.code = %s on conflict do nothing",
                (key, payload, payload.encode(), row[0], row[0], row[0], source),
            )


def test_e2e_a_person_links_a_repository_to_a_component_and_unlinks_it(page: Page, demo_database: str) -> None:
    app = _make(demo_database, "application", "e2e-rl-shop")
    comp = _make(demo_database, "component", "e2e-rl-shop-api")
    _link(demo_database, "contains", app, comp)
    _records(demo_database, "e2e-rl-git", "E2E Git", "e2e-rl/shop-api", "e2e-rl/shop-ui")

    page.goto(f"/ui/cis/{comp}")
    section = page.locator("app-record-links")
    expect(section.get_by_role("heading", level=2, name="Linked records")).to_be_visible()
    expect(section.locator("#record-links-none")).to_contain_text("No records of the delivery tools are linked")

    section.get_by_role("button", name="Link a source").click()
    form = section.locator("#link-source")
    form.get_by_label("Tool").select_option(label="E2E Git")
    form.get_by_label("Name, key or URL").fill("shop-api")
    form.get_by_role("button", name="Search").click()
    form.get_by_role("checkbox", name="e2e-rl/shop-api").check()
    expect(form.get_by_label("Role")).to_have_value("source_code")
    form.get_by_label("Reason").fill("e2e test")
    form.get_by_role("button", name="Link", exact=True).click()

    table = section.get_by_role("table", name="Records of E2E Git")
    row = table.locator("tbody tr").filter(has_text="e2e-rl/shop-api")
    expect(row).to_contain_text("Source code")
    expect(row).to_contain_text("Linked by")
    expect(row.get_by_role("link", name="Open in E2E Git")).to_have_attribute(
        "href", "https://git.example/e2e-rl/shop-api"
    )

    # The application shows the link of its component, read only.
    page.goto(f"/ui/cis/{app}")
    app_row = page.locator("app-record-links table tbody tr").filter(has_text="e2e-rl/shop-api")
    expect(app_row.get_by_role("link", name="e2e-rl-shop-api")).to_be_visible()
    expect(page.locator("app-record-links").get_by_role("button")).to_have_count(0)

    # Unlink as wrong.
    page.goto(f"/ui/cis/{comp}")
    row = page.locator("app-record-links table tbody tr").filter(has_text="e2e-rl/shop-api")
    row.get_by_role("button", name="Unlink e2e-rl/shop-api").click()
    row.get_by_label("This link is wrong: never suggest it again").check()
    row.locator(".confirm").get_by_role("button", name="Unlink e2e-rl/shop-api").click()
    expect(page.locator("#record-refusals")).to_contain_text("e2e-rl/shop-api")
    page.locator("#record-links-history summary").click()
    expect(page.locator("#record-links-history")).to_contain_text("Marked wrong: E2E Git e2e-rl/shop-api")


def test_e2e_records_to_link_link_one_and_ignore_another(page: Page, demo_database: str) -> None:
    _make(demo_database, "component", "e2e-rl-pay-api")
    _records(demo_database, "e2e-rl-git2", "E2E Git two", "e2e-rl/pay-api", "e2e-rl/sandbox")

    page.goto("/ui/sources")
    page.get_by_role("link", name="Records to link").click()
    expect(page.get_by_role("heading", level=1, name="Records to link")).to_be_visible()
    page.get_by_label("Source").select_option(label="E2E Git two")
    table = page.locator("#records-to-link")
    expect(table.locator("tbody tr")).to_have_count(2)

    row = table.locator("tbody tr").filter(has_text="e2e-rl/pay-api")
    row.get_by_role("button", name="Link to an item e2e-rl/pay-api").click()
    row.get_by_label("Item name").fill("e2e-rl-pay")
    row.get_by_role("button", name="Search").click()
    row.get_by_role("radio", name=re.compile("e2e-rl-pay-api")).check()
    expect(row.get_by_label("Role")).to_have_value("source_code")
    row.get_by_role("button", name="Link", exact=True).click()
    expect(table.locator("tbody tr")).to_have_count(1)

    table.locator("tbody tr").get_by_role("button", name="Ignore e2e-rl/sandbox").click()
    expect(page.locator("#rtl-none")).to_be_visible()
    page.get_by_label("Show").select_option(label="Ignored records")
    expect(page.locator("#records-to-link")).to_contain_text("e2e-rl/sandbox")
