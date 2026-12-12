"""End-to-end UI test of the CVE page on paper (UI overhaul step 7, ADR 0061).

The page of a vulnerability answers "are we affected, where, how badly, who owns it" on one screen, and prints it:
the business services at risk, the exposed items with their owner, and the owners, without the controls (buttons,
check boxes, the choice of the items shown, the back link and the navigation). The Log4Shell scenario of
tests/test_e2e_vuln_page.py: the sample feeds, an application with an SBOM, a critical business service that
depends on it, and its owner.

Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database. Every item it
writes has a name that starts with `e2e-print`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Browser, Page, expect

import test_e2e_ui
from test_e2e_vuln_page import _import, _match_and_reach
from test_e2e_vuln_software import _make_app, _upload

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

CVE = "CVE-2021-44228"
APP = "e2e-print-shop"
SERVICE = "e2e-print-service"
OWNER = "E2E Print Owner"


def make_exposure(url: str, base: str, browser: Browser, app_name: str, service: str, owner: str) -> None:
    """The feeds, an application with log4j-core 2.14.1 (sent as an SBOM through the UI), a critical business
    service that depends on it and an owner of the application; then the matcher and the reach, as the worker would.
    """
    _import(url)
    app = _make_app(url, app_name)
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Items for an e2e test', gen_random_uuid(), null)")
        row = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs, criticality)"
            b" select k.id, %s, 'active', '{}', 'critical' from cmdb.ci_class k"
            b" where k.code = 'business_service' returning id",
            (service,),
        ).fetchone()
        assert row is not None
        conn.execute(
            b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)"
            b" select t.id, %s, %s from cmdb.rel_type t where t.code = 'depends_on'",
            (row[0], app),
        )
        person = conn.execute(
            b"insert into party.party (kind, name, parent_id) select 'person', %s, c.org_id"
            b" from cmdb.ci c where c.id = %s returning id",
            (owner, app),
        ).fetchone()
        assert person is not None
        conn.execute(b"insert into party.ci_contact (ci_id, party_id, role) values (%s, %s, 'owner')", (app, person[0]))
    context = browser.new_context(base_url=base)
    try:
        upload = context.new_page()
        _upload(upload, app, app_name, "2.14.1")
        expect(upload.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()
    finally:
        context.close()
    _match_and_reach(url)


@pytest.fixture(scope="module")
def exposure(demo_database: str, base_url: str, browser: Browser) -> None:
    make_exposure(demo_database, base_url, browser, APP, SERVICE, OWNER)


def test_e2e_the_cve_page_answers_on_one_screen(page: Page, exposure: None) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(f"/ui/vulnerabilities/{CVE}")
    expect(page.locator("main header.c-page-header h1")).to_have_text(CVE)
    expect(page.locator("main .c-loading")).to_have_count(0)
    # Affected, how badly: a pill that needs action, and why it ranks.
    expect(page.locator("main header.c-page-header .c-pill")).to_have_text("1 item affected")
    expect(page.locator("#vulnerability-why")).to_be_in_viewport()
    # Where, and who owns it: the services at risk with their criticality, the owners, in the first screen.
    service = page.locator("#services-at-risk").get_by_role("row").filter(has_text=SERVICE)
    expect(service.locator(".c-crit")).to_have_text("Critical")
    expect(service).to_be_in_viewport()
    expect(page.locator("#exposed-owners")).to_contain_text(f"{OWNER} (Owner)")
    expect(page.locator("#exposed-owners")).to_be_in_viewport()


def test_e2e_the_cve_page_prints_its_affected_items_and_owners_without_controls(page: Page, exposure: None) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(f"/ui/vulnerabilities/{CVE}")
    items = page.locator("#exposed-items")
    expect(items.get_by_role("row").filter(has_text=APP)).to_contain_text(f"{OWNER} (Owner)")
    expect(page.locator("main .c-loading")).to_have_count(0)
    # On screen, the person may choose items for a decision and print.
    expect(page.get_by_label(f"Choose {APP}")).to_be_visible()
    expect(page.get_by_role("button", name="Print")).to_be_visible()

    page.emulate_media(media="print")
    main = page.locator("main#content")
    expect(main.locator("header.c-page-header h1")).to_have_text(CVE)
    expect(page.locator("#vulnerability-why")).to_be_visible()
    expect(page.locator("#services-at-risk").get_by_role("row").filter(has_text=SERVICE)).to_be_visible()
    row = items.get_by_role("row").filter(has_text=APP)
    expect(row).to_be_visible()
    expect(row).to_contain_text(f"{OWNER} (Owner)")
    expect(row).to_contain_text("log4j-core 2.14.1, fixed in 2.15.0")
    expect(page.locator("#exposed-owners")).to_be_visible()
    expect(page.locator("#exposed-owners")).to_contain_text(f"{OWNER} (Owner)")
    expect(page.locator(".c-print-line")).to_be_visible()

    # No control on paper: no button, check box, choice or text field; no back link, no navigation, no top bar.
    controls = main.locator("button, input, select, textarea")
    assert controls.count() > 0
    assert [controls.nth(i).is_visible() for i in range(controls.count())] == [False] * controls.count()
    expect(main.get_by_role("link", name="← All vulnerabilities")).to_be_hidden()
    expect(page.get_by_role("navigation", name="Main")).to_be_hidden()
    expect(page.locator("header.top")).to_be_hidden()
    # Nothing goes past the edge of the paper (A4 at 96 dpi is about 794 px wide): the cells of the tables wrap.
    page.set_viewport_size({"width": 794, "height": 1123})
    wide = page.evaluate(
        "() => [...document.querySelectorAll('main *')]"
        ".filter(e => e.getBoundingClientRect().right > document.documentElement.clientWidth + 1)"
        ".slice(0, 5).map(e => `${e.tagName.toLowerCase()}#${e.id}.${e.className}`)"
    )
    assert wide == [], wide
