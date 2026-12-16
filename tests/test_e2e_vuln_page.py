"""End-to-end UI tests, phase 5 step 5: the Vulnerabilities page ranked by business impact, and the CVE page.

The Log4Shell scenario: upload an SBOM on an application, import the sample feeds, open the Vulnerabilities page and
the CVE page, see the application, its owner and the business service at risk.

Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database, so what these tests
write never reaches the other files. Every item a test writes has a name that starts with `e2e-cve`. `ci/e2e` runs
this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import re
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


def _import(url: str) -> None:
    """Import the sample feeds (OSV Maven, CISA KEV, EPSS), in a thread of its own (Playwright runs an event loop in
    this one)."""
    with ThreadPoolExecutor(1) as pool:
        for code in ("osv-maven", "kev", "epss"):
            done = pool.submit(lambda c=code: asyncio.run(feed_import(url, DATA, c))).result()
            assert done["state"] == "done", code


def _match_and_reach(url: str) -> None:
    """Run the matcher, then the reach of the new exposed items, as the worker would."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select vuln.start_match()")
        conn.execute(b"select vuln.run_match(false)")
    with psycopg.connect(url) as conn:
        conn.execute(b"select vuln.refresh_reach('-infinity', 1000)")


def _service_and_owner(url: str, app: str) -> None:
    """A critical business service that depends on the application, and an owner of the application."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Items for an e2e test', gen_random_uuid(), null)")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs, criticality)"
            b" select k.id, 'e2e-cve-service', 'active', '{}', 'critical' from cmdb.ci_class k"
            b" where k.code = 'business_service' returning id"
        ).fetchone()
        assert row is not None
        conn.execute(
            b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)"
            b" select t.id, %s, %s from cmdb.rel_type t where t.code = 'depends_on'",
            (row[0], app),
        )
        person = conn.execute(
            b"insert into party.party (kind, name, parent_id) select 'person', 'E2E Cve Owner', c.org_id"
            b" from cmdb.ci c where c.id = %s returning id",
            (app,),
        ).fetchone()
        assert person is not None
        conn.execute(b"insert into party.ci_contact (ci_id, party_id, role) values (%s, %s, 'owner')", (app, person[0]))


def test_e2e_log4shell_ranks_first_and_its_page_shows_the_application_its_owner_and_the_service(
    page: Page, demo_database: str
) -> None:
    _import(demo_database)
    app = _make_app(demo_database, "e2e-cve-shop")
    _service_and_owner(demo_database, app)
    _upload(page, app, "e2e-cve-shop", "2.14.1")
    expect(page.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()
    _match_and_reach(demo_database)

    # The ranked list: Log4Shell first, with why.
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Vulnerabilities").click()
    expect(page.get_by_role("heading", level=1, name="Vulnerabilities")).to_be_visible()
    first = page.locator("#vulnerability-list tbody tr").first
    expect(first).to_contain_text("CVE-2021-44228")
    expect(first).to_contain_text("Known exploited. Reaches a critical business service. 1 item.")
    expect(first).to_contain_text("Critical, 10.0")
    expect(page.get_by_text("What each item reaches was computed on")).to_be_visible()

    # Filters: known exploited only; a reach of at least "high"; a text.
    # (UX plan U14: the quick filter is named "Known exploited")
    page.get_by_label("Known exploited", exact=True).check()
    expect(page).to_have_url(re.compile(r"kev=yes"))
    expect(page.locator("#vulnerability-list")).to_contain_text("CVE-2021-44228")
    page.get_by_label("Search").fill("no such words")
    expect(page.get_by_text("No vulnerability matches on the items you may read.")).to_be_visible()
    page.get_by_label("Search").fill("")
    expect(page.locator("#vulnerability-list")).to_contain_text("CVE-2021-44228")

    # The CVE page: the record, the business service at risk, the application and its owner, what the feeds say.
    page.locator("#vulnerability-list").get_by_role("link", name="CVE-2021-44228").click()
    expect(page.get_by_role("heading", level=1, name="CVE-2021-44228")).to_be_visible()
    expect(page).to_have_title("CVE-2021-44228 · Vulnerabilities · Cairn")
    expect(page.locator("#vulnerability-why")).to_have_text(
        "Known exploited. Reaches a critical business service. 1 item."
    )
    expect(page.get_by_text("GHSA-jfh8-c2jp-5v3q").first).to_be_visible()
    service = page.locator("#services-at-risk").get_by_role("row").filter(has_text="e2e-cve-service")
    expect(service).to_contain_text("Critical")
    item = page.locator("#exposed-items").get_by_role("row").filter(has_text="e2e-cve-shop")
    expect(item).to_contain_text("E2E Cve Owner (Owner)")
    expect(item).to_contain_text("log4j-core 2.14.1, fixed in 2.15.0")
    expect(item).to_contain_text("A critical business service")
    expect(page.locator("#feed-statements")).to_contain_text("before 2.15.0")

    # From the CVE page to the item.
    item.get_by_role("link", name="e2e-cve-shop").click()
    expect(page.get_by_role("heading", level=1, name="e2e-cve-shop", exact=True)).to_be_visible()


def test_e2e_an_unknown_vulnerability_says_so(page: Page) -> None:
    page.goto("/ui/vulnerabilities/CVE-1999-0001")
    expect(page.get_by_role("alert")).to_have_text("No feed Cairn reads knows this vulnerability.")
    page.get_by_role("link", name="← All vulnerabilities").click()
    expect(page.get_by_role("heading", level=1, name="Vulnerabilities")).to_be_visible()
