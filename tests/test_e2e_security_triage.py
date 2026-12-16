"""End-to-end UI tests of the security triage (UX plan step U14, section 5.5).

- The Vulnerabilities page is a triage list: four quick filters as plain toggles ("Known exploited", "Reaches a
  critical service", "No decision yet", "New this week"), the other filters behind "More filters", every filter in
  the address (a shared link keeps them, "Clear the filters" drops them).
- Its default follows the profile: Security sees every item it may read, an editor sees "My items".
- The line of the feeds is in the header of the Vulnerabilities page, of the page of a CVE and of the Patches page; a
  late feed turns it into a banner.
- The page of a CVE is in the order of the question: are we hit, where, what to do; then the folded parts ("What the
  feeds say", "References"), open on paper. "More" exports the exposed items and their owners.
- A writer ticks several of their exposed items and records one decision for all of them.
- Software is under Security in the navigation of the Security profile; "Below version" has a worked example.

The harness is the one of tests/test_e2e_home_security.py (tests/test_e2e_sign_in.py: a stub issuer, real sign-in),
with the Log4Shell scenario of tests/test_e2e_print_cve.py. Every item it writes has a name that starts with
`e2e-st`.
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
from test_e2e_vuln_page import _match_and_reach
from test_e2e_vuln_software import _make_app, _upload

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

CVE = "CVE-2021-44228"
APP = "e2e-st-shop"
SERVICE = "e2e-st-service"
OWNER = "E2E St Owner"
# The editor owns these two (as technical owner), not APP.
MINE = ("e2e-st-mine-a", "e2e-st-mine-b")
NEW_USERS = {
    "st-ros": User("sub-st-ros", "st-ros", "Ros Triage", ("rssi",)),
    "st-pia": User("sub-st-pia", "st-pia", "Pia Triage", ("product-owner",)),
}
QUICK = ["Known exploited", "Reaches a critical service", "No decision yet", "New this week"]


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
    """The same app with sign-in off, on its own port: it sends the SBOMs of the scenario through the UI."""
    app = create_app(Settings(database_url=demo_database, ui_dir=str(built_ui)))
    with test_e2e_sign_in._serve(app) as origin:
        yield origin


@pytest.fixture(scope="module")
def exposure(demo_database: str, open_url: str, browser: Browser) -> None:
    """Log4Shell on APP (a critical business service depends on it), and on the two items of the editor."""
    make_exposure(demo_database, open_url, browser, APP, SERVICE, OWNER)
    apps = [_make_app(demo_database, name) for name in MINE]
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e', 'Items for an e2e test', gen_random_uuid(), null)")
        person = conn.execute(
            b"insert into party.party (kind, name, parent_id, keycloak_subject) select 'person', 'Pia Triage',"
            b" c.org_id, 'sub-st-pia' from cmdb.ci c where c.id = %s returning id",
            (apps[0],),
        ).fetchone()
        assert person is not None
        for app in apps:
            conn.execute(
                b"insert into party.ci_contact (ci_id, party_id, role) values (%s, %s, 'technical_owner')",
                (app, person[0]),
            )
    context = browser.new_context(base_url=open_url)
    try:
        upload = context.new_page()
        for app, name in zip(apps, MINE, strict=True):
            _upload(upload, app, name, "2.14.1")
            expect(upload.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()
    finally:
        context.close()
    _match_and_reach(demo_database)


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


@pytest.fixture
def old_exposures(demo_database: str, exposure: None) -> Iterator[None]:
    """Every open exposure was found a month ago; back to its day after."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"update vuln.exposure set opened_at = opened_at - interval '30 days' where closed_at is null")
    try:
        yield
    finally:
        with psycopg.connect(demo_database) as conn:
            conn.execute(b"update vuln.exposure set opened_at = opened_at + interval '30 days' where closed_at is null")


def _go(page: Page, address: str) -> None:
    """Open an address of the app without a page load (a page load signs in again and lands on Home)."""
    page.evaluate(
        "(a) => { history.pushState(null, '', new URL(a, document.baseURI));"
        " dispatchEvent(new PopStateEvent('popstate')); }",
        address,
    )
    expect(page.locator("main .c-loading")).to_have_count(0)


def _open(page: Page, base_url: str, user: str, address: str = "vulnerabilities") -> None:
    """Sign in, open the address, and wait for its page with its data (review of U14: a heading that is no longer
    "Home" can still be the page before, or a page without its data)."""
    sign_in_as(page, base_url, user)
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()
    _go(page, address)
    path = address.split("?")[0]
    if path == "vulnerabilities":
        expect(page.get_by_role("heading", level=1, name="Vulnerabilities", exact=True)).to_be_visible()
        expect(page.locator(".c-table-toolbar__count")).to_be_visible()
    else:
        code = path.removeprefix("vulnerabilities/")
        assert code != path, address
        expect(page.get_by_role("heading", level=1, name=code, exact=True)).to_be_visible()
        expect(page.locator("#vulnerability-why")).to_be_visible()
        # The exposed items come by a call of their own: every CVE page of this file has one (the fixture exposure).
        expect(page.locator("#exposed-items").get_by_role("row").filter(has_text=APP)).to_be_visible()
    expect(page.locator("main .c-loading")).to_have_count(0)


def _counts(page: Page) -> tuple[int, int]:
    """The counts of the list: vulnerabilities, and items that have one."""
    count = page.locator(".c-table-toolbar__count")
    expect(count).to_be_visible()
    text = count.inner_text().strip()
    if text.startswith("No vulnerability matches"):
        return 0, 0
    found = re.search(r"of (\d+), on (\d+) item", text)
    assert found is not None, text
    return int(found[1]), int(found[2])


def _quick(page: Page, label: str) -> Locator:
    return page.get_by_role("group", name="Quick filters").get_by_label(label, exact=True)


def test_e2e_each_quick_filter_is_a_toggle_in_the_address(page: Page, base_url: str, exposure: None) -> None:
    _open(page, base_url, "st-ros")
    group = page.get_by_role("group", name="Quick filters")
    expect(group.get_by_role("checkbox")).to_have_count(4)
    assert [t.strip() for t in group.locator("label").all_inner_texts()] == QUICK
    total, _ = _counts(page)
    for label, key in zip(QUICK, ("kev=yes", "service=critical", "undecided=yes", "new=week"), strict=True):
        _quick(page, label).check()
        expect(page).to_have_url(re.compile(re.escape(key)))
        expect(page.locator("#vulnerability-list")).to_contain_text(CVE)
        shown, _ = _counts(page)
        assert shown <= total, label
        if label == "Known exploited":
            for why in page.locator("#vulnerability-list tbody tr td:nth-child(2)").all_inner_texts():
                assert why.startswith("Known exploited."), why
        _quick(page, label).uncheck()
        expect(page).to_have_url(f"{base_url}/ui/vulnerabilities")


def test_e2e_new_this_week_leaves_out_an_old_exposure(
    page: Page, base_url: str, exposure: None, old_exposures: None
) -> None:
    _open(page, base_url, "st-ros", "vulnerabilities?new=week")
    expect(_quick(page, "New this week")).to_be_checked()
    expect(page.get_by_text("No vulnerability matches on the items you may read.")).to_be_visible()
    _quick(page, "New this week").uncheck()
    expect(page.locator("#vulnerability-list")).to_contain_text(CVE)


def test_e2e_the_filters_go_round_through_the_address(page: Page, base_url: str, exposure: None) -> None:
    _open(page, base_url, "st-ros", "vulnerabilities?kev=yes&undecided=yes&severity=critical")
    more = page.locator("#vuln-more")
    expect(_quick(page, "Known exploited")).to_be_checked()
    expect(_quick(page, "No decision yet")).to_be_checked()
    expect(_quick(page, "Reaches a critical service")).not_to_be_checked()
    expect(more).to_have_attribute("open", "")
    expect(more.locator("summary")).to_have_text("More filters (1)")
    expect(more.get_by_label("Severity")).to_have_value("critical")
    expect(page.locator("#vulnerability-list")).to_contain_text(CVE)
    # A choice of "More filters" goes into the address too.
    more.locator("#vuln-epss-min").fill("50")
    more.locator("#vuln-epss-min").press("Tab")
    expect(page).to_have_url(re.compile(r"epss_min=50"))
    expect(more.locator("summary")).to_have_text("More filters (2)")
    # The address opens the same list (a shared link), from another page.
    address = page.url
    _go(page, "patches")
    expect(page.get_by_role("heading", level=1, name="Patches")).to_be_visible()
    _go(page, address)
    expect(_quick(page, "Known exploited")).to_be_checked()
    expect(page.locator("#vuln-more")).to_have_attribute("open", "")
    expect(page.locator("#vuln-epss-min")).to_have_value("50")
    expect(page.locator("#vulnerability-list")).to_contain_text(CVE)
    # "Clear the filters" takes them all away; "More filters" stays as the person left it (open).
    page.get_by_role("link", name="Clear the filters").click()
    expect(page).to_have_url(f"{base_url}/ui/vulnerabilities")
    for label in QUICK:
        expect(_quick(page, label)).not_to_be_checked()
    expect(page.locator("#vuln-more summary")).to_have_text("More filters")
    # A bare address opens with "More filters" folded.
    _go(page, "patches")
    _go(page, "vulnerabilities")
    expect(page.locator("#vuln-more")).not_to_have_attribute("open", "")
    expect(page.locator("#vuln-more select").first).to_be_hidden()


def test_e2e_security_sees_every_item_by_default(page: Page, base_url: str, exposure: None) -> None:
    _open(page, base_url, "st-ros")
    expect(page).to_have_url(f"{base_url}/ui/vulnerabilities")
    expect(page.locator("#vuln-items")).to_have_value("all")
    expect(page.locator("main header.c-page-header")).to_contain_text("On the items you may read.")
    assert _counts(page)[1] >= len(MINE) + 1


def test_e2e_an_editor_sees_their_items_by_default(page: Page, base_url: str, exposure: None) -> None:
    _open(page, base_url, "st-pia")
    expect(page).to_have_url(f"{base_url}/ui/vulnerabilities")
    expect(page.locator("#vuln-items")).to_have_value("mine")
    expect(page.locator("main header.c-page-header")).to_contain_text("On your items.")
    expect(page.locator("#vulnerability-list")).to_contain_text(CVE)
    assert _counts(page)[1] == len(MINE)
    page.locator("#vuln-items").select_option("all")
    expect(page).to_have_url(re.compile(r"items=all"))
    expect(page.locator(".c-table-toolbar__count")).not_to_contain_text(f"on {len(MINE)} items")
    assert _counts(page)[1] >= len(MINE) + 1


def test_e2e_the_feed_line_is_on_the_three_pages(page: Page, base_url: str, exposure: None) -> None:
    _open(page, base_url, "st-ros")
    for address, line in (
        ("vulnerabilities", "#vulns-feeds-line"),
        (f"vulnerabilities/{CVE}", "#cve-feeds-line"),
        ("patches", "#patches-feeds-line"),
    ):
        _go(page, address)
        header = page.locator("main header.c-page-header")
        expect(header.locator(line)).to_contain_text("Vulnerability data:")
        expect(header.locator(line)).to_contain_text(" UTC")
        expect(page.locator(".c-banner")).to_have_count(0)


def test_e2e_a_late_feed_shows_the_banner_on_the_pages(page: Page, base_url: str, late_kev: str) -> None:
    _open(page, base_url, "st-ros")
    for address, banner in (("vulnerabilities", "#vulns-feeds-late"), (f"vulnerabilities/{CVE}", "#cve-feeds-late")):
        _go(page, address)
        found = page.locator(banner)
        expect(found).to_be_visible()
        expect(found).to_contain_text("The vulnerability data may be out of date.")
        expect(found).to_contain_text(f"{late_kev}: no successful import for 48 hours")
    page.locator("#cve-feeds-late").get_by_role("link", name="Open the feeds").click()
    expect(page.get_by_role("heading", level=1, name="Feeds")).to_be_visible()


def test_e2e_the_cve_page_answers_in_the_order_of_the_question(page: Page, base_url: str, exposure: None) -> None:
    _open(page, base_url, "st-ros", f"vulnerabilities/{CVE}")
    expect(page.locator("#services-at-risk").get_by_role("row").filter(has_text=SERVICE)).to_be_visible()
    expect(page.locator("#fixed-versions")).to_be_visible()
    order = page.evaluate(
        "() => [...document.querySelectorAll('#vulnerability-why, #at-risk, #exposed, #fix, #patches,"
        " #feeds-fold, #references-fold')].map(e => e.id)"
    )
    assert order[:5] == ["vulnerability-why", "at-risk", "exposed", "fix", "patches"], order
    assert order[5] == "feeds-fold", order
    expect(page.locator("#services-at-risk").get_by_role("row").filter(has_text=SERVICE)).to_be_visible()
    row = page.locator("#exposed-items").get_by_role("row").filter(has_text=APP)
    expect(row).to_contain_text(f"{OWNER} (Owner)")
    expect(page.locator("#fixed-versions")).to_contain_text("log4j-core: fixed in 2.15.0")
    # The folded parts: closed, opened by a click.
    feeds = page.locator("#feeds-fold")
    expect(feeds).not_to_have_attribute("open", "")
    expect(page.locator("#feed-statements")).to_be_hidden()
    feeds.locator("summary").click()
    expect(page.locator("#feed-statements")).to_be_visible()
    expect(page.locator("#feed-statements")).to_contain_text("before 2.15.0")


def test_e2e_the_cve_page_prints_with_its_folded_parts_open(page: Page, base_url: str, exposure: None) -> None:
    _open(page, base_url, "st-ros", f"vulnerabilities/{CVE}")
    expect(page.locator("#feed-statements")).to_be_hidden()
    page.evaluate(
        "() => { window.__printed = 0; window.print = () => {"
        " window.__open = [...document.querySelectorAll('details.c-cve__fold')].every(d => d.open);"
        " window.__printed++; }; }"
    )
    page.get_by_role("button", name="Print").click()
    # Wait for the call: a page may print only once it has loaded (tests/test_code_rules.py).
    page.wait_for_function("() => window.__printed === 1")
    assert page.evaluate("() => window.__open") is True
    expect(page.locator("#feed-statements")).to_be_hidden()
    # On paper (the print media): the folded parts are open, the controls are not shown.
    page.emulate_media(media="print")
    expect(page.locator("#feed-statements")).to_be_visible()
    expect(page.locator("#exposed-items").get_by_role("row").filter(has_text=APP)).to_be_visible()
    expect(page.get_by_role("button", name="More")).to_be_hidden()
    page.emulate_media(media="screen")
    expect(page.locator("#feed-statements")).to_be_hidden()


def test_e2e_more_exports_the_exposed_items_and_the_owners(
    page: Page, base_url: str, exposure: None, tmp_path: Path
) -> None:
    _open(page, base_url, "st-ros", f"vulnerabilities/{CVE}")
    expect(page.locator("#exposed-items").get_by_role("row").filter(has_text=APP)).to_be_visible()
    for name, file, words in (
        ("Export the exposed items", f"exposed-{CVE.lower()}.csv", [APP, OWNER, "log4j-core 2.14.1 (fixed in 2.15.0)"]),
        ("Export the owners", f"owners-{CVE.lower()}.csv", [f"{OWNER},Person,Owner,{APP}"]),
    ):
        page.get_by_role("button", name="More", exact=True).click()
        with page.expect_download() as info:
            page.get_by_role("menuitem", name=name).click()
        download = info.value
        assert download.suggested_filename == file
        # save_as, not path(): in CI the browser runs remotely and has no local path (tests/test_code_rules.py).
        saved = tmp_path / file
        download.save_as(saved)
        text = saved.read_text(encoding="utf-8-sig")
        for word in words:
            assert word in text, (name, word, text)


def test_e2e_a_writer_records_one_decision_for_several_items(page: Page, base_url: str, exposure: None) -> None:
    _open(page, base_url, "st-pia", f"vulnerabilities/{CVE}")
    items = page.locator("#exposed-items")
    for name in MINE:
        page.get_by_label(f"Choose {name}").check()
    form = page.get_by_role("form", name=f"Decide on {CVE}")
    expect(form.get_by_role("heading", name=f"Decide on {CVE} for 2 items")).to_be_visible()
    form.get_by_label("Decision").select_option("mitigated")
    until = page.evaluate("() => new Date(Date.now() + 20 * 86400000).toISOString().slice(0, 10)")
    form.get_by_label("Until").fill(until)
    form.get_by_label("Note").fill("A rule in the firewall blocks the lookup.")
    form.get_by_role("button", name="Record the decision").click()
    expect(page.get_by_role("status").filter(has_text="The decision was recorded for 2 items.")).to_be_visible()
    for name in MINE:
        expect(items.get_by_role("row").filter(has_text=name)).to_contain_text(f"Mitigated until {until}")
    # "No decision yet" on the editor's items leaves this vulnerability out now.
    _go(page, "vulnerabilities")
    expect(page.locator("#vulnerability-list").get_by_role("link", name=CVE)).to_be_visible()
    _quick(page, "No decision yet").check()
    expect(page).to_have_url(re.compile(r"undecided=yes"))
    expect(page.locator(".c-table-toolbar__count")).to_be_visible()
    expect(page.locator("main .c-loading")).to_have_count(0)
    expect(page.locator("#vulnerability-list").get_by_role("link", name=CVE)).to_have_count(0)


def test_e2e_software_is_under_security_for_the_security_profile(page: Page, base_url: str, exposure: None) -> None:
    _open(page, base_url, "st-ros")
    nav = page.get_by_role("navigation", name="Main")
    toggle = nav.get_by_role("button", name="Security", exact=True)
    expect(toggle).to_have_attribute("aria-expanded", "true")
    security = nav.locator(f"#{toggle.get_attribute('aria-controls')}")
    expect(security.locator("a.c-nav__link")).to_have_count(3)
    links = [t.strip() for t in security.locator("a.c-nav__link").all_inner_texts()]
    assert links == ["Vulnerabilities", "Patches", "Software"], links
    expect(nav.get_by_role("button", name="Inventory", exact=True)).to_have_count(0)
    expect(nav.get_by_role("link", name="Feeds", exact=True)).to_have_count(0)
    security.get_by_role("link", name="Software").click()
    expect(page.get_by_role("heading", level=1, name="Software")).to_be_visible()
    _go(page, "software?purl=pkg:maven/org.apache.logging.log4j/log4j-core")
    expect(page.get_by_label("Below version")).to_have_attribute(
        "placeholder", "For example 2.17.0: the items with log4j-core before 2.17.0"
    )
    # The Feeds page still opens by its address.
    _go(page, "feeds")
    expect(page.get_by_role("heading", level=1, name="Feeds")).to_be_visible()
