"""End-to-end UI tests, phase 6 step 4: the search screen (design sections 2.1 and 2.9).

Plan: docs/e2e-ui-test-plan.md. Same harness as tests/test_e2e_ui.py (sign-in off, the demo estate); the
module-scoped fixtures give this file its own database. A person builds the example query of the design with the
controls of the page, without typing JSON; the query stays in the address, so a reload gives the same search.
`ci/e2e` runs this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import re
from urllib.parse import parse_qs, quote, urlparse

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Locator, Page, expect

import test_e2e_ui

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

SENTENCE = (
    "Items of the class Server where Lifecycle is Active and the item hosts at least one item (where the item is "
    "contained in at least one item (where Demo Billing team has the role Owner))."
)


def _team(url: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select id::text from party.party where external_id = 'demo-team-billing'").fetchone()
    assert row is not None
    return str(row[0])


@pytest.fixture(scope="module", autouse=True)
def example_estate(demo_database: str) -> None:
    """The shape of the example in the demo: the Billing team owns the billing application, whose instances run on
    the two database servers; the second server is in maintenance, so only the first one matches."""
    with psycopg.connect(demo_database) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Example of the search screen', gen_random_uuid(), null)")
        conn.execute(
            b"insert into party.ci_contact (ci_id, party_id, role) "
            b"select c.id, p.id, 'owner' from cmdb.ci c, party.party p "
            b"where c.name = 'demo-app-billing' and c.deleted_at is null and p.external_id = 'demo-team-billing'"
        )
        conn.execute(
            b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id) "
            b"select t.id, s.id, g.id from cmdb.rel_type t, cmdb.ci s, cmdb.ci g "
            b"where t.code = 'runs_on' and s.deleted_at is null and g.deleted_at is null and "
            b"((s.name = 'demo-app-billing-prod' and g.name = 'demo-srv-db-01') "
            b"or (s.name = 'demo-app-billing-test' and g.name = 'demo-srv-db-02'))"
        )
        conn.execute(
            b"update cmdb.ci set lifecycle = 'maintenance' where name = 'demo-srv-db-02' and deleted_at is null"
        )


def _query(page: Page) -> object:
    """The query that the address of the page holds."""
    values = parse_qs(urlparse(page.url).query).get("query")
    assert values, f"no query in the address {page.url}"
    return json.loads(values[0])


def _own(block: Locator, name: str) -> Locator:
    """The button of a block itself, not of a block inside it: the last one, after the conditions."""
    return block.get_by_role("button", name=name, exact=True).last


def test_e2e_build_the_example_of_the_design_and_reload_it(page: Page, demo_database: str) -> None:
    team = _team(demo_database)
    page.goto("/ui/")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Search", exact=True).click()
    expect(page).to_have_url(re.compile(r"/ui/search$"))
    expect(page).to_have_title("Search · Cairn")
    expect(page.get_by_role("heading", level=1, name="Search")).to_be_visible()
    expect(page.get_by_text(re.compile(r"Showing 1–\d+ of \d+"))).to_be_visible()  # every item, before any condition

    page.get_by_label("Class", exact=True).select_option(label="Server")
    conditions = page.get_by_role("group", name="Conditions", exact=True)
    # Condition 1: the lifecycle is Active. The value control fits the field: a list of the states.
    _own(conditions, "Add a condition").click()
    first = page.get_by_role("group", name="Condition 1", exact=True)
    expect(first.get_by_label("Field")).to_be_focused()
    first.get_by_label("Field").select_option(label="Lifecycle")
    expect(first.get_by_label("Test")).to_have_value("eq")
    first.get_by_label("Value").select_option(label="Active")
    # Linked item 2: something runs on the server (it "hosts" it) ...
    _own(conditions, "Add a linked item").click()
    hosts = page.get_by_role("group", name="Linked item 2", exact=True)
    hosts.get_by_label("Link", exact=True).select_option(value="runs_on/in")
    expect(hosts.get_by_label("Link", exact=True).locator("option:checked")).to_have_text(re.compile(r"^hosts \("))
    # ... and is contained in an application ...
    _own(hosts, "Add a linked item").click()
    app = page.get_by_role("group", name="Linked item 2.1", exact=True)
    app.get_by_label("Link", exact=True).select_option(value="contains/in")
    # ... whose owner is the Billing team.
    _own(app, "Add a contact").click()
    contact = page.get_by_role("group", name="Contact 2.1.1", exact=True)
    contact.get_by_label("Role").select_option(label="Owner")
    contact.get_by_label("Find a person or a team by name").fill("Billing team")
    contact.get_by_role("radio", name=re.compile(r"Demo Billing team")).check()
    expect(page.locator("#s-sentence")).to_have_text(SENTENCE)

    # The columns of the example, in its order: name, organization, OS family, end of support.
    page.get_by_role("button", name="Choose columns").click()
    for label in ("Class", "Lifecycle", "Criticality"):
        page.get_by_role("button", name=f"Remove the column {label}", exact=True).click()
    page.get_by_label("Add a column").select_option(label="OS family")
    page.get_by_role("button", name="Add", exact=True).click()
    page.get_by_role("button", name="Move OS family up", exact=True).click()
    expect(page.get_by_role("list", name="Columns").get_by_role("listitem")).to_have_count(4)
    # The conditions being built stay while the columns change.
    expect(page.locator("#s-sentence")).to_have_text(SENTENCE)

    page.get_by_role("button", name="Search", exact=True).click()
    results = page.get_by_role("table")
    expect(results.get_by_role("link", name="demo-srv-db-01", exact=True)).to_be_visible()
    expect(page.get_by_text("Showing 1–1 of 1")).to_be_visible()
    headers = results.get_by_role("columnheader")
    expect(headers).to_have_text(["Name", "Organization", "OS family", "End of support status"])
    # Sort by name: a click turns the default order around, a second one sorts up again.
    name = headers.filter(has_text="Name").first
    expect(name).to_have_attribute("aria-sort", "ascending")
    name.get_by_role("button").click()
    expect(name).to_have_attribute("aria-sort", "descending")
    name.get_by_role("button").click()
    expect(name).to_have_attribute("aria-sort", "ascending")

    expected = {
        "v": 1,
        "class": "server",
        "where": {
            "and": [
                {"field": "lifecycle", "op": "eq", "value": "active"},
                {
                    "rel": "runs_on",
                    "direction": "in",
                    "where": {"rel": "contains", "direction": "in", "where": {"contact": "owner", "party": team}},
                },
            ]
        },
        "columns": ["name", "organization", "attr:os_family", "eol_status"],
        "sort": [{"field": "name", "dir": "asc"}],
    }
    expect(page).to_have_url(re.compile(r"[?&]query="))
    assert _query(page) == expected
    address = page.url

    # A reload gives the same search: the form, the sentence, the columns and the results.
    page.reload()
    expect(page).to_have_url(address)
    expect(page.get_by_label("Class", exact=True)).to_have_value("server")
    expect(page.get_by_role("group", name="Condition 1", exact=True).get_by_label("Value")).to_have_value("active")
    expect(page.locator("#s-sentence")).to_have_text(SENTENCE)
    expect(page.get_by_role("table").get_by_role("columnheader")).to_have_text(
        ["Name", "Organization", "OS family", "End of support status"]
    )
    expect(page.get_by_role("table").get_by_role("link", name="demo-srv-db-01", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-srv-db-02", exact=True)).to_have_count(0)
    expect(page.get_by_role("link", name="demo-esx-01", exact=True)).to_have_count(0)
    assert _query(page) == expected


def test_e2e_the_search_screen_shows_errors_where_they_are(page: Page) -> None:
    page.goto("/ui/search")
    conditions = page.get_by_role("group", name="Conditions", exact=True)
    _own(conditions, "Add a condition").click()
    page.get_by_role("button", name="Search", exact=True).click()
    first = page.get_by_role("group", name="Condition 1", exact=True)
    expect(first.get_by_text("Choose a field.")).to_be_visible()
    expect(first.get_by_label("Field")).to_be_focused()
    # A value that the field does not take: the server says so on the line of the condition.
    first.get_by_label("Field").select_option(label="Product model")
    first.get_by_label("Value").fill("DS-740")
    page.get_by_role("button", name="Search", exact=True).click()
    expect(first.locator(".field-error")).to_contain_text("The value must be an id")
    expect(page.get_by_role("alert")).to_contain_text("The search cannot run")
    first.get_by_label("Field").select_option(label="CPU count")
    first.get_by_label("Value").fill("64")
    page.get_by_role("button", name="Search", exact=True).click()
    expect(page.get_by_role("table").get_by_role("link", name="demo-esx-01", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-srv-db-01", exact=True)).to_have_count(0)
    expect(first.locator(".field-error")).to_have_count(0)


def test_e2e_the_search_screen_works_with_the_keyboard(page: Page) -> None:
    page.goto("/ui/search?query=" + json.dumps({"v": 1, "text": "billing"}))
    expect(page.get_by_label("Find in names, attributes and identifiers")).to_have_value("billing")
    expect(page.get_by_role("table").get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()
    page.get_by_label("Class", exact=True).focus()
    page.keyboard.press("Tab")
    expect(page.get_by_label("Find in names, attributes and identifiers")).to_be_focused()
    page.keyboard.press("Tab")
    expect(page.get_by_label("Include retired and disposed items")).to_be_focused()
    page.keyboard.press("Tab")
    expect(page.get_by_role("button", name="Add a condition", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("group", name="Condition 1", exact=True).get_by_label("Field")).to_be_focused()
    page.get_by_label("Find in names, attributes and identifiers").fill("billing-prod")
    page.get_by_role("group", name="Condition 1", exact=True).get_by_role("button", name="Remove").press("Enter")
    expect(page.get_by_role("group", name="Condition 1", exact=True)).to_have_count(0)
    expect(page.get_by_role("button", name="Add a condition", exact=True)).to_be_focused()
    page.get_by_label("Find in names, attributes and identifiers").press("Enter")  # submits the form
    expect(page.get_by_role("table").get_by_role("link", name="demo-app-billing-prod", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-app-billing-test", exact=True)).to_have_count(0)
    assert _query(page) == {"v": 1, "text": "billing-prod"}


def test_e2e_a_caller_who_reads_everything_finds_servers_by_their_linked_items(page: Page) -> None:
    # The same search finds nothing for a user of one unit (tests/test_e2e_search_screen_scope.py).
    hosts_crm = {
        "v": 1,
        "class": "server",
        "where": {"rel": "runs_on", "direction": "in", "where": {"field": "name", "op": "contains", "value": "crm"}},
    }
    page.goto("/ui/search?query=" + json.dumps(hosts_crm, separators=(",", ":")))
    table = page.get_by_role("table")
    expect(table.get_by_role("link", name="demo-esx-01", exact=True)).to_be_visible()
    expect(table.get_by_role("link", name="demo-esx-03", exact=True)).to_be_visible()
    expect(page.get_by_role("group", name="Linked item 1", exact=True).get_by_label("Link", exact=True)).to_have_value(
        "runs_on/in"
    )
    expect(page.locator("#s-sentence")).to_have_text(
        "Items of the class Server where the item hosts at least one item (where Name contains “crm”)."
    )


def test_e2e_the_search_screen_follows_back_and_forward_and_refuses_a_bad_address(page: Page) -> None:
    text = page.get_by_label("Find in names, attributes and identifiers")
    page.goto("/ui/search?query=" + quote(json.dumps({"v": 1, "text": "billing-prod"})))
    expect(page.get_by_role("table").get_by_role("link", name="demo-app-billing-prod", exact=True)).to_be_visible()
    text.fill("demo-esx-01")
    text.press("Enter")
    expect(page.get_by_role("table").get_by_role("link", name="demo-esx-01", exact=True)).to_be_visible()
    page.go_back()
    expect(text).to_have_value("billing-prod")
    expect(page.get_by_role("table").get_by_role("link", name="demo-app-billing-prod", exact=True)).to_be_visible()
    page.go_forward()
    expect(text).to_have_value("demo-esx-01")
    expect(page.locator("#s-sentence")).to_contain_text("demo-esx-01")
    expect(page.get_by_role("table").get_by_role("link", name="demo-esx-01", exact=True)).to_be_visible()

    # An address of the wrong shape, or with a script in it: a plain message, nothing runs, and the page still works.
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda d: (errors.append(d.message), d.dismiss()))
    page.goto("/ui/search?query=" + quote('{"v":1,"where":{"and":[null]}}'))
    expect(page.get_by_role("alert")).to_contain_text("The search in the address of the page is not valid.")
    expect(page.get_by_role("table")).to_have_count(0)
    script = '<img src=x onerror="alert(1)">'
    page.goto("/ui/search?query=" + quote(json.dumps({"v": 1, "text": script})))
    expect(text).to_have_value(script)
    expect(page.get_by_text("No items match.")).to_be_visible()
    expect(page.locator("img")).to_have_count(0)
    page.go_back()
    expect(page.get_by_role("alert")).to_contain_text("The search in the address of the page is not valid.")
    page.go_back()
    expect(text).to_have_value("demo-esx-01")
    expect(page.get_by_role("table").get_by_role("link", name="demo-esx-01", exact=True)).to_be_visible()
    assert errors == []
