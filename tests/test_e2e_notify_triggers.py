"""End-to-end UI tests of the page "Triggers" (phase 7 step 6, ADR 0072).

A webhook exists (written in SQL on the demo database). An administrator opens "Triggers" from the Administration
area and adds a trigger for new applications whose criticality is high, with the condition builder of the search
screen. Two applications are added in SQL (one high, one low) and one pass of the collector (`notify.collect`, what
the job notify.pump runs) matches them: only the high one is delivered. A trigger whose condition no longer fits the
model shows "Needs a fix" with the reason. A product owner has no link to the page.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). Names start with `e2e-nt-`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

from collections.abc import Iterator

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_sign_in
from test_e2e_sign_in import USERS, User, sign_in_as

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer
base_url = test_e2e_sign_in.base_url

pytestmark = pytest.mark.xdist_group("e2e_notify_triggers")

HOOK = "e2e-nt-hook"
TRIGGER = "e2e-nt-high"


@pytest.fixture(scope="module", autouse=True)
def administrator() -> Iterator[None]:
    """`nt-ada`, an administrator, for the stub issuer of this module only."""
    USERS["nt-ada"] = User("sub-nt-ada", "nt-ada", "Ada Admin", ("admin",))
    try:
        yield
    finally:
        del USERS["nt-ada"]


@pytest.fixture(scope="module")
def webhook(demo_database: str) -> str:
    """The webhook e2e-nt-hook; every change set of the demo estate already read."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select notify.collect(100000)")
        conn.execute(b"select cmdb.begin_change('e2e-setup', 'A webhook for an e2e test')")
        conn.execute(
            b"insert into notify.webhook (code, name, url, secret_name, created_by, updated_by) "
            b"values (%s, 'E2E receiver', 'https://hooks.example/e2e-nt', 'e2e-nt-secret', '', '')",
            (HOOK,),
        )
        conn.execute(b"update cmdb.change_set set events_pending = false where id = cmdb.current_change_set()")
    return HOOK


def _apps(url: str) -> list[str]:
    """Two applications, one of high criticality, then one pass of the collector; the names delivered to TRIGGER."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('e2e-writer', 'Items for an e2e test', null, null, 'ui')")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id, criticality) "
            b"select k.id, x.name, 'active', "
            b"(select c.org_id from cmdb.ci c where c.name = 'demo-app-billing'), x.crit "
            b"from cmdb.ci_class k, (values ('e2e-nt-high', 'high'), ('e2e-nt-low', 'low')) x(name, crit) "
            b"where k.code = 'application'"
        )
        conn.commit()
        conn.execute(b"select notify.collect(100000)")
        conn.commit()
        rows = conn.execute(
            b"select e.subject_name from notify.delivery d join notify.trigger t on t.id = d.trigger_id "
            b"cross join unnest(d.event_ids) x(id) join notify.event e on e.id = x.id where t.code = %s order by e.id",
            (TRIGGER,),
        ).fetchall()
    return [str(r[0]) for r in rows]


def test_e2e_an_administrator_adds_a_trigger_with_a_condition(
    page: Page, base_url: str, demo_database: str, webhook: str
) -> None:
    sign_in_as(page, base_url, "nt-ada")
    page.goto("/ui/administration")
    page.get_by_role("link", name="Triggers", exact=True).first.click()
    expect(page.get_by_role("heading", level=1, name="Triggers")).to_be_visible()
    expect(page).to_have_title("Triggers · Cairn")

    page.get_by_role("button", name="Add a trigger").click()
    page.get_by_label("Code").fill(TRIGGER)
    page.get_by_label("Name", exact=True).fill("E2E critical applications")
    page.get_by_label("Item changed").uncheck()
    page.get_by_label("Item deleted").uncheck()
    expect(page.get_by_label("Sync (connector runs)")).not_to_be_checked()
    page.get_by_label("Class", exact=True).select_option(label="Application")
    conditions = page.get_by_role("group", name="Only the items that fit these conditions")
    conditions.get_by_role("button", name="Add a condition").click()
    conditions.get_by_label("Field").select_option(label="Criticality")
    conditions.get_by_label("Test").select_option(value="eq")
    conditions.get_by_label("Value").select_option(value="high")
    expect(page.locator("#ta-words")).to_contain_text("Only the items that match")
    page.get_by_label("Webhook", exact=True).select_option(label="E2E receiver")
    page.get_by_role("button", name="Add trigger").click()
    expect(page.get_by_role("status")).to_contain_text("E2E critical applications is added.")
    row = page.get_by_role("table", name="Triggers").get_by_role("row").filter(has_text="E2E critical applications")
    expect(row).to_contain_text("Item created")
    expect(row).to_contain_text("Application")
    expect(row).to_contain_text("Only the items that fit its conditions")
    expect(row).to_contain_text("On")

    assert _apps(demo_database) == ["e2e-nt-high"]

    # A condition that no longer fits the model (as the pass of the worker marks it): the page says why.
    with psycopg.connect(demo_database) as conn:
        conn.execute(
            b"update notify.trigger set state = 'needs_fix', "
            b"problem = 'the condition: where.field: there is no field attr:e2e_gone' where code = %s",
            (TRIGGER,),
        )
    page.reload()
    expect(row).to_contain_text("Needs a fix: The condition: where.field: there is no field attr:e2e_gone")


def test_e2e_a_product_owner_has_no_link_to_the_triggers(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "ana")
    page.goto("/ui/")
    nav = page.get_by_role("navigation", name="Main")
    expect(nav).to_be_visible()
    expect(nav.get_by_role("link", name="Triggers", exact=True)).to_have_count(0)
