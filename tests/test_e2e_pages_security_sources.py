"""End-to-end smoke tests of the Security and Sources pages in the design system (UI overhaul step 7, ADR 0061).

One test per page: Vulnerabilities and the page of one, Patches, Feeds, Sources (list, page, form, mapping),
Identification rules, Which source wins, Sync runs and the page of one, Records to review, Records to link, and the
two imports. Each page has one `h1`, in its page header (inside the content, not a second banner); it does not
scroll sideways in a window of 1280 px nor of 1024 px (a wider table scrolls in its own named region); the first
control of the page shows the focus ring when the keyboard reaches it.

Same harness as tests/test_e2e_ui.py (sign-in off, so every page and form is open); the module-scoped fixtures give
this file its own database. A module fixture loads the sample feeds and sends an SBOM (tests/test_e2e_print_cve.py),
so the vulnerability, the sync run and the source have data. Every item it writes has a name that starts with
`e2e-pages-b`.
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
from test_e2e_print_cve import make_exposure

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

CVE = "CVE-2021-44228"

# The page (its address, with {names} read from the database) and the words of its h1.
PAGES = [
    ("/vulnerabilities", "Vulnerabilities"),
    (f"/vulnerabilities/{CVE}", CVE),
    ("/patches", "Patches"),
    ("/feeds", "Feeds"),
    ("/sources", "Sources"),
    ("/sources/{source}", "{source_name}"),
    ("/sources/new", "New source"),
    ("/sources/{source}/edit", "Edit {source_name}"),
    ("/sources/{source}/mapping", "Mapping of {source_name}"),
    ("/identification-rules", "Identification rules"),
    ("/recon-rules", "Which source wins"),
    ("/sync-runs", "Sync runs"),
    ("/sync-runs/{run}", "Run {run} of {run_source}"),
    ("/sync-review", "Records to review"),
    ("/records-to-link", "Records to link"),
    ("/import", "Import from a CSV file"),
    ("/import/file", "Import a CSV file with a column mapping"),
]

# The controls a person reaches with the keyboard, in the content of the page.
CONTROLS = "main#content :is(a[href], input:not([type=hidden]), select, textarea, button):visible"


@pytest.fixture(scope="module")
def names(demo_database: str, base_url: str, browser: Browser) -> dict[str, str]:
    """An exposure of Log4Shell, then the code and name of a source that is not edited by hand, and the latest run."""
    make_exposure(demo_database, base_url, browser, "e2e-pages-b-shop", "e2e-pages-b-service", "E2E Pages Owner")
    out: dict[str, str] = {}
    with psycopg.connect(demo_database) as conn:
        source = conn.execute(
            b"select code, label from recon.source where kind <> 'manual' order by code limit 1"
        ).fetchone()
        run = conn.execute(
            b"select r.id, s.label from recon.run r join recon.source s on s.id = r.source_id"
            b" order by r.id desc limit 1"
        ).fetchone()
    assert source is not None and run is not None
    out["source"], out["source_name"] = str(source[0]), str(source[1])
    out["run"], out["run_source"] = str(run[0]), str(run[1])
    return out


def _open(page: Page, path: str, title: str) -> None:
    page.goto("/ui" + path)
    main = page.locator("main#content")
    expect(main.get_by_role("heading", level=1, name=title, exact=True)).to_be_visible()
    expect(main.locator(".c-loading")).to_have_count(0)  # loaded


def _no_sideways_scroll(page: Page) -> bool:
    return bool(page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"))


def _too_wide(page: Page) -> list[str]:
    """The elements of the content that go past the right edge of the window, to say what to fix."""
    return list(
        page.evaluate(
            "() => [...document.querySelectorAll('main *')]"
            ".filter(e => e.getBoundingClientRect().right > document.documentElement.clientWidth + 1)"
            ".slice(0, 5).map(e => `${e.tagName.toLowerCase()}#${e.id}.${e.className}`)"
        )
    )


@pytest.mark.parametrize(("path", "heading"), PAGES, ids=[p for p, _ in PAGES])
def test_e2e_a_security_or_sources_page_follows_the_design_system(
    page: Page, names: dict[str, str], path: str, heading: str
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    title = heading.format(**names)
    _open(page, path.format(**names), title)

    # One h1, in the page header, which is a header of the content and not a second banner.
    expect(page.locator("h1")).to_have_count(1)
    header = page.locator("main#content header.c-page-header")
    expect(header).to_have_count(1)
    expect(header.locator("h1")).to_have_text(title)
    expect(page.get_by_role("banner")).to_have_count(1)

    # Nothing goes past the right edge of the window.
    assert _no_sideways_scroll(page), _too_wide(page)

    # The first control of the page shows the focus ring when the keyboard reaches it (a page with nothing to do,
    # such as an empty review queue, has no control).
    if page.locator(CONTROLS).count() == 0:
        return
    first = page.locator(CONTROLS).filter(visible=True).first
    first.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    expect(first).to_be_focused()
    ring = first.evaluate(
        "el => { const s = getComputedStyle(el); return { visible: el.matches(':focus-visible'),"
        " style: s.outlineStyle, width: parseFloat(s.outlineWidth) }; }"
    )
    assert ring["visible"], title
    assert ring["style"] != "none", title
    assert ring["width"] >= 2, title


@pytest.mark.parametrize(("path", "heading"), PAGES, ids=[p for p, _ in PAGES])
def test_e2e_a_security_or_sources_page_fits_a_window_of_1024_px(
    page: Page, names: dict[str, str], path: str, heading: str
) -> None:
    page.set_viewport_size({"width": 1024, "height": 768})
    _open(page, path.format(**names), heading.format(**names))
    assert _no_sideways_scroll(page), _too_wide(page)


def test_e2e_only_states_that_need_action_have_a_pill(page: Page, names: dict[str, str]) -> None:
    # The vulnerability that matches an item says so in its header; the list of sources and of runs, and the feeds,
    # show no pill when nothing failed and no run waits after the safety stop.
    page.set_viewport_size({"width": 1280, "height": 800})
    _open(page, f"/vulnerabilities/{CVE}", CVE)
    expect(page.locator("main header.c-page-header .c-pill")).to_have_text("1 item affected")
    for path, title in (("/feeds", "Feeds"), ("/sources", "Sources"), ("/sync-runs", "Sync runs")):
        _open(page, path, title)
        texts = page.locator("main .c-pill").all_text_contents()
        assert all(t.strip() in {"Failed", "Safety stop", "Import failed", "Data out of date"} for t in texts), texts
