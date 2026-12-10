"""End-to-end UI tests, phase 5 step 4: the Vulnerabilities section of the item page.

Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database, so what these tests
write never reaches the other files. Every item a test writes has a name that starts with `e2e-vuln`. `ci/e2e` runs
this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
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

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page


def _import(url: str) -> str:
    """Import the sample OSV Maven feed, in a thread of its own (Playwright runs an event loop in this one)."""
    with ThreadPoolExecutor(1) as pool:
        return str(pool.submit(lambda: asyncio.run(feed_import(url, DATA, "osv-maven"))).result()["state"])


def _match(url: str) -> None:
    """Run the matcher as the worker would."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select vuln.start_match()")
        conn.execute(b"select vuln.run_match(false)")


def test_e2e_an_item_with_log4j_2_14_1_shows_log4shell_and_the_fix_closes_it(page: Page, demo_database: str) -> None:
    assert _import(demo_database) == "done"
    ci_id = _make_app(demo_database, "e2e-vuln-shop")
    _upload(page, ci_id, "e2e-vuln-shop", "2.14.1")
    expect(page.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()
    _match(demo_database)

    page.reload()
    table = page.locator("#vulnerabilities")
    row = table.get_by_role("row").filter(has_text="CVE-2021-44228")
    expect(row).to_contain_text("Remote code injection in Log4j")
    expect(row).to_contain_text("Critical, 10.0")
    expect(row).to_contain_text("log4j-core 2.14.1, fixed in 2.15.0")
    expect(row).to_contain_text("Open")
    expect(page.locator("#vulnerability-counts")).to_contain_text("open")
    expect(page.get_by_text("OSV, Maven: data of 2026-12-10")).to_be_visible()

    # The fixed version closes the period; it shows under "Closed" with its reason.
    _upload(page, ci_id, "e2e-vuln-shop", "2.17.1")
    expect(page.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()
    _match(demo_database)
    page.reload()
    expect(page.locator("#vulnerability-counts")).to_have_text("No open vulnerability.")
    page.get_by_label("Show", exact=True).select_option("closed")
    closed = page.locator("#vulnerabilities").get_by_role("row").filter(has_text="CVE-2021-44228")
    expect(closed).to_contain_text("Closed: the version changed")


def _insert(conn: psycopg.Connection[tuple[object, ...]], cls: str, name: str) -> str:
    row = conn.execute(
        b"insert into cmdb.ci (class_id, name, lifecycle, attrs) select k.id, %s, 'active', '{}'"
        b" from cmdb.ci_class k where k.code = %s returning id",
        (name, cls),
    ).fetchone()
    assert row is not None
    return str(row[0])


def test_e2e_an_instance_shows_the_vulnerabilities_of_the_server_it_runs_on(page: Page, demo_database: str) -> None:
    assert _import(demo_database) == "done"
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Items for an e2e test', gen_random_uuid(), null)")
        server = _insert(conn, "server", "e2e-vuln-server")
        inst = _insert(conn, "application_instance", "e2e-vuln-inst")
        conn.execute(
            b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)"
            b" select t.id, %s, %s from cmdb.rel_type t where t.code = 'runs_on'",
            (inst, server),
        )
    _upload(page, server, "e2e-vuln-server", "2.14.1")
    expect(page.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()
    _match(demo_database)

    page.goto(f"/ui/cis/{inst}")
    expect(page.get_by_role("heading", level=1, name="e2e-vuln-inst", exact=True)).to_be_visible()
    expect(page.locator("#vulnerability-counts")).to_have_text("No open vulnerability.")
    page.get_by_label("Include what it depends on").check()
    row = page.locator("#vulnerabilities").get_by_role("row").filter(has_text="CVE-2021-44228")
    expect(row.get_by_role("link", name="e2e-vuln-server")).to_be_visible()
    row.get_by_role("link", name="e2e-vuln-server").click()
    expect(page.get_by_role("heading", level=1, name="e2e-vuln-server", exact=True)).to_be_visible()
