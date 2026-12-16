"""End-to-end UI tests, phase 5 step 10 (ADR 0048, migration 0052): licences.

- A licence contract (class `software_licence`) is linked to an item from its page and shows on the page of the item.
- The licences of the components of an uploaded SBOM show on the item page and on the Software page, with the filter
  by licence.

Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database. Every item a test
writes has a name that starts with `e2e-lic`. `ci/e2e` runs this file.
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


def _sbom() -> bytes:
    doc = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "metadata": {"component": {"type": "application", "name": "e2e-lic-shop", "version": "1.0"}},
        "components": [
            {
                "type": "library",
                "name": "e2e-lic-core",
                "purl": "pkg:npm/e2e-lic-core@1.0.0",
                "licenses": [{"license": {"id": "Apache-2.0"}}],
            },
            {
                "type": "library",
                "name": "e2e-lic-dual",
                "purl": "pkg:npm/e2e-lic-dual@2.0.0",
                "licenses": [{"expression": "MIT OR Apache-2.0"}],
            },
            {"type": "library", "name": "e2e-lic-bare", "purl": "pkg:npm/e2e-lic-bare@3.0.0"},
        ],
    }
    return json.dumps(doc).encode()


def test_e2e_a_licence_is_linked_to_an_item_and_shows_on_its_page(page: Page, demo_database: str) -> None:
    licence = _make(
        demo_database,
        "software_licence",
        "e2e-lic-m365",
        {"publisher": "Microsoft", "licence_kind": "subscription", "licence_quantity": 25, "contract_ref": "EA-1"},
    )
    vm = _make(demo_database, "virtual_machine", "e2e-lic-vm")

    page.goto(f"/ui/cis/{licence}")
    expect(page.get_by_role("heading", level=1, name="e2e-lic-m365", exact=True)).to_be_visible()
    expect(page.get_by_text("Microsoft", exact=True)).to_be_visible()
    # Changed for UX plan U12: the form stays closed until its button is clicked.
    page.get_by_role("button", name="Add a relationship", exact=True).click()
    form = page.locator("app-rel-add form")
    form.get_by_label("Relationship").select_option(label="covers · Host")
    form.get_by_role("searchbox", name="Host").fill("e2e-lic-vm")
    form.get_by_role("radio", name=re.compile("e2e-lic-vm")).check()
    form.get_by_role("button", name="Add").click()
    expect(page.get_by_role("region", name="covers")).to_contain_text("e2e-lic-vm")

    page.goto(f"/ui/cis/{vm}")
    expect(page.get_by_role("region", name="is covered by licence")).to_contain_text("e2e-lic-m365")


def test_e2e_licences_of_sbom_components_show_and_filter_the_software_page(page: Page, demo_database: str) -> None:
    app = _make(demo_database, "application", "e2e-lic-shop")
    page.goto(f"/ui/cis/{app}")
    form = page.get_by_role("form", name="Upload an SBOM")
    form.get_by_label("SBOM file (CycloneDX JSON)").set_input_files(
        files=[{"name": "bom.json", "mimeType": "application/json", "buffer": _sbom()}]
    )
    form.get_by_label("Reason").fill("e2e test")
    form.get_by_role("button", name="Upload").click()
    expect(page.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()
    items = page.locator("#software-items")
    expect(items.get_by_role("columnheader", name="Licences")).to_be_visible()
    expect(items.get_by_role("row").filter(has_text="pkg:npm/e2e-lic-dual")).to_contain_text("MIT OR Apache-2.0")

    page.goto("/ui/software?q=e2e-lic")
    table = page.locator("#packages")
    expect(table.get_by_role("row").filter(has_text="pkg:npm/e2e-lic-core")).to_contain_text("Apache-2.0")
    expect(table.locator("tbody tr")).to_have_count(3)

    licence = page.get_by_role("combobox", name="Licence")
    licence.fill("MIT")
    licence.press("Enter")
    expect(page).to_have_url(re.compile(r"licence=MIT"))
    expect(page.locator("#licence-filter")).to_contain_text("name the licence MIT")
    expect(table.locator("tbody tr")).to_have_count(1)
    expect(table).to_contain_text("pkg:npm/e2e-lic-dual")

    table.get_by_role("link", name="pkg:npm/e2e-lic-dual").click()
    expect(page.locator("#package-licences")).to_contain_text("MIT OR Apache-2.0")
