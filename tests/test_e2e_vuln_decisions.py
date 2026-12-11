"""End-to-end UI tests, phase 5 step 7: decisions on a vulnerability, and the open exposures over time.

Upload an SBOM with Log4Shell on two applications, decide "not affected" for one on the CVE page, see it leave the
list and come back with the filter, revoke it; record an accepted risk from the item page; see the trend after a
nightly count.

Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database. Every item a test
writes has a name that starts with `e2e-vex`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import datetime as dt

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_ui
from test_e2e_vuln_page import _import, _match_and_reach
from test_e2e_vuln_software import _make_app, _upload

demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

CVE = "CVE-2021-44228"


def _feeds(url: str) -> None:
    """Import the sample feeds once per database, so each test also runs alone."""
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select count(*) from vuln.vulnerability").fetchone()
    if row is None or row[0] == 0:
        _import(url)


def _two_exposed_apps(page: Page, url: str) -> tuple[str, str]:
    _feeds(url)
    apps = []
    for name in ("e2e-vex-shop", "e2e-vex-cart"):
        app = _make_app(url, name)
        _upload(page, app, name, "2.14.1")
        expect(page.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()
        apps.append(app)
    _match_and_reach(url)
    return apps[0], apps[1]


def test_e2e_decide_not_affected_on_the_cve_page_then_revoke(page: Page, demo_database: str) -> None:
    _two_exposed_apps(page, demo_database)
    page.goto(f"/ui/vulnerabilities/{CVE}")
    expect(page.get_by_role("heading", level=1, name=CVE)).to_be_visible()
    items = page.locator("#exposed-items")
    expect(items).to_contain_text("e2e-vex-shop")
    expect(items).to_contain_text("e2e-vex-cart")
    expect(page.get_by_text("No decision yet.")).to_be_visible()

    # Choose one item and say it is not affected.
    page.get_by_label("Choose e2e-vex-shop").check()
    form = page.get_by_role("form", name=f"Decide on {CVE}")
    expect(form.get_by_role("heading", name=f"Decide on {CVE} for 1 item")).to_be_visible()
    form.get_by_label("Decision").select_option("not_affected")
    form.get_by_label("Why it is not affected").select_option("code_not_reachable")
    form.get_by_label("Note").fill("The JNDI lookup is turned off.")
    form.get_by_role("button", name="Record the decision").click()
    expect(page.get_by_role("status").filter(has_text="The decision was recorded for 1 item.")).to_be_visible()

    # It leaves the list, is counted, and comes back with the filter.
    expect(items.get_by_role("row").filter(has_text="e2e-vex-shop")).to_have_count(0)
    expect(items).to_contain_text("e2e-vex-cart")
    expect(page.locator("#dismissed-items")).to_have_text(
        "1 item decided not affected or false positive is not listed."
    )
    page.locator("#exposed-decision").select_option("dismissed")
    shop = items.get_by_role("row").filter(has_text="e2e-vex-shop")
    expect(shop).to_contain_text("Not affected: the vulnerable code is not reachable")
    expect(items.get_by_role("row").filter(has_text="e2e-vex-cart")).to_have_count(0)

    # The history, then revoke: the item is back.
    history = page.locator("#decision-history")
    row = history.get_by_role("row").filter(has_text="e2e-vex-shop")
    expect(row).to_contain_text("In force")
    expect(row).to_contain_text("The JNDI lookup is turned off.")
    row.get_by_role("button", name="Revoke").click()
    expect(row).to_contain_text("Revoked by")
    page.locator("#exposed-decision").select_option("open")
    expect(items.get_by_role("row").filter(has_text="e2e-vex-shop")).to_be_visible()


def test_e2e_accept_a_risk_from_the_item_page_and_see_the_trend(page: Page, demo_database: str) -> None:
    _feeds(demo_database)
    app = _make_app(demo_database, "e2e-vex-billing")
    _upload(page, app, "e2e-vex-billing", "2.14.1")
    expect(page.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()
    _match_and_reach(demo_database)

    page.goto(f"/ui/cis/{app}")
    expect(page.get_by_role("heading", level=1, name="e2e-vex-billing", exact=True)).to_be_visible()
    row = page.get_by_role("row").filter(has_text=CVE)
    row.get_by_role("button", name="Decide").click()
    form = page.get_by_role("form", name=f"Decide on {CVE}")
    expect(form.get_by_role("heading", name=f"Decide on {CVE} for e2e-vex-billing")).to_be_visible()
    form.get_by_label("Decision").select_option("risk_accepted")
    form.get_by_label("Note").fill("Patch planned next month.")
    form.get_by_role("button", name="Record the decision").click()
    expect(form.get_by_role("alert")).to_have_text("An accepted risk or a mitigation needs an end date.")
    until = (dt.datetime.now(dt.UTC).date() + dt.timedelta(days=30)).isoformat()
    form.get_by_label("Until").fill(until)
    form.get_by_role("button", name="Record the decision").click()
    expect(page.get_by_role("status").filter(has_text=f"The decision on {CVE} was recorded.")).to_be_visible()
    expect(page.get_by_role("row").filter(has_text=CVE).first).to_contain_text(f"Risk accepted until {until}")
    expect(page.locator("#item-decisions")).to_contain_text("Patch planned next month.")

    # The nightly count, then the trend on the Vulnerabilities page.
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select vuln.snapshot((now() at time zone 'UTC')::date)")
    page.goto("/ui/vulnerabilities")
    expect(page.get_by_role("heading", level=2, name="Open exposures over time")).to_be_visible()
    expect(page.locator("#trend-summary")).to_contain_text("open")
    page.get_by_text("The numbers of each day").click()
    expect(page.locator("#trend-table tbody tr").first).to_be_visible()
