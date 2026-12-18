"""End-to-end UI tests of the page "Notification settings" (phase 7 step 8, ADR 0074).

The app of the harness has no mail server (no CAIRN_SMTP_HOST), as a deployment that did not set one.

- A reader who is a person of Cairn (`ns-rita`, risk manager, with an address) opens the bell panel, follows
  "Settings", reads "Email is not set up", turns off the other notifications, chooses French, saves, and finds her
  choice again after a reload. Her row is the only one written.
- An administrator who is a person (`ns-ada`) opens "Notification settings" from the Administration area: the channels
  say the mail server is not set up and webhooks are off, and there is no test email to send.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). Names start with `e2e-ns-`.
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

pytestmark = pytest.mark.xdist_group("e2e_notify_settings")


@pytest.fixture(scope="module", autouse=True)
def users() -> Iterator[None]:
    """`ns-rita`, a risk manager, and `ns-ada`, an administrator: both people of Cairn; for this module only."""
    USERS["ns-rita"] = User("sub-ns-rita", "ns-rita", "Rita Reader", ("risk-manager",))
    USERS["ns-ada"] = User("sub-ns-ada", "ns-ada", "Ada Admin", ("admin",))
    try:
        yield
    finally:
        del USERS["ns-rita"]
        del USERS["ns-ada"]


@pytest.fixture(scope="module")
def people(demo_database: str) -> dict[str, str]:
    """The two people, in the organization of a demo item."""
    found: dict[str, str] = {}
    with psycopg.connect(demo_database) as conn:
        conn.execute(b"select cmdb.begin_change('e2e-setup', 'People for an e2e test', null, null, 'ui')")
        org = conn.execute(b"select org_id from cmdb.ci where name = 'demo-app-billing'").fetchone()
        assert org is not None
        for user, name in (("ns-rita", "Rita Reader"), ("ns-ada", "Ada Admin")):
            row = conn.execute(
                b"insert into party.party (kind, name, parent_id, username, keycloak_subject, email) "
                b"values ('person', %s, %s, %s, %s, %s) returning id",
                (name, org[0], user, f"sub-{user}", f"e2e-{user}@corp.example"),
            ).fetchone()
            assert row is not None
            found[user] = str(row[0])
        conn.commit()
    return found


def test_e2e_a_reader_chooses_her_emails_from_the_bell(
    page: Page, base_url: str, demo_database: str, people: dict[str, str]
) -> None:
    sign_in_as(page, base_url, "ns-rita")
    bell = page.get_by_role("button", name="Notifications, 0 unread")
    expect(bell).to_be_visible(timeout=15_000)
    bell.click()
    page.get_by_role("group", name="Notifications").get_by_role("link", name="Settings").click()
    expect(page.get_by_role("heading", level=1, name="Notification settings")).to_be_visible()
    expect(page).to_have_title("Notification settings · Cairn")
    expect(page.get_by_text("Email is not set up")).to_be_visible()
    expect(page.get_by_text("Cairn has no email address for you")).to_have_count(0)
    expect(page.get_by_role("heading", name="Channels")).to_have_count(0)  # a reader sees no channel

    other = page.get_by_label("Other notifications", exact=False)
    expect(other).to_be_checked()
    other.uncheck()
    page.get_by_label("Français").check()
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("status").filter(has_text="Your settings are saved.")).to_be_visible()

    page.reload()
    expect(page.get_by_role("heading", level=1, name="Notification settings")).to_be_visible()
    expect(page.get_by_label("Other notifications", exact=False)).not_to_be_checked()
    expect(page.get_by_label("Français")).to_be_checked()
    expect(page.get_by_label("Mentions of me in a note")).to_be_checked()
    with psycopg.connect(demo_database) as conn:
        rows = conn.execute(b"select person_id::text, email_alerts, language from notify.person_setting").fetchall()
    assert rows == [(people["ns-rita"], False, "fr")]


def test_e2e_an_administrator_reads_the_channels(page: Page, base_url: str, people: dict[str, str]) -> None:
    sign_in_as(page, base_url, "ns-ada")
    page.goto("/ui/administration")
    page.get_by_role("link", name="Notification settings", exact=True).first.click()
    expect(page.get_by_role("heading", level=1, name="Notification settings")).to_be_visible()
    expect(page.get_by_role("heading", name="Channels")).to_be_visible()
    expect(page.locator("#channel-email")).to_contain_text("Not set up")
    expect(page.locator("#channel-webhooks")).to_contain_text("Off")
    expect(page.get_by_role("button", name="Send me a test email")).to_have_count(0)
    expect(page.get_by_text("Email is not set up")).to_be_visible()
