"""End-to-end UI tests, phase 5 step 2: upload an SBOM on an item page and find a package below a version.

Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database, so what these tests
write never reaches the other files. Every item a test writes has a name that starts with `e2e-sbom`. `ci/e2e` runs
this file.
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

LOG4J = "pkg:maven/org.apache.logging.log4j/log4j-core"


def _make_app(url: str, name: str) -> str:
    """Insert an application and return its id."""
    with psycopg.connect(url) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Item for an e2e test', gen_random_uuid(), null)")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs)"
            b" select k.id, %s, 'active', '{}'::jsonb from cmdb.ci_class k where k.code = 'application' returning id",
            (name,),
        ).fetchone()
    assert row is not None
    return str(row[0])


def _sbom(name: str, log4j: str) -> bytes:
    """A CycloneDX 1.5 SBOM: log4j-core in the given version, a nested component, and one without a purl."""
    doc = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "metadata": {"component": {"type": "application", "name": name, "version": "1.0", "bom-ref": "app"}},
        "components": [
            {
                "type": "library",
                "name": "log4j-core",
                "version": log4j,
                "purl": f"{LOG4J}@{log4j}",
                "bom-ref": "log4j",
                "components": [
                    {
                        "type": "library",
                        "name": "log4j-api",
                        "purl": f"pkg:maven/org.apache.logging.log4j/log4j-api@{log4j}",
                    }
                ],
            },
            {"type": "library", "name": "vendored-lib", "version": "0.1"},
        ],
        "dependencies": [{"ref": "app", "dependsOn": ["log4j"]}],
    }
    return json.dumps(doc).encode()


def _upload(page: Page, ci_id: str, name: str, log4j: str) -> None:
    page.goto(f"/ui/cis/{ci_id}")
    # The first visit of a module boots the app in a busy browser: CI saw 7 s between two calls of the page.
    expect(page.get_by_role("heading", level=1, name=name, exact=True)).to_be_visible(timeout=30_000)
    form = page.get_by_role("form", name="Upload an SBOM")
    form.get_by_label("SBOM file (CycloneDX JSON)").set_input_files(
        files=[{"name": "bom.json", "mimeType": "application/json", "buffer": _sbom(name, log4j)}]
    )
    form.get_by_label("Reason").fill("e2e test")
    form.get_by_role("button", name="Upload").click()


def test_e2e_upload_an_sbom_on_an_item_and_see_its_components(page: Page, demo_database: str) -> None:
    ci_id = _make_app(demo_database, "e2e-sbom-shop")
    _upload(page, ci_id, "e2e-sbom-shop", "2.14.1")
    expect(
        page.get_by_role("status").filter(has_text="The SBOM was loaded: 3 components, 1 not identified.")
    ).to_be_visible()
    lists = page.locator("#software-lists")
    expect(lists).to_contain_text("SBOM upload")
    expect(lists).to_contain_text("e2e-sbom-shop 1.0")
    items = page.locator("#software-items")
    expect(items.get_by_role("link", name=LOG4J)).to_be_visible()
    expect(items).to_contain_text("vendored-lib (not identified)")

    # The same file again changes nothing.
    _upload(page, ci_id, "e2e-sbom-shop", "2.14.1")
    expect(
        page.get_by_role("status").filter(has_text="This item already has this SBOM: nothing changed.")
    ).to_be_visible()

    # A file that is not CycloneDX is refused with a plain message, before it is sent.
    form = page.get_by_role("form", name="Upload an SBOM")
    form.get_by_label("SBOM file (CycloneDX JSON)").set_input_files(
        files=[{"name": "spdx.json", "mimeType": "application/json", "buffer": b'{"spdxVersion": "SPDX-2.3"}'}]
    )
    form.get_by_role("button", name="Upload").click()
    expect(form.get_by_role("alert")).to_have_text("The file is not a CycloneDX SBOM in JSON.")


def test_e2e_software_page_finds_the_items_below_a_version(page: Page, demo_database: str) -> None:
    old = _make_app(demo_database, "e2e-sbom-old")
    new = _make_app(demo_database, "e2e-sbom-new")
    _upload(page, old, "e2e-sbom-old", "2.14.1")
    expect(page.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()
    _upload(page, new, "e2e-sbom-new", "2.17.1")
    expect(page.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()

    page.get_by_role("link", name="Software", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Software")).to_be_visible()
    page.get_by_label("Package").fill("log4j-core")
    expect(page).to_have_url(re.compile(r"q=log4j-core"))
    page.locator("#packages").get_by_role("link", name=LOG4J, exact=True).click()
    expect(page.get_by_role("heading", level=1, name=LOG4J)).to_be_visible()
    expect(page.locator("#versions")).to_contain_text("2.14.1")
    expect(page.locator("#versions")).to_contain_text("2.17.1")

    page.get_by_label("Below version").fill("2.15.0")
    page.get_by_role("button", name="Show").click()
    expect(page).to_have_url(re.compile(r"below=2\.15\.0"))
    installs = page.locator("#installs")
    expect(installs.get_by_role("link", name="e2e-sbom-old")).to_be_visible()
    expect(installs.get_by_role("link", name="e2e-sbom-new")).to_have_count(0)

    # The deep link survives a reload, and an item link opens the item.
    page.reload()
    installs.get_by_role("link", name="e2e-sbom-old").click()
    expect(page.get_by_role("heading", level=1, name="e2e-sbom-old", exact=True)).to_be_visible()
