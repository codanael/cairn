"""End-to-end UI tests of Home for the Security profile (UX plan step U6).

The rssi and the risk manager land on Home with the Security blocks first: the line of the feeds, the counts of the
Vulnerabilities page as tiles, the business services at risk and the open exposures over time. Each number is a link
to the Vulnerabilities page with the filter that gives the same number. A feed that is late turns the line into a
warning banner that names it. Home prints, without its controls. Existing APIs only.

The harness is the one of tests/test_e2e_home.py (tests/test_e2e_sign_in.py: a stub issuer, real sign-in). The data
is the Log4Shell scenario of tests/test_e2e_print_cve.py: the sample feeds, an application with log4j-core 2.14.1
(its SBOM sent through the UI of the same app with sign-in off, on its own port), a critical business service that
depends on it and its owner. Every item it writes has a name that starts with `e2e-hsec`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Browser, Locator, Page, expect

import test_e2e_sign_in
from cairn.app import create_app
from cairn.config import Settings
from test_e2e_print_cve import make_exposure
from test_e2e_sign_in import USERS, User, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

CVE = "CVE-2021-44228"
APP = "e2e-hsec-shop"
SERVICE = "e2e-hsec-service"
OWNER = "E2E Hsec Owner"
NEW_USERS = {
    "hs-ros": User("sub-hs-ros", "hs-ros", "Ros Security", ("rssi",)),
    "hs-rik": User("sub-hs-rik", "hs-rik", "Rik Risk", ("risk-manager",)),
    "hs-ivo": User("sub-hs-ivo", "hs-ivo", "Ivo Reader", ("it-manager",)),
}
SECURITY = ["Vulnerabilities", "Business services at risk", "Open exposures over time"]
# The tiles: their label, and the filter of the Vulnerabilities page they link to.
TILES = {
    "Open vulnerabilities": "",
    "Items with an open vulnerability": "",
    "Known exploited": "?kev=yes",
    "Reach a critical item or service": "?criticality=critical",
}


@pytest.fixture(scope="module", autouse=True)
def users() -> Iterator[None]:
    USERS.update(NEW_USERS)
    try:
        yield
    finally:
        for name in NEW_USERS:
            del USERS[name]


@pytest.fixture(scope="module")
def open_url(demo_database: str, built_ui: Path) -> Iterator[str]:
    """The same app with sign-in off, on its own port: it sends the SBOM of the scenario through the UI."""
    app = create_app(Settings(database_url=demo_database, ui_dir=str(built_ui)))
    with test_e2e_sign_in._serve(app) as origin:
        yield origin


@pytest.fixture(scope="module")
def exposure(demo_database: str, open_url: str, browser: Browser) -> None:
    make_exposure(demo_database, open_url, browser, APP, SERVICE, OWNER)


@pytest.fixture
def late_kev(demo_database: str, exposure: None) -> Iterator[str]:
    """The feed of the known exploited vulnerabilities is late, as the daily check marks it; fresh again after."""
    with psycopg.connect(demo_database) as conn:
        row = conn.execute(b"update vuln.feed set stale_since = now() where code = 'kev' returning label").fetchone()
    assert row is not None
    try:
        yield str(row[0])
    finally:
        with psycopg.connect(demo_database) as conn:
            conn.execute(b"update vuln.feed set stale_since = null where code = 'kev'")


def _block(page: Page, heading: str) -> Locator:
    return page.get_by_role("main").locator("section").filter(has=page.get_by_role("heading", level=2, name=heading))


def _home(page: Page, base_url: str, user: str) -> None:
    sign_in_as(page, base_url, user)
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/home")
    expect(page.locator("main .c-loading")).to_have_count(0)


def _tile(page: Page, label: str) -> Locator:
    return page.locator("#home-tiles .c-tile").filter(
        has=page.locator(".c-tile__label", has_text=re.compile(f"^{label}$"))
    )


def _counts(page: Page) -> tuple[int, int]:
    """The counts the Vulnerabilities page shows: vulnerabilities, and items that have one."""
    count = page.locator(".c-table-toolbar__count")
    expect(count).to_be_visible()
    text = count.inner_text().strip()
    if text.startswith("No vulnerability matches"):
        return 0, 0
    found = re.search(r"of (\d+), on (\d+) item", text)
    assert found is not None, text
    return int(found[1]), int(found[2])


@pytest.mark.parametrize("user", ["hs-ros", "hs-rik"])
def test_e2e_security_lands_on_home_with_its_blocks_first(page: Page, base_url: str, exposure: None, user: str) -> None:
    _home(page, base_url, user)
    headings = [t.strip() for t in page.get_by_role("main").get_by_role("heading", level=2).all_inner_texts()]
    assert headings[:3] == SECURITY
    assert "Starred dashboards" in headings
    expect(page.get_by_role("button", name="Print")).to_be_visible()
    expect(page.locator("#home-feeds-line")).to_contain_text("Vulnerability data:")
    expect(page.locator("#home-feeds-line")).to_contain_text(" UTC")
    expect(page.locator(".c-banner")).to_have_count(0)
    expect(page.get_by_role("alert")).to_have_count(0)


def test_e2e_a_reader_has_no_security_block(page: Page, base_url: str, exposure: None) -> None:
    _home(page, base_url, "hs-ivo")
    for heading in SECURITY:
        expect(page.get_by_role("heading", level=2, name=heading, exact=True)).to_have_count(0)
    expect(page.get_by_role("button", name="Print")).to_have_count(0)
    expect(page.locator("#home-feeds")).to_have_count(0)


def test_e2e_the_numbers_equal_the_vulnerabilities_page(page: Page, base_url: str, exposure: None) -> None:
    _home(page, base_url, "hs-ros")
    values: dict[str, int] = {}
    for label in TILES:
        tile = _tile(page, label)
        expect(tile).to_have_count(1)
        values[label] = int(tile.locator(".c-tile__value").inner_text().replace(",", "").replace(" ", "").strip())
    # The scenario has Log4Shell, known exploited, on an application a critical business service depends on.
    assert values["Open vulnerabilities"] >= 1
    assert values["Known exploited"] >= 1
    assert values["Reach a critical item or service"] >= 1
    for label, query in TILES.items():
        _tile(page, label).get_by_role("link").click()
        expect(page.get_by_role("heading", level=1, name="Vulnerabilities")).to_be_visible()
        expect(page).to_have_url(f"{base_url}/ui/vulnerabilities{query}")
        total, items = _counts(page)
        assert (items if label == "Items with an open vulnerability" else total) == values[label], label
        page.go_back()
        expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()


def test_e2e_the_services_at_risk_name_the_service_and_its_cve(page: Page, base_url: str, exposure: None) -> None:
    _home(page, base_url, "hs-ros")
    block = _block(page, "Business services at risk")
    table = block.get_by_role("table", name=re.compile("Business services that the most urgent vulnerabilities"))
    row = table.get_by_role("row").filter(has_text=SERVICE)
    expect(row).to_contain_text("Critical")
    expect(row).to_contain_text(f"{CVE} known exploited")
    row.get_by_role("link", name=CVE).click()
    expect(page.get_by_role("heading", level=1, name=CVE)).to_be_visible()
    expect(page.locator("#services-at-risk").get_by_role("row").filter(has_text=SERVICE)).to_be_visible()
    page.go_back()
    _block(page, "Business services at risk").get_by_role("link", name=SERVICE).click()
    expect(page.get_by_role("heading", level=1, name=SERVICE)).to_be_visible()


def test_e2e_the_trend_shows_or_says_why_not(page: Page, base_url: str, exposure: None) -> None:
    _home(page, base_url, "hs-ros")
    trend = _block(page, "Open exposures over time")
    expect(trend.locator("svg.trend").or_(trend.get_by_text("No day counted yet."))).to_be_visible()
    expect(trend.get_by_role("link", name="The open exposures on the Vulnerabilities page")).to_be_visible()


def test_e2e_a_late_feed_shows_the_banner(page: Page, base_url: str, late_kev: str) -> None:
    _home(page, base_url, "hs-ros")
    banner = page.locator("#home-feeds-late")
    expect(banner).to_be_visible()
    expect(banner).to_contain_text("The vulnerability data may be out of date.")
    expect(banner).to_contain_text(f"{late_kev}: no successful import for 48 hours")
    banner.get_by_role("link", name="Open the feeds").click()
    expect(page.get_by_role("heading", level=1, name="Feeds")).to_be_visible()


def test_e2e_home_prints_without_its_controls(page: Page, base_url: str, exposure: None) -> None:
    _home(page, base_url, "hs-ros")
    page.evaluate("() => { window.__printed = 0; window.print = () => { window.__printed++; }; }")
    page.get_by_role("button", name="Print").click()
    # Wait for the call: a page may print only once it has loaded (tests/test_code_rules.py).
    page.wait_for_function("() => window.__printed === 1")

    page.emulate_media(media="print")
    main = page.locator("main#content")
    expect(main.locator("header.c-page-header h1")).to_have_text("Home")
    expect(page.locator(".c-print-line")).to_be_visible()
    expect(page.locator(".c-print-line")).to_have_attribute(
        "data-line", re.compile(r"^Printed from Cairn on .* by Ros Security$")
    )
    expect(page.locator("#home-tiles")).to_be_visible()
    expect(page.locator("#home-services").get_by_role("row").filter(has_text=SERVICE)).to_be_visible()
    expect(page.locator("#home-feeds-line")).to_be_visible()
    controls = main.locator("button, input, select, textarea")
    assert controls.count() > 0
    assert [controls.nth(i).is_visible() for i in range(controls.count())] == [False] * controls.count()
    expect(page.get_by_role("navigation", name="Main")).to_be_hidden()
    expect(page.locator("header.top")).to_be_hidden()
