"""End-to-end UI tests of the bell and the page "Notifications" (phase 7 step 7, ADR 0073).

A person of Cairn (`ni-pia`, signed in with the stub issuer) is the owner of an application. The seeded trigger
"my items" is on. The application is retired in SQL and one pass of the collector (`notify.collect`, what the job
notify.pump runs) writes one line for her. She sees the bell with 1 unread, opens its panel, reads the sentence, marks
it read, and opens the page "Notifications". A user with no person of Cairn sees no bell.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). Names start with `e2e-ni-`.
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

pytestmark = pytest.mark.xdist_group("e2e_notify_inbox")

APP = "e2e-ni-app"


@pytest.fixture(scope="module", autouse=True)
def users() -> Iterator[None]:
    """`ni-pia`, a product owner who is a person of Cairn, and `ni-otto`, who is not; for this module only."""
    USERS["ni-pia"] = User("sub-ni-pia", "ni-pia", "Pia Owner", ("product-owner",))
    USERS["ni-otto"] = User("sub-ni-otto", "ni-otto", "Otto Nobody", ("product-owner",))
    try:
        yield
    finally:
        del USERS["ni-pia"]
        del USERS["ni-otto"]


@pytest.fixture(scope="module")
def retired(demo_database: str) -> str:
    """Pia owns APP; the trigger "my items" is on; APP is retired by e2e-ni-writer and the collector runs once."""
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select notify.collect(100000)")
        conn.commit()
        conn.execute(b"select cmdb.begin_change('e2e-setup', 'An owner for an e2e test', null, null, 'ui')")
        org = conn.execute(b"select org_id from cmdb.ci where name = 'demo-app-billing'").fetchone()
        assert org is not None
        pia = conn.execute(
            b"insert into party.party (kind, name, parent_id, username, keycloak_subject) "
            b"values ('person', 'Pia Owner', %s, 'ni-pia', 'sub-ni-pia') returning id",
            (org[0],),
        ).fetchone()
        assert pia is not None
        app = conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) select k.id, %s, 'active', %s "
            b"from cmdb.ci_class k where k.code = 'application' returning id",
            (APP, org[0]),
        ).fetchone()
        assert app is not None
        conn.execute(b"insert into party.ci_contact (ci_id, party_id, role) values (%s, %s, 'owner')", (app[0], pia[0]))
        conn.execute(b"update notify.trigger set enabled = true where code = 'my-items'")
        conn.commit()
        conn.execute(b"select notify.collect(100000)")
        conn.commit()
        conn.execute(b"select cmdb.begin_change('e2e-ni-writer', 'Retire for an e2e test', null, null, 'ui')")
        conn.execute(b"update cmdb.ci set lifecycle = 'retired' where id = %s", (app[0],))
        conn.commit()
        conn.execute(b"select notify.collect(100000)")
        conn.commit()
        count = conn.execute(b"select count(*) from notify.notification where person_id = %s", (pia[0],)).fetchone()
    assert count == (1,)
    return APP


def test_e2e_the_owner_sees_the_bell_reads_the_line_and_marks_it_read(page: Page, base_url: str, retired: str) -> None:
    sign_in_as(page, base_url, "ni-pia")
    bell = page.get_by_role("button", name="Notifications, 1 unread")
    expect(bell).to_be_visible(timeout=15_000)
    bell.click()
    panel = page.get_by_role("group", name="Notifications")
    lines = panel.get_by_role("list", name="Latest notifications")
    expect(lines).to_contain_text(retired)
    expect(lines).to_contain_text("is now retired by e2e-ni-writer")
    expect(panel).to_contain_text("1 unread")
    panel.get_by_role("button", name="Mark all as read").click()
    expect(page.get_by_role("button", name="Notifications, 0 unread")).to_be_visible()

    panel.get_by_role("link", name="All notifications").click()
    expect(page.get_by_role("heading", level=1, name="Notifications")).to_be_visible()
    expect(page).to_have_title("Notifications · Cairn")
    row = page.get_by_role("table").get_by_role("row").filter(has_text=retired)
    expect(row).to_contain_text("is now retired by e2e-ni-writer")
    expect(row).to_contain_text("Read")
    page.get_by_label("Only the unread ones").check()
    expect(page.get_by_text("No unread notification.")).to_be_visible()


def test_e2e_a_user_who_is_no_person_of_cairn_sees_no_bell(page: Page, base_url: str, retired: str) -> None:
    with page.expect_response(lambda r: r.url.endswith("/notifications/unread-count"), timeout=15_000) as answer:
        sign_in_as(page, base_url, "ni-otto")
    assert answer.value.ok
    expect(page.get_by_role("button", name="Sign out")).to_be_visible()
    expect(page.get_by_role("button", name="Notifications", exact=False)).to_have_count(0)
