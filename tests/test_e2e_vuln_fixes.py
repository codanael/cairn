"""End-to-end UI tests, phase 5 step 9: fixed versions and patches (ADR 0047).

An application with log4j-core 2.14.1 shows on its page the upgrade that fixes its vulnerabilities; a RHEL 9 host
with an old openssl-libs misses RHSA-2023:0946: the Patches page lists the advisory, its page lists the host, the
host page lists the missing advisory, and the CVE page lists the advisory that fixes it.

Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database. Every item a test
writes has a name that starts with `e2e-fix`. `ci/e2e` runs this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_ui
from test_e2e_vuln_software import _make_app, _upload
from test_vuln_feeds import DATA
from test_vuln_match import feed_import

demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

RHSA = "RHSA-2023:0946"
OPENSSL = "CVE-2023-0286"


def _import(url: str) -> None:
    """Import the sample feeds of OSV Maven and Red Hat, in a thread of its own (Playwright runs an event loop in this
    one)."""
    with psycopg.connect(url) as conn:
        conn.execute(b"update vuln.feed set enabled = true where code = 'redhat-vex'")
    with ThreadPoolExecutor(1) as pool:
        for code in ("osv-maven", "redhat-vex"):
            done = pool.submit(lambda c=code: asyncio.run(feed_import(url, DATA, c))).result()
            assert done["state"] == "done", code


def _match(url: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"select vuln.start_match()")
        conn.execute(b"select vuln.run_match(false)")


def _upload_rpm(page: Page, ci_id: str, name: str) -> None:
    """Upload, on the item page, an SBOM with openssl-libs of RHEL 9 below the fixed version."""
    doc = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "metadata": {"component": {"type": "operating-system", "name": name, "bom-ref": "host"}},
        "components": [{
            "type": "library", "name": "openssl-libs", "version": "3.0.1-43.el9_0", "bom-ref": "openssl-libs",
            "purl": "pkg:rpm/redhat/openssl-libs@3.0.1-43.el9_0?arch=x86_64&epoch=1&distro=rhel-9.0",
        }],
    }  # fmt: skip
    page.goto(f"/ui/cis/{ci_id}")
    expect(page.get_by_role("heading", level=1, name=name, exact=True)).to_be_visible()
    form = page.get_by_role("form", name="Upload an SBOM")
    form.get_by_label("SBOM file (CycloneDX JSON)").set_input_files(
        files=[{"name": "bom.json", "mimeType": "application/json", "buffer": json.dumps(doc).encode()}]
    )
    form.get_by_label("Reason").fill("e2e test")
    form.get_by_role("button", name="Upload").click()
    expect(page.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()


def test_e2e_the_item_page_shows_the_upgrade_and_the_patches_page_the_missing_advisory(
    page: Page, demo_database: str
) -> None:
    _import(demo_database)
    app = _make_app(demo_database, "e2e-fix-shop")
    host = _make_app(demo_database, "e2e-fix-host")
    _upload(page, app, "e2e-fix-shop", "2.14.1")
    expect(page.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()
    _upload_rpm(page, host, "e2e-fix-host")
    _match(demo_database)

    # The application: one upgrade fixes both log4j vulnerabilities of the sample feed; nothing from a vendor.
    page.goto(f"/ui/cis/{app}")
    expect(page.get_by_role("heading", level=2, name="Fixes")).to_be_visible()
    row = page.locator("#fixes tbody tr").filter(has_text="log4j-core")
    expect(row).to_contain_text("2.14.1")
    expect(row).to_contain_text("Upgrade to 2.16.0 fixes 2 vulnerabilities.")
    expect(row).to_contain_text("CVE-2021-44228, fixed in 2.15.0")
    expect(page.locator("#patches-none")).to_be_visible()

    # The Patches page lists the advisory the host misses.
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Patches").click()
    expect(page.get_by_role("heading", level=1, name="Patches")).to_be_visible()
    advisory = page.locator("#patch-list tbody tr").filter(has_text=RHSA)
    expect(advisory).to_contain_text("1 vulnerability. Highest severity: High.")
    expect(advisory).to_contain_text("openssl-libs")
    page.get_by_label("Search").fill("no such advisory")
    expect(page.get_by_text("No item you may read misses an advisory.")).to_be_visible()
    page.get_by_label("Search").fill("")

    # The page of the advisory: what it fixes and the host that misses it.
    page.locator("#patch-list").get_by_role("link", name=RHSA).click()
    expect(page.get_by_role("heading", level=1, name=RHSA)).to_be_visible()
    expect(page).to_have_title(f"{RHSA} · Patches · Cairn")
    expect(page.locator("#patch-vulnerabilities")).to_contain_text(OPENSSL)
    item = page.locator("#patch-items tbody tr").filter(has_text="e2e-fix-host")
    expect(item).to_contain_text("redhat/openssl-libs 1:3.0.1-43.el9_0 to 1:3.0.1-47.el9_1")

    # The host page lists the missing advisory and the upgrade.
    item.get_by_role("link", name="e2e-fix-host").click()
    expect(page.get_by_role("heading", level=1, name="e2e-fix-host", exact=True)).to_be_visible()
    expect(page.locator("#missing-patches tbody tr").filter(has_text=RHSA)).to_contain_text(OPENSSL)
    expect(page.locator("#fixes tbody tr").filter(has_text="openssl-libs")).to_contain_text(
        "Upgrade to 1:3.0.1-47.el9_1 fixes 1 vulnerability."
    )

    # The CVE page lists the advisory that fixes it.
    page.goto(f"/ui/vulnerabilities/{OPENSSL}")
    expect(page.get_by_role("heading", level=1, name=OPENSSL)).to_be_visible()
    expect(page.locator("#cve-patches tbody tr").filter(has_text=RHSA)).to_contain_text("1")


def test_e2e_an_unknown_advisory_says_so(page: Page) -> None:
    page.goto("/ui/patches/RHSA-1999:0001")
    expect(page.get_by_role("alert")).to_have_text("No feed Cairn reads has this advisory.")
    page.get_by_role("link", name="← All patches").click()
    expect(page.get_by_role("heading", level=1, name="Patches")).to_be_visible()
