"""End-to-end UI tests of the item page as a hub (UX plan step U11).

The item page opens on the Overview, with the tabs Overview, Relations, Security, Sources, Activity and All sections.
The tab is in the address (`?tab=relations`), so the back and forward buttons move between tabs, and an old link to a
section (`#history`) opens the tab that holds it. "Edit" is the one primary action; the other actions are in "More".
Print uses "All sections". A pill under the header says what needs action and opens its place. Open mode (sign-in
off) is in tests/test_e2e_item_tabs_open.py.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). The data is written in SQL on the
demo database; every item it writes has a name that starts with `e2e-it`.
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

import test_e2e_sign_in
from test_e2e_sign_in import sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

# The items of the module fixture are shared by the tests of this file.
pytestmark = pytest.mark.xdist_group("e2e_item_tabs")

TABS = "Views of this item"


def _id(url: str, name: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select id from cmdb.ci where name = %s and deleted_at is null", (name,)).fetchone()
    assert row is not None
    return str(row[0])


@pytest.fixture(scope="module")
def estate(demo_database: str) -> dict[str, str]:
    """e2e-it-app: an application with no owner, in the organization of demo-app-billing, where Ana may write."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e item tabs')")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) "
            b"select k.id, 'e2e-it-app', 'active', (select c.org_id from cmdb.ci c where c.name = 'demo-app-billing') "
            b"from cmdb.ci_class k where k.code = 'application'"
        )
    return {"billing": _id(demo_database, "demo-app-billing"), "app": _id(demo_database, "e2e-it-app")}


def _open(page: Page, base_url: str, user: str, address: str, name: str) -> None:
    """Sign in as `user` and open `address`: the sign-in comes back to the page asked for."""
    sign_in_as(page, base_url, user)
    page.goto(address)
    expect(page.get_by_role("heading", level=1, name=name)).to_be_visible()


def _tab(page: Page, label: str) -> None:
    page.get_by_role("navigation", name=TABS).get_by_role("link", name=re.compile(rf"^{label}( \(\d+\))?$")).click()


def _current(page: Page, label: str) -> None:
    expect(page.get_by_role("navigation", name=TABS).locator('[aria-current="page"]')).to_have_text(
        re.compile(rf"^\s*{label}")
    )


def _more(page: Page) -> None:
    page.get_by_role("button", name="More", exact=True).click()


def test_e2e_the_item_opens_on_the_overview_and_each_tab_is_an_address(
    page: Page, base_url: str, estate: dict[str, str]
) -> None:
    _open(page, base_url, "ana", f"/ui/cis/{estate['billing']}", "demo-app-billing")
    _current(page, "Overview")
    expect(page.get_by_role("complementary", name="Key facts")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="Contacts")).to_be_visible()
    expect(page.get_by_role("navigation", name="Sections")).to_have_count(0)
    # The relations count helps to decide; no tab shows 0.
    relations = page.get_by_role("navigation", name=TABS).get_by_role("link", name=re.compile(r"^Relations \(\d+\)$"))
    expect(relations).to_be_visible()
    expect(page.get_by_role("navigation", name=TABS)).not_to_contain_text("(0)")

    _tab(page, "Relations")
    expect(page).to_have_url(re.compile(r"[?&]tab=relations"))
    expect(page.get_by_role("heading", level=2, name="Impact and dependencies")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="Contacts")).to_have_count(0)
    _tab(page, "Security")
    expect(page).to_have_url(re.compile(r"[?&]tab=security"))
    expect(page.locator("#ci-vulnerabilities h2")).to_be_visible()
    _tab(page, "Sources")
    expect(page).to_have_url(re.compile(r"[?&]tab=sources"))
    expect(page.get_by_role("heading", level=2, name="Identifiers")).to_be_visible()
    _tab(page, "Activity")
    expect(page).to_have_url(re.compile(r"[?&]tab=activity"))
    expect(page.get_by_role("table", name="History of this item, newest first")).to_be_visible()
    _tab(page, "All sections")
    expect(page).to_have_url(re.compile(r"[?&]tab=all"))
    expect(page.get_by_role("navigation", name="Sections")).to_be_visible()
    for heading in ("Attributes", "Identifiers", "Relationships", "Contacts", "Impact and dependencies", "History"):
        expect(page.get_by_role("heading", level=2, name=heading)).to_be_visible()

    # Back and forward move between the tabs.
    page.go_back()
    _current(page, "Activity")
    page.go_back()
    _current(page, "Sources")
    page.go_forward()
    _current(page, "Activity")
    expect(page).to_have_url(re.compile(r"[?&]tab=activity"))


def test_e2e_an_old_section_link_opens_the_tab_that_holds_it(page: Page, base_url: str, estate: dict[str, str]) -> None:
    _open(page, base_url, "ana", f"/ui/cis/{estate['billing']}#history", "demo-app-billing")
    _current(page, "Activity")
    history = page.get_by_role("table", name="History of this item, newest first")
    expect(history).to_be_in_viewport()
    # `?view=impact` of before opens Relations, at the impact.
    page.evaluate(
        "(a) => { history.pushState(null, '', new URL(a, document.baseURI));"
        " dispatchEvent(new PopStateEvent('popstate')); }",
        f"cis/{estate['billing']}?view=impact",
    )
    _current(page, "Relations")
    # Changed for UX plan U13: one table by class, and the views are two questions.
    expect(page.get_by_role("table", name="Business service: impacted if this item fails")).to_be_visible()
    # The views of the impact keep the tab.
    page.get_by_role("navigation", name="Impact and dependencies").get_by_role(
        "link", name="What does this need?"
    ).click()
    expect(page).to_have_url(re.compile(r"view=dependencies"))
    _current(page, "Relations")


def test_e2e_print_shows_all_sections(page: Page, base_url: str, estate: dict[str, str]) -> None:
    _open(page, base_url, "ana", f"/ui/cis/{estate['billing']}", "demo-app-billing")
    _current(page, "Overview")
    # The fake print notes what the page holds at the time of the call: every section must have its data then.
    page.evaluate(
        "() => { window.printed = []; window.print = () => { window.printed.push({"
        " headings: Array.from(document.querySelectorAll('main h2')).map((h) => h.textContent.trim()),"
        " history: document.querySelectorAll('#history tbody tr').length }); }; }"
    )
    _more(page)
    page.get_by_role("menuitem", name="Print").click()
    expect(page).to_have_url(re.compile(r"[?&]tab=all"))
    page.wait_for_function("() => window.printed.length === 1")
    printed = page.evaluate("() => window.printed[0]")
    for heading in (
        "Attributes",
        "Identifiers",
        "Relationships",
        "Contacts",
        "Impact and dependencies",
        "Software",
        "Vulnerabilities",
        "History",
    ):
        assert heading in printed["headings"], (heading, printed["headings"])
    assert printed["history"] > 0
    page.emulate_media(media="print")
    for heading in ("Attributes", "Relationships", "Contacts", "Impact and dependencies", "History"):
        expect(page.get_by_role("heading", level=2, name=heading)).to_be_visible()
    expect(page.get_by_role("navigation", name=TABS)).to_be_hidden()
    expect(page.get_by_role("button", name="More", exact=True)).to_be_hidden()
    page.emulate_media(media="screen")
    # Back goes to the tab of before.
    page.go_back()
    _current(page, "Overview")


def test_e2e_ctrl_p_on_a_tab_says_how_to_print_the_whole_item(
    page: Page, base_url: str, estate: dict[str, str]
) -> None:
    _open(page, base_url, "ana", f"/ui/cis/{estate['billing']}?tab=relations", "demo-app-billing")
    note = page.locator("#print-tab-note")
    expect(note).to_be_hidden()
    page.emulate_media(media="print")
    expect(note).to_have_text("This is the tab Relations. To print the whole item, use More > Print.")
    page.emulate_media(media="screen")
    _tab(page, "All sections")
    expect(page.locator("#print-tab-note")).to_have_count(0)


def test_e2e_edit_and_the_actions_of_more_still_work(page: Page, base_url: str, estate: dict[str, str]) -> None:
    _open(page, base_url, "ana", f"/ui/cis/{estate['app']}", "e2e-it-app")
    more = page.get_by_role("button", name="More", exact=True)
    _more(page)
    menu = page.get_by_role("menu", name="More")
    names = [n.strip() for n in menu.get_by_role("menuitem").all_inner_texts()]
    assert names == ["Copy", "Save as template", "See at a date", "Print", "Delete"]
    # Delete asks first; Cancel gives the focus back to "More".
    menu.get_by_role("menuitem", name="Delete").click()
    dialog = page.get_by_role("dialog", name="Delete e2e-it-app?")
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="Cancel").click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(more).to_be_focused()
    # See at a date.
    _more(page)
    page.get_by_role("menuitem", name="See at a date").click()
    expect(page).to_have_url(re.compile(rf"/ui/cis/{estate['app']}/at"))
    page.go_back()
    # Copy.
    _more(page)
    page.get_by_role("menuitem", name="Copy").click()
    expect(page).to_have_url(re.compile(rf"/ui/cis/{estate['app']}/copy"))
    page.go_back()
    # Save as template.
    _more(page)
    page.get_by_role("menuitem", name="Save as template").click()
    expect(page).to_have_url(re.compile(rf"/ui/templates/new\?from={estate['app']}"))
    page.go_back()
    # Edit, the primary action.
    page.get_by_role("link", name="Edit", exact=True).click()
    expect(page).to_have_url(re.compile(rf"/ui/cis/{estate['app']}/edit"))


def test_e2e_the_pill_of_an_item_with_no_owner_opens_its_contacts(
    page: Page, base_url: str, estate: dict[str, str]
) -> None:
    # Changed for UX plan U12: for a person who may change the item, the pill opens the quick edit of the owner
    # (tests/test_e2e_item_quick_edit.py); for a reader it still opens the contacts.
    _open(page, base_url, "rita", f"/ui/cis/{estate['app']}?tab=activity", "e2e-it-app")
    pill = page.get_by_role("link", name="No owner")
    expect(pill).to_be_visible()
    pill.click()
    expect(page).to_have_url(re.compile(r"[?&]tab=overview#contacts$"))
    _current(page, "Overview")
    expect(page.get_by_role("heading", level=2, name="Contacts")).to_be_in_viewport()


def test_e2e_a_reader_sees_no_edit_and_only_the_actions_they_may_use(
    page: Page, base_url: str, estate: dict[str, str]
) -> None:
    _open(page, base_url, "rita", f"/ui/cis/{estate['billing']}", "demo-app-billing")
    _current(page, "Overview")
    expect(page.get_by_role("link", name="Edit", exact=True)).to_have_count(0)
    _more(page)
    names = [n.strip() for n in page.get_by_role("menu", name="More").get_by_role("menuitem").all_inner_texts()]
    assert names == ["See at a date", "Print"]
    page.keyboard.press("Escape")
    tabs = page.get_by_role("navigation", name=TABS)
    for tab in ("Overview", "Relations", "Activity", "All sections"):
        expect(tabs.get_by_role("link", name=re.compile(rf"^{tab}"))).to_be_visible()


LOG4J = "pkg:maven/org.apache.logging.log4j/log4j-core"
KEV = "CVE-2099-11001"


def _sbom(name: str, count: int) -> bytes:
    """A CycloneDX SBOM with `count` components: a long software list above the vulnerabilities."""
    parts = [
        {"type": "library", "name": f"lib-{n:02}", "version": "1.0", "purl": f"pkg:maven/e2e.it/lib-{n:02}@1.0"}
        for n in range(count)
    ]
    doc = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "metadata": {"component": {"name": name}},
        "components": parts,
    }
    return json.dumps(doc).encode()


def test_e2e_the_exploited_cve_pill_lands_at_the_vulnerabilities(page: Page, base_url: str, demo_database: str) -> None:
    """e2e-it-sbom: an application with a long software list and an exploited CVE (written in SQL)."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e item tabs pill')")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) "
            b"select k.id, 'e2e-it-sbom', 'active', (select c.org_id from cmdb.ci c where c.name = 'demo-app-billing') "
            b"from cmdb.ci_class k where k.code = 'application'"
        )
        conn.execute(b"set local session_replication_role = replica")
        conn.execute(
            b"insert into vuln.vulnerability (code, severity, cvss_score, kev_added) "
            b"values (%s, 'high', 8.8, current_date - 10)",
            (KEV,),
        )
        conn.execute(
            b"insert into vuln.exposure (ci_id, vuln_id, org_id, to_check, exact) "
            b"select c.id, v.id, c.org_id, false, true from cmdb.ci c, vuln.vulnerability v "
            b"where c.name = 'e2e-it-sbom' and v.code = %s",
            (KEV,),
        )
    item = _id(demo_database, "e2e-it-sbom")
    page.set_viewport_size({"width": 1280, "height": 700})
    _open(page, base_url, "ana", f"/ui/cis/{item}?tab=security", "e2e-it-sbom")
    form = page.get_by_role("form", name="Upload an SBOM")
    form.get_by_label("SBOM file (CycloneDX JSON)").set_input_files(
        files=[{"name": "bom.json", "mimeType": "application/json", "buffer": _sbom("e2e-it-sbom", 40)}]
    )
    form.get_by_label("Reason").fill("e2e test")
    form.get_by_role("button", name="Upload").click()
    expect(page.get_by_role("status").filter(has_text="The SBOM was loaded")).to_be_visible()

    # From the Overview, the pill opens Security at the vulnerabilities, once the software list above is drawn.
    page.goto(f"/ui/cis/{item}")
    _current(page, "Overview")
    pill = page.get_by_role("link", name="1 exploited CVE")
    expect(pill).to_be_visible()
    pill.click()
    expect(page).to_have_url(re.compile(r"[?&]tab=security#ci-vulnerabilities$"))
    heading = page.locator("#ci-vulnerabilities h2").first
    expect(page.locator("#ci-vulnerabilities")).to_contain_text(KEV)
    expect(page.locator("#software-items")).to_contain_text("lib-39")
    _lands_on_top(page, "#ci-vulnerabilities")
    expect(heading).to_be_in_viewport()

    # The same pill again, with the same address, scrolls there again.
    page.evaluate("() => window.scrollTo(0, 0)")
    expect(heading).not_to_be_in_viewport()
    page.get_by_role("link", name="1 exploited CVE").click()
    _lands_on_top(page, "#ci-vulnerabilities")
    expect(heading).to_be_in_viewport()


def _lands_on_top(page: Page, selector: str) -> None:
    """The section is at the top of the window, under the top bar (`scroll-padding-top`), or the page is scrolled to
    its end with the section in the upper half."""
    page.wait_for_function(
        "(s) => { const top = document.querySelector(s).getBoundingClientRect().top;"
        " const pad = parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0;"
        " const end = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2;"
        " return Math.abs(top - pad) < 4 || (end && top >= 0 && top < window.innerHeight / 2); }",
        arg=selector,
    )
