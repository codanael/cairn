"""End-to-end UI tests, phase 6 step 8: the data quality screens (design section 3.3, ADR 0058).

Plan: docs/e2e-ui-test-plan.md. The harness of tests/test_e2e_sign_in.py (the app in oidc mode, a stub issuer on a
second origin), as tests/test_e2e_tenancy_rls.py uses it, with two more users: `ada`, an administrator, and `ula`, a
product owner of the unit Demo Finance, with reading by organization turned on. The seeded rules run once on the demo
estate (the job of the worker, run in the test). `ci/e2e` runs this file.

- An administrator opens "Data quality", opens a rule, edits it with the condition builder (a condition on the items
  checked, "wrong when it matches"), sees the live count, saves, runs the rules now; after the run, the page lists the
  items in error, and the item page shows its rule.
- The export of the error list downloads a file, and the log of API calls keeps it.
- A unit user sees only the items in error of their unit on every screen and in the export.
- A broken rule says why in plain words, on the list and on its page.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import csv
import io
import re
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_sign_in
from test_e2e_sign_in import USERS, User, sign_in_as
from test_quality_rules import process

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

NEW_USERS = {
    "ada": User("sub-ada", "ada", "Ada Admin", ("admin",)),
    "ula": User("sub-ula", "ula", "Ula Unit", ("product-owner",)),
}
RULE = "application-without-owner"
RULE_NAME = "Active application with no owner"


@pytest.fixture(scope="module", autouse=True)
def isolated(demo_database: str) -> Iterator[None]:
    """Ula's person and grant, both checks turned on, and a first run of the seeded rules."""
    USERS.update(NEW_USERS)
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e setup', 'data quality screens')")
        conn.execute(
            b"insert into party.party (kind, name, keycloak_subject, parent_id) "
            b"select 'person', 'Ula Unit', 'sub-ula', o.id from party.party o where o.external_id = 'demo-org-finance'"
        )
        conn.execute(
            b"insert into rights.org_grant (party_id, org_id, level) "
            b"select p.id, o.id, 'write' from party.party p, party.party o "
            b"where p.keycloak_subject = 'sub-ula' and o.external_id = 'demo-org-finance'"
        )
        conn.execute(b"select rights.set_write_scope_checked(true)")
        conn.execute(b"select rights.set_read_scope_checked(true)")
        conn.execute(b"insert into jobs.job (kind, payload, created_by) values ('reporting.quality_run', '{}', 'e2e')")
    _run_worker(demo_database)
    try:
        yield
    finally:
        for name in NEW_USERS:
            USERS.pop(name, None)


def _run_worker(url: str) -> int:
    """Run the queued jobs as the worker does, in a thread of its own (the browser keeps an event loop in this one)."""
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(asyncio.run, process(url)).result()


def _findings(url: str, as_ula: bool = False) -> list[tuple[str, str]]:
    """(name, id) of the items in error of the rule, by name: as the owner (every unit), or as ula would read them."""
    with psycopg.connect(url) as conn:
        if as_ula:
            conn.execute(b"select cmdb.begin_change('ula', null, null, null, 'api', 'sub-ula', array['product-owner'])")
        rows = conn.execute(
            b"select c.name, c.id::text from reporting.quality_finding f "
            b"join reporting.quality_rule r on r.id = f.rule_id join cmdb.ci c on c.id = f.ci_id "
            b"where r.code = %s and c.deleted_at is null order by lower(c.name), c.name, c.id",
            (RULE,),
        ).fetchall()
    return [(str(n), str(i)) for n, i in rows]


def _organization_of(url: str, ci_id: str) -> str:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            b"select o.external_id from cmdb.ci c join party.party o on o.id = c.org_id where c.id = %s", (ci_id,)
        ).fetchone()
    assert row is not None
    return str(row[0])


def _csv(path: Path) -> list[list[str]]:
    return list(csv.reader(io.StringIO(path.read_bytes().decode("utf-8")[1:], newline="")))


def test_e2e_an_administrator_edits_a_rule_with_the_condition_builder_runs_it_and_exports_its_errors(
    page: Page, base_url: str, demo_database: str, tmp_path: Path
) -> None:
    sign_in_as(page, base_url, "ada")
    expect(page.get_by_role("banner")).to_contain_text("Ada Admin")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Data quality").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Data quality")
    rules = page.get_by_role("table").first
    expect(rules.get_by_role("columnheader", name="Items checked")).to_be_visible()
    rules.get_by_role("link", name=RULE_NAME).click()
    expect(page.get_by_role("heading", level=1)).to_have_text(RULE_NAME)
    expect(page.get_by_text("The item does not match: someone has the role Owner.")).to_be_visible()

    # Edit: the items checked get a condition on the name; an item is wrong when it HAS an owner.
    page.get_by_role("link", name="Edit the rule").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Edit the data quality rule")
    scope = page.get_by_role("group", name="Conditions on the items checked")
    scope.get_by_role("button", name="Add a condition").click()
    field = scope.get_by_label("Field").last
    expect(field).to_be_focused()  # the keyboard goes on with the new condition
    field.select_option(label="Name")
    scope.get_by_label("Test").last.select_option(label="contains")
    scope.get_by_label("Value").last.fill("demo-app")
    page.get_by_role("radio", name="The item matches the conditions below").check()
    expect(page.locator("#q-test-words")).to_have_text("An item is wrong when it matches: someone has the role Owner.")
    expect(page.locator("#q-scope-words")).to_contain_text("Name contains “demo-app”")
    expect(page.locator("#q-count")).to_have_text(re.compile(r"^\d+ of \d+ items? would be errors\."))
    page.get_by_role("button", name="Save").click()
    expect(page).to_have_url(re.compile(rf"/ui/quality/rules/{RULE}$"))
    expect(page.get_by_text("The item matches: someone has the role Owner.")).to_be_visible()

    # Run now: the run is a job of the worker; it runs here, then the page shows its list.
    page.get_by_role("button", name="Run the rules now").click()
    expect(page.get_by_role("status")).to_contain_text("The rules run in a moment")
    assert _run_worker(demo_database) >= 1
    found = _findings(demo_database)
    assert found, "the edited rule finds the demo applications that have an owner"
    assert all("demo-app" in name for name, _ in found)
    page.reload()
    counts = re.compile(rf"^{len(found)} of \d+ items? checked (is|are) wrong\.$")
    expect(page.locator("#rule-counts")).to_have_text(counts)
    expect(page.locator("#rule-items tbody th")).to_have_text([name for name, _ in found])

    # The export: the file of the list, and the log of API calls keeps who exported it.
    with page.expect_download() as info:
        page.get_by_role("form", name="Export the items in error").get_by_role("button", name="Download").click()
    download = info.value
    assert re.fullmatch(rf"cairn-quality-{RULE}-\d{{4}}-\d{{2}}-\d{{2}}\.csv", download.suggested_filename)
    saved = tmp_path / download.suggested_filename
    download.save_as(saved)
    rows = _csv(saved)
    assert rows[0] == ["name", "class", "organization", "lifecycle", "since", "id"]
    assert [r[0] for r in rows[1:]] == [name for name, _ in found]
    logged = None
    for _ in range(50):
        with psycopg.connect(demo_database) as conn:
            logged = conn.execute(
                b"select actor, status, path_params from audit.api_call "
                b"where method = 'GET' and route = '/quality-rules/{code}/export' order by at desc limit 1"
            ).fetchone()
        if logged:
            break
        time.sleep(0.2)
    assert logged == ("ada", 200, {"code": RULE}), logged

    # The item page shows the rule its item breaks, with a link back to the rule.
    page.goto(f"/ui/cis/{found[0][1]}?tab=all")  # changed for UX plan U11: the tab "All sections"
    section = page.get_by_role("region", name="Data quality")
    expect(section.get_by_role("link", name=RULE_NAME)).to_be_visible()
    section.get_by_role("link", name=RULE_NAME).click()
    expect(page.get_by_role("heading", level=1)).to_have_text(RULE_NAME)


def test_e2e_a_unit_user_sees_only_the_errors_of_their_unit(
    page: Page, base_url: str, demo_database: str, tmp_path: Path
) -> None:
    every = _findings(demo_database)
    mine = _findings(demo_database, as_ula=True)
    others = [name for name, i in every if (name, i) not in mine]
    assert mine and others, "the rule edited by the first test finds items of her unit and of another one"
    # The ground truth: ula reads the items of her unit (or shared ones); the rule finds items of other units too.
    assert all(_organization_of(demo_database, i) in ("demo-org-finance", "demo-org-infra") for _, i in mine), mine
    assert all(_organization_of(demo_database, i) not in ("demo-org-finance",) for name, i in every if name in others)
    sign_in_as(page, base_url, "ula")
    expect(page.get_by_role("banner")).to_contain_text("Ula Unit")
    page.goto("/ui/quality")
    expect(page.get_by_role("heading", level=1)).to_have_text("Data quality")
    expect(page.get_by_role("link", name="New rule")).to_have_count(0)  # not an administrator
    expect(page.get_by_role("button", name="Run the rules now")).to_have_count(0)
    row = page.get_by_role("row").filter(has=page.get_by_role("link", name=RULE_NAME))
    expect(row.get_by_role("cell").nth(1)).to_have_text(str(len(mine)))  # the errors of the unit only
    for other in ("Demo Commerce", "Demo Health"):
        expect(page.get_by_role("table").last).not_to_contain_text(other)

    page.goto(f"/ui/quality/rules/{RULE}")
    expect(page.get_by_role("heading", level=1)).to_have_text(RULE_NAME)
    expect(page.get_by_role("link", name="Edit the rule")).to_have_count(0)
    expect(page.locator("#rule-items tbody th")).to_have_text([name for name, _ in mine])
    for name in others:
        expect(page.get_by_text(name, exact=True)).to_have_count(0)
    with page.expect_download() as info:
        page.get_by_role("form", name="Export the items in error").get_by_role("button", name="Download").click()
    saved = tmp_path / info.value.suggested_filename
    info.value.save_as(saved)
    assert [r[0] for r in _csv(saved)[1:]] == [name for name, _ in mine]

    # The item page of an item of another unit is not found; the editor sends her back to the list.
    hidden = [i for name, i in every if name in others]
    page.goto(f"/ui/cis/{hidden[0]}")
    expect(page.get_by_text("This configuration item was not found.")).to_be_visible()
    page.goto(f"/ui/quality/rules/{RULE}/edit")
    expect(page).to_have_url(re.compile(r"/ui/quality$"))


def test_e2e_a_broken_rule_says_why_in_plain_words(page: Page, base_url: str, demo_database: str) -> None:
    # As the run marks it (the owner, no caller, no change set): the test names a field the model no longer has.
    with psycopg.connect(demo_database) as conn:
        conn.execute(
            b"update reporting.quality_rule set state = 'broken', "
            b"problem = 'the test: where.field: there is no field attr:gone' where code = 'server-without-location'"
        )
    sign_in_as(page, base_url, "ada")
    expect(page.get_by_role("banner")).to_contain_text("Ada Admin")
    page.goto("/ui/quality")
    row = page.get_by_role("row").filter(has=page.get_by_role("link", name="Active server with no location"))
    expect(row).to_contain_text("Cannot run: The test: there is no field attr:gone.")
    row.get_by_role("link", name="Active server with no location").click()
    expect(page.get_by_role("alert")).to_have_text(
        "This rule cannot run: The test: there is no field attr:gone. The list below is from an earlier run."
    )
