"""End-to-end UI tests, phase 5 step 6: the NVD feed.

A `software` item with a CPE identifier (Apache HTTP Server 2.4.49) is matched by CPE with the sample NVD pages: the
Feeds page lists NVD, the Vulnerabilities page lists CVE-2021-41773 and leaves it out with the filter "Without less
exact matches", and the CVE page shows the CPE product NVD names and the item, marked "less exact".

Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database, so what these tests
write never reaches the other files. Every item a test writes has a name that starts with `e2e-nvd`. `ci/e2e` runs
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
from test_vuln_feeds import DATA
from test_vuln_match import feed_import

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

CVE = "CVE-2021-41773"


def _import_nvd(url: str) -> None:
    """Turn NVD on and import its sample pages, in a thread of its own (Playwright runs an event loop in this one)."""
    with psycopg.connect(url) as conn:
        conn.execute(b"update vuln.feed set enabled = true where code = 'nvd'")
    with ThreadPoolExecutor(1) as pool:
        done = pool.submit(lambda: asyncio.run(feed_import(url, DATA, "nvd"))).result()
    assert done["state"] == "done", done


def _software_with_cpe(url: str, name: str, cpe: str) -> str:
    """Insert a `software` item with a CPE identifier, then match and compute the reach as the worker would."""
    with psycopg.connect(url) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Item for an e2e test', gen_random_uuid(), null)")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs)"
            b" select k.id, %s, 'active', '{}'::jsonb from cmdb.ci_class k where k.code = 'software' returning id",
            (name,),
        ).fetchone()
        assert row is not None
        conn.execute(b"insert into cmdb.ci_identifier (ci_id, kind, value) values (%s, 'cpe', %s)", (row[0], cpe))
    with psycopg.connect(url) as conn:
        conn.execute(b"select vuln.start_match()")
        conn.execute(b"select vuln.run_match(false)")
    with psycopg.connect(url) as conn:
        conn.execute(b"select vuln.refresh_reach('-infinity', 1000)")
    return str(row[0])


def test_e2e_a_cpe_match_of_nvd_is_listed_marked_less_exact_and_can_be_left_out(page: Page, demo_database: str) -> None:
    _import_nvd(demo_database)
    _software_with_cpe(demo_database, "e2e-nvd-httpd", "cpe:2.3:a:apache:http_server:2.4.49:*:*:*:*:*:*:*")

    # The Feeds page lists NVD, on, with its last import.
    page.goto("/ui/feeds")
    row = page.locator("#feeds").get_by_role("row").filter(has_text="NVD (NIST)")
    expect(row).to_be_visible()

    # The Vulnerabilities page lists the CVE; the filter leaves the less exact matches out.
    page.goto("/ui/vulnerabilities")
    expect(page.locator("#vulnerability-list")).to_contain_text(CVE)
    page.get_by_text("More filters", exact=True).click()  # (UX plan U14: the rare filters are folded)
    page.get_by_label("Show").select_option("exact")
    expect(page).to_have_url(re.compile(r"status=exact"))
    expect(page.get_by_text("No vulnerability matches on the items you may read.")).to_be_visible()
    page.get_by_label("Show").select_option("all")
    expect(page.locator("#vulnerability-list")).to_contain_text(CVE)

    # The CVE page: the CPE product NVD names, and the item marked less exact.
    page.locator("#vulnerability-list").get_by_role("link", name=CVE).click()
    expect(page.get_by_role("heading", level=1, name=CVE)).to_be_visible()
    expect(page.locator("#feed-statements")).to_contain_text("apache http_server")
    expect(page.locator("#feed-statements")).to_contain_text("NVD (NIST)")
    item = page.locator("#exposed-items").get_by_role("row").filter(has_text="e2e-nvd-httpd")
    expect(item).to_contain_text("http_server 2.4.49, no fixed version known (less exact: matched by CPE name)")

    # On the item page, the same reason.
    item.get_by_role("link", name="e2e-nvd-httpd").click()
    expect(page.get_by_role("heading", level=1, name="e2e-nvd-httpd", exact=True)).to_be_visible()
    expect(page.locator("#vulnerabilities")).to_contain_text("less exact: matched by CPE name")
