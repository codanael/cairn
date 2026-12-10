"""End-to-end UI tests, phase 5 step 3: the Feeds page shows the imports of the sample feeds; an administrator turns a
feed off and on.

Same harness as tests/test_e2e_ui.py; the module-scoped fixtures give this file its own database, so what these tests
write never reaches the other files. The feeds are imported from the sample files of tests/data/vuln with the import
of the worker (the mirror is a folder). `ci/e2e` runs this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import re
import threading
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

from playwright.sync_api import Page, expect
from psycopg_pool import AsyncConnectionPool

import test_e2e_ui
from cairn.config import Settings
from cairn.jobs import store as jobs_store
from cairn.telemetry import Telemetry
from cairn.vuln import feeds
from cairn.vuln.jobs import import_feed

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

DATA = Path(__file__).parent / "data" / "vuln"


async def _import_all(url: str) -> None:
    telemetry = Telemetry.create(Settings(database_url=url))
    try:
        async with AsyncConnectionPool(url, min_size=1, max_size=2, open=False) as pool:
            db = jobs_store.Db(pool, telemetry)
            for code in ("osv-maven", "osv-pypi", "osv-npm", "kev", "epss"):
                await import_feed(db.fetch, feeds.FolderMirror(DATA), code, None)
    finally:
        telemetry.shutdown()


@pytest.fixture(scope="module")
def imported(demo_database: str) -> str:
    """The sample feeds, imported once (in a thread of its own: the browser keeps its own event loop)."""
    errors: list[BaseException] = []

    def work() -> None:
        try:
            asyncio.run(_import_all(demo_database))
        except BaseException as exc:  # noqa: BLE001 (given back to the test)
            errors.append(exc)

    thread = threading.Thread(target=work)
    thread.start()
    thread.join(120)
    assert not errors, errors
    return demo_database


def test_e2e_feeds_page_shows_the_feeds_and_their_imports(imported: str, page: Page) -> None:
    page.goto("/ui/")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Feeds", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Feeds")).to_be_visible()
    table = page.locator("#feeds")
    kev = table.get_by_role("row").filter(has_text="CISA known exploited vulnerabilities")
    expect(kev).to_contain_text("On")
    expect(kev).to_contain_text("Done")
    expect(kev).to_contain_text("2 new")
    expect(kev).to_contain_text("2026-12-10 06:00")  # the date of the data, from the manifest
    expect(table.get_by_role("row").filter(has_text="OSV, Go")).to_contain_text("Never")

    imports = page.locator("#imports")
    expect(imports.get_by_role("row")).to_have_count(6)  # the header and five imports
    page.get_by_label("Feed").select_option(label="FIRST EPSS scores")
    expect(page).to_have_url(re.compile(r"/ui/feeds\?feed=epss$"))
    expect(imports.get_by_role("row")).to_have_count(2)
    expect(imports).to_contain_text("epss")

    # The deep link survives a reload.
    page.reload()
    expect(page.locator("#imports").get_by_role("row")).to_have_count(2)


def test_e2e_an_administrator_turns_a_feed_off_and_on(imported: str, page: Page) -> None:
    page.goto("/ui/feeds")
    page.get_by_role("button", name="Turn off FIRST EPSS scores").click()
    expect(page.get_by_role("status").filter(has_text="FIRST EPSS scores is off")).to_be_visible()
    row = page.locator("#feeds").get_by_role("row").filter(has_text="FIRST EPSS scores")
    expect(row.get_by_role("cell").first).to_have_text("Off")
    page.reload()
    expect(row.get_by_role("cell").first).to_have_text("Off")
    page.get_by_role("button", name="Turn on FIRST EPSS scores").click()
    expect(page.get_by_role("status").filter(has_text="FIRST EPSS scores is on.")).to_be_visible()
    expect(row.get_by_role("cell").first).to_have_text("On")
