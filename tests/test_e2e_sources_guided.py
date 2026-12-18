"""End-to-end UI tests of UX plan step U16: "Add a source" through its steps, the source form in groups, one Import.

Same harness as tests/test_e2e_ui.py (sign-in off, so the user is an administrator); the module-scoped fixtures give
this file its own database. The tests run in order: an administrator adds a connector source through the four steps
(Source, Mapping, Test run, Schedule) on the demo estate, with a demo connector registered in this process (the worker
runs inside the test: the e2e server has none); then the folded groups of its form show their defaults and open when
they hold another value; then both imports open from the one entry "Import", and the old addresses still work.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import re
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_ui
from cairn.recon import collect
from cairn.recon.sdk import Config, Record
from test_recon_match import process

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

CODE = "e2e-guided"


class DemoConnector:
    """A demo vCenter: three VMs, as the built-in connector would send them, with no system to reach."""

    name = "vcenter"
    record_types = ("host",)
    mapping = ({"record_type": "host", "target": "identity", "may_create": True},)

    def collect(self, config: Config) -> Iterator[Record]:
        for n in range(3):
            payload = {"class": "server", "name": f"e2e-guided-{n}", "lifecycle": "active",
                       "identifiers": {"serial_number": f"E2E-GUIDED-{n}"}}  # fmt: skip
            yield Record("host", f"g{n}", payload)


@pytest.fixture(scope="module", autouse=True)
def demo_connector() -> Iterator[None]:
    collect.register_connector("vcenter", DemoConnector)
    try:
        yield
    finally:
        collect.unregister_connector("vcenter")


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


def _work(url: str) -> None:
    # The browser's event loop runs in this thread: the worker gets its own.
    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(asyncio.run, process(url)).result() >= 1


def test_e2e_an_administrator_adds_a_source_through_the_steps(page: Page, demo_database: str) -> None:
    org = str(_scalar(demo_database, "select id from party.party where kind = 'organization' and name = 'Demo IT'"))
    page.goto("/ui/sources")
    expect(page.get_by_role("heading", level=1, name="Sources")).to_be_visible()
    page.get_by_role("link", name="Add a source").click()

    # Step 1: the source. The groups are folded, with their defaults.
    expect(page.get_by_role("heading", level=1, name="New source")).to_be_visible()
    steps = page.get_by_role("list", name="Steps")
    expect(steps.locator("[aria-current=step]")).to_contain_text("Source")
    form = page.get_by_role("form", name="Source")
    expect(form.locator("#fold-stop")).not_to_have_attribute("open", "")
    expect(form.locator("#fold-stop summary")).to_contain_text("Defaults: wait above 10% missing")
    expect(form.get_by_label("Missing records above (%)")).to_be_hidden()
    form.get_by_label("Code").fill(CODE)
    form.get_by_label("Kind").select_option("connector")
    form.get_by_label("Name", exact=True).fill("E2E guided vCenter")
    form.get_by_label("Connector").select_option("vcenter")
    form.get_by_label("Owner organization").select_option(org)
    form.get_by_label("Settings").fill('{"url": "https://vcenter.e2e.test"}')
    # The worker runs a connector as the client of its source: it needs a client subject, in "Roles of its runs".
    form.locator("#fold-roles summary").click()
    form.get_by_label("Client subject").fill("sub-e2e-guided")
    form.get_by_label("Reason").fill("e2e: guided add")
    form.get_by_role("button", name="Add the source").click()

    # Step 2: the mapping page of before, with the steps and "Next".
    expect(page.get_by_role("heading", level=1, name="Mapping of E2E guided vCenter")).to_be_visible()
    expect(page).to_have_url(re.compile(rf"/sources/{CODE}/mapping\?guide=1$"))
    expect(page.get_by_role("list", name="Steps").locator("[aria-current=step]")).to_contain_text("Mapping")
    mapping = page.get_by_role("form", name="Mapping")
    mapping.get_by_role("button", name="Add a field").click()
    mapping.get_by_label("Record type, row 1").fill("host")
    mapping.get_by_label("Field of the item, row 1").fill("identity")
    mapping.get_by_label("Creates items, row 1").check()
    mapping.get_by_label("Reason").fill("e2e: map the hosts")
    mapping.get_by_role("button", name="Save the mapping").click()
    expect(mapping.get_by_role("status")).to_contain_text("The mapping is saved")
    expect(page.get_by_role("link", name="Next: Test run")).to_be_visible()

    # A person who leaves here finds the next steps again on the page of the source.
    page.goto(f"/ui/sources/{CODE}")
    expect(page.get_by_role("heading", level=1, name="E2E guided vCenter", exact=True)).to_be_visible()
    expect(page.locator("#source-schedule")).to_contain_text("None.")
    page.get_by_role("link", name="Test run", exact=True).click()

    # Step 3: the test run. The schedule is added turned off, and run once.
    expect(page.get_by_role("heading", level=1, name="Test run of E2E guided vCenter")).to_be_visible()
    expect(page.get_by_text("No run yet.")).to_be_visible()
    page.get_by_role("button", name="Start the test run").click()
    expect(page.get_by_role("status")).to_contain_text("in the queue of jobs")
    name = "recon_collect_" + CODE.replace("-", "_")
    assert _scalar(demo_database, "select enabled from jobs.job_schedule where name = %s", name) is False
    _work(demo_database)
    page.get_by_role("button", name="Check again").click()
    state = page.locator("#test-run-state")
    expect(state).to_contain_text("Waiting for approval")
    expect(state).to_contain_text("3 to create")
    assert _scalar(demo_database, "select count(*) from cmdb.ci where name like 'e2e-guided-%%'") == 0
    page.get_by_role("button", name="Show the plan of the run of E2E guided vCenter").click()
    page.get_by_role("button", name=re.compile(r"^Approve run \d+$")).click()
    expect(page.get_by_role("status")).to_contain_text("is approved")
    _work(demo_database)
    page.get_by_role("button", name="Check again").click()
    expect(state).to_contain_text("Done")
    assert _scalar(demo_database, "select count(*) from cmdb.ci where name like 'e2e-guided-%%'") == 3
    expect(page.get_by_role("link", name="Next: Schedule")).to_be_visible()

    # The person leaves after the test run, and comes back from the page of the source: the schedule is off, and
    # the run is done, so the link to the test run is gone.
    page.get_by_role("link", name="Back to the source").click()
    expect(page.get_by_role("heading", level=1, name="E2E guided vCenter", exact=True)).to_be_visible()
    expect(page.locator("#source-schedule")).to_contain_text("Off.")
    expect(page.get_by_role("link", name="Test run", exact=True)).to_have_count(0)
    page.locator("#source-schedule").get_by_role("link", name="Set the schedule").click()

    # Step 4: the schedule, turned on.
    expect(page.get_by_role("heading", level=1, name="Schedule of E2E guided vCenter")).to_be_visible()
    schedule = page.get_by_role("form", name="Schedule")
    expect(schedule.get_by_label("Schedule")).to_have_value("0 2 * * *")
    schedule.get_by_label("Schedule").fill("0 3 * * *")
    schedule.get_by_role("button", name="Save the schedule and turn it on").click()
    expect(page.get_by_role("status")).to_contain_text("The schedule is saved and on")
    expect(page.locator(".c-steps__step--done")).to_have_count(4)
    with psycopg.connect(demo_database) as conn:
        row = conn.execute(b"select enabled, cron from jobs.job_schedule where name = %s", (name,)).fetchone()
    assert row == (True, "0 3 * * *")

    # The list shows its last run, its state and its next run.
    page.get_by_role("link", name="Done: open the source").click()
    expect(page.get_by_role("heading", level=1, name="E2E guided vCenter", exact=True)).to_be_visible()
    expect(page.locator("#source-schedule")).to_contain_text("0 3 * * * (cron, UTC), on.")
    page.get_by_role("link", name="All sources").click()
    row = page.locator("tbody tr", has=page.get_by_role("link", name="E2E guided vCenter"))
    expect(row).to_contain_text("Done")
    expect(row).to_contain_text("0 3 * * * (cron)")


def test_e2e_the_folded_groups_show_their_defaults_and_open_when_they_hold_a_value(
    page: Page, demo_database: str
) -> None:
    page.goto(f"/ui/sources/{CODE}/edit")
    expect(page.get_by_role("heading", level=1, name="Edit E2E guided vCenter")).to_be_visible()
    form = page.get_by_role("form", name="Source")
    for fold in ("#fold-stop", "#fold-missing"):
        expect(form.locator(fold)).not_to_have_attribute("open", "")
        expect(form.locator(f"{fold} summary")).to_contain_text("Defaults:")
    # "Roles of its runs" holds a client subject: it is open, and says it changed.
    expect(form.locator("#fold-roles")).to_have_attribute("open", "")
    expect(form.locator("#fold-roles summary")).to_contain_text("Changed.")
    # The schedule is in the basic part of the form.
    expect(form.get_by_label("Schedule")).to_have_value("0 3 * * *")
    form.locator("#fold-stop summary").click()
    form.get_by_label("Items to update above (%)").fill("25")
    form.get_by_label("Reason").fill("e2e: a stop on updates")
    form.get_by_role("button", name="Save").click()
    expect(page.get_by_role("heading", level=1, name="E2E guided vCenter", exact=True)).to_be_visible()
    assert _scalar(demo_database, "select stop_update_pct from recon.source where code = %s", CODE) == 25

    page.goto(f"/ui/sources/{CODE}/edit")
    expect(page.get_by_role("heading", level=1, name="Edit E2E guided vCenter")).to_be_visible()
    expect(form.locator("#fold-stop")).to_have_attribute("open", "")
    expect(form.locator("#fold-stop summary")).to_contain_text("Changed.")
    expect(form.get_by_label("Items to update above (%)")).to_have_value("25")
    expect(form.locator("#fold-missing")).not_to_have_attribute("open", "")


def test_e2e_both_imports_open_from_the_one_entry(page: Page) -> None:
    page.goto("/ui/")
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Import", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Import", exact=True)).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="What do you have?")).to_be_visible()
    page.get_by_role("link", name="A file with our column names").click()
    expect(page.get_by_role("heading", level=1, name="Import from a CSV file")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/ui/import$"))
    # The link of the navigation stays current on the import itself.
    nav_link = page.get_by_role("navigation", name="Main").get_by_role("link", name="Import", exact=True)
    expect(nav_link).to_have_attribute("aria-current", "page")
    csv = "class,name\nvirtual_machine,e2e-one-entry-vm\n"
    page.get_by_label("File").set_input_files({"name": "items.csv", "mimeType": "text/csv", "buffer": csv.encode()})
    page.get_by_role("button", name="Check the file").click()
    expect(page.get_by_role("status")).to_contain_text("1 rows: 1 new")

    # The other import, from "More" of the item list.
    page.goto("/ui/")
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    page.get_by_role("button", name="More", exact=True).click()
    page.get_by_role("menuitem", name="Import", exact=True).click()
    expect(page.get_by_role("heading", level=2, name="What do you have?")).to_be_visible()
    page.get_by_role("link", name="A file with other columns").click()
    expect(page.get_by_role("heading", level=1, name="Import a CSV file with a column mapping")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/ui/import/file$"))

    # The old addresses still open the two imports.
    page.goto("/ui/import")
    expect(page.get_by_role("heading", level=1, name="Import from a CSV file")).to_be_visible()
    page.goto("/ui/import/file")
    expect(page.get_by_role("heading", level=1, name="Import a CSV file with a column mapping")).to_be_visible()
