"""End-to-end UI tests of the impact of an item, list first (UX plan step U13).

On the tab Relations, the impact opens on two questions: "What breaks if this stops?" (`?view=impact`) and "What
does this need?" (`?view=dependencies`). The answer is a list by class, the business services first, with
criticality and owners; the graph only behind "Show the graph". The Overview says the impact in one sentence with
numbers and links to the list. "Export the owners of the impacted items" downloads a CSV file for the mail before a
maintenance. With reading by organization checked, an item of another unit stays masked: counted, never named, and
its owner is not in the file.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in) on the demo estate: demo-db-billing
(Demo Finance) is needed by demo-app-billing-prod, of demo-app-billing (owner: a person of Demo Finance), which the
business service demo-svc-invoicing needs; demo-app-portal-prod (Demo Commerce) needs demo-app-billing-prod too.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import csv
import io
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, Response, expect

import test_e2e_sign_in
from test_e2e_sign_in import USERS, User, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

TABS = "Views of this item"
ULA = {"ula": User("sub-ula", "ula", "Ula Unit", ("product-owner",))}


def _one(url: str, sql: bytes, *params: object) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql, params).fetchone()
    assert row is not None
    return str(row[0])


def _id(url: str, name: str) -> str:
    return _one(url, b"select id from cmdb.ci where name = %s and deleted_at is null", name)


def _person(url: str, external_id: str) -> str:
    return _one(url, b"select name from party.party where external_id = %s", external_id)


def _current(page: Page, label: str) -> None:
    expect(page.get_by_role("navigation", name=TABS).locator('[aria-current="page"]')).to_have_text(
        re.compile(rf"^\s*{label}")
    )


def _walk(response: Response, key: str) -> tuple[list[dict[str, object]], int]:
    body = response.json()
    assert isinstance(body, dict), body
    rows = body[key]
    assert isinstance(rows, list)
    return rows, int(body.get("hidden", 0))


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _counts(rows: list[dict[str, object]], hidden: int) -> str:
    """The numbers of the old section (its rows and its hidden count), in the words of the new one."""
    other = "1 hidden item of another organization" if hidden == 1 else f"{hidden} hidden items of other organizations"
    if not rows and hidden:  # changed in the review of U13: only hidden items
        return f"no item you may see, and {other}"
    services = sum(1 for r in rows if r["class"] == "business_service")
    text = (
        f"{_plural(services, 'business service', 'business services') if services else 'no business service'}, "
        f"{_plural(len(rows), 'item', 'items')} in all"
    )
    if hidden:
        text += f", and {other}"
    return text


def _open_with(page: Page, address: str, what: str, name: str) -> tuple[list[dict[str, object]], int]:
    """Open `address` and return the answer of the API call `what` (impact or dependencies) the page made."""
    with page.expect_response(re.compile(rf"/cis/[0-9a-f-]+/{what}(\?|$)")) as info:
        page.goto(address)
    expect(page.get_by_role("heading", level=1, name=name)).to_be_visible()
    return _walk(info.value, "impacted" if what == "impact" else "dependencies")


def _group_total(page: Page) -> int:
    expect(page.locator("#impact .impact-group h3").first).to_be_visible()
    total = 0
    for heading in page.locator("#impact .impact-group h3").all_text_contents():
        match = re.search(r"\((\d+)\)$", heading.strip())
        assert match, heading
        total += int(match.group(1))
    return total


def _owners_file(page: Page, tmp_path: Path, button: str) -> list[list[str]]:
    with page.expect_download() as info:
        page.get_by_role("button", name=button).click()
    download = info.value
    assert download.suggested_filename.endswith(".csv"), download.suggested_filename
    saved = tmp_path / download.suggested_filename
    download.save_as(saved)
    raw = saved.read_bytes()
    # Changed in the review of U13: the file starts with the byte order mark, as the export of the server.
    assert raw.startswith(b"\xef\xbb\xbf"), raw[:10]
    return list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))


def test_e2e_the_overview_says_the_impact_in_numbers_and_links_to_the_list(
    page: Page, base_url: str, demo_database: str
) -> None:
    sign_in_as(page, base_url, "ana")
    db = _id(demo_database, "demo-db-billing")
    # The Overview reads only counts: compare them with the full list of the tab Relations.
    rows, hidden = _open_with(page, f"/ui/cis/{db}?view=impact", "impact", "demo-db-billing")
    page.goto(f"/ui/cis/{db}")
    assert rows, "demo-db-billing impacts items in the demo estate"
    _current(page, "Overview")
    line = page.locator("#impact-line")
    expect(line).to_contain_text(f"If this item stops: {_counts(rows, hidden)}.")

    line.get_by_role("link", name="See the impact").click()
    expect(page).to_have_url(re.compile(r"[?&]tab=relations"))
    expect(page).to_have_url(re.compile(r"[?&]view=impact"))
    _current(page, "Relations")
    views = page.get_by_role("navigation", name="Impact and dependencies")
    expect(views.locator("[aria-current]")).to_have_text("What breaks if this stops?")
    # The numbers equal those of the API, as in the old section: the rows, and the hidden items counted.
    expect(page.locator("#impact-counts")).to_have_text(f"If this item stops: {_counts(rows, hidden)}.")
    assert _group_total(page) == len(rows)
    # The business services first, with criticality and owner columns.
    expect(page.locator("#impact .impact-group h3").first).to_have_text(re.compile(r"^Business service \(\d+\)$"))
    services = page.get_by_role("table", name="Business service: impacted if this item fails")
    expect(services.get_by_role("link", name="demo-svc-invoicing", exact=True)).to_be_visible()
    expect(services.get_by_role("columnheader", name="Criticality")).to_be_visible()
    expect(services.get_by_role("row", name=re.compile(r"demo-svc-invoicing\s+Critical"))).to_be_visible()

    # The other question: what this item needs.
    with page.expect_response(re.compile(r"/cis/[0-9a-f-]+/dependencies(\?|$)")) as info:
        views.get_by_role("link", name="What does this need?").click()
    needed, needed_hidden = _walk(info.value, "dependencies")
    expect(page).to_have_url(re.compile(r"[?&]view=dependencies"))
    expect(views.locator("[aria-current]")).to_have_text("What does this need?")
    _current(page, "Relations")
    expect(page.locator("#impact-counts")).to_have_text(f"This item needs: {_counts(needed, needed_hidden)}.")
    assert _group_total(page) == len(needed)


def test_e2e_old_links_open_the_right_question(page: Page, base_url: str, demo_database: str) -> None:
    sign_in_as(page, base_url, "ana")
    db = _id(demo_database, "demo-db-billing")
    views = page.get_by_role("navigation", name="Impact and dependencies")
    for address, question in (
        (f"/ui/cis/{db}?view=impact", "What breaks if this stops?"),
        (f"/ui/cis/{db}?view=dependencies", "What does this need?"),
        (f"/ui/cis/{db}#impact", "What breaks if this stops?"),
    ):
        page.goto(address)
        _current(page, "Relations")
        expect(views.locator("[aria-current]")).to_have_text(question)
        expect(page.locator("#impact-counts")).to_be_visible()


def test_e2e_the_graph_shows_only_on_demand(page: Page, base_url: str, demo_database: str) -> None:
    sign_in_as(page, base_url, "ana")
    db = _id(demo_database, "demo-db-billing")
    page.goto(f"/ui/cis/{db}?tab=relations")
    expect(page.locator("#impact-counts")).to_be_visible()
    graph = page.get_by_role("group", name="Impact of demo-db-billing, as a graph")
    expect(graph).to_have_count(0)
    page.get_by_role("button", name="Show the graph").click()
    expect(graph).to_be_visible()
    expect(graph.get_by_role("link", name="demo-app-billing-prod", exact=True)).to_be_visible()
    page.get_by_role("button", name="Hide the graph").click()
    expect(graph).to_have_count(0)


def test_e2e_export_the_owners_of_the_impacted_items(
    page: Page, base_url: str, demo_database: str, tmp_path: Path
) -> None:
    sign_in_as(page, base_url, "ana")
    url = demo_database
    db = _id(url, "demo-db-billing")
    rows, _ = _open_with(page, f"/ui/cis/{db}?tab=relations", "impact", "demo-db-billing")
    cleo = _person(url, "demo-person-cleo.placeholder")
    table = page.get_by_role("table", name="Application: impacted if this item fails")
    expect(table.get_by_role("row", name=re.compile(rf"demo-app-billing\s+High\s+{re.escape(cleo)}"))).to_be_visible()
    lines = _owners_file(page, tmp_path, "Export the owners of the impacted items")
    assert lines[0] == ["Owner", "Owner kind", "Item", "Class", "Criticality", "Depth"]
    assert [cleo, "Person", "demo-app-billing", "Application", "High"] == lines[1:][
        [r[2] for r in lines[1:]].index("demo-app-billing")
    ][:5]
    # Every item of the list has a line; an item with no owner has one with an empty owner.
    assert {r[2] for r in lines[1:]} == {str(r["name"]) for r in rows}


@pytest.fixture
def isolated(demo_database: str) -> Iterator[None]:
    """Ula, a product owner of Demo Finance, and reading by organization checked; turned off again after the test."""
    USERS.update(ULA)
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e setup', 'read isolation of the impact test')")
        conn.execute(
            b"insert into party.party (kind, name, keycloak_subject, parent_id) "
            b"select 'person', 'Ula Unit', 'sub-ula', o.id from party.party o where o.external_id = 'demo-org-finance' "
            b"and not exists (select 1 from party.party where keycloak_subject = 'sub-ula')"
        )
        conn.execute(
            b"insert into rights.org_grant (party_id, org_id, level) "
            b"select p.id, o.id, 'write' from party.party p, party.party o "
            b"where p.keycloak_subject = 'sub-ula' and o.external_id = 'demo-org-finance' "
            b"and not exists (select 1 from rights.org_grant g where g.party_id = p.id and g.org_id = o.id)"
        )
        conn.execute(b"select rights.set_write_scope_checked(true)")
        conn.execute(b"select rights.set_read_scope_checked(true)")
    try:
        yield
    finally:
        with psycopg.connect(demo_database) as conn:
            conn.execute(b"select cmdb.begin_change('e2e teardown', 'read isolation of the impact test')")
            conn.execute(b"select rights.set_read_scope_checked(false)")
            conn.execute(b"select rights.set_write_scope_checked(false)")
        for name in ULA:
            USERS.pop(name, None)


@pytest.mark.usefixtures("isolated")
def test_e2e_an_item_of_another_unit_stays_masked(
    page: Page, base_url: str, demo_database: str, tmp_path: Path
) -> None:
    url = demo_database
    db = _id(url, "demo-db-billing")
    finn = _person(url, "demo-person-finn.mockup")  # the owner of demo-app-portal, of Demo Commerce
    sign_in_as(page, base_url, "ula")
    # The Overview reads only counts: compare them with the full list of the tab Relations.
    rows, hidden = _open_with(page, f"/ui/cis/{db}?view=impact", "impact", "demo-db-billing")
    page.goto(f"/ui/cis/{db}")
    assert hidden > 0, "the items of Demo Commerce are counted, not listed"
    assert not any("portal" in str(r["name"]) for r in rows)
    expect(page.locator("#impact-line")).to_contain_text(f"If this item stops: {_counts(rows, hidden)}.")

    page.locator("#impact-line").get_by_role("link", name="See the impact").click()
    section = page.locator("#impact")
    expect(page.locator("#impact-counts")).to_contain_text("hidden item")
    expect(section).not_to_contain_text("portal")
    expect(section).not_to_contain_text(finn)
    lines = _owners_file(page, tmp_path, "Export the owners of the impacted items")
    text = "\n".join(",".join(r) for r in lines)
    assert "portal" not in text and finn not in text, text
    assert "demo-app-billing" in text
