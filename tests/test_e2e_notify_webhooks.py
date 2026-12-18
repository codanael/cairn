"""End-to-end UI tests of the page "Webhooks" (phase 7 step 5, ADR 0071).

The app runs with `other.example` in the allow list of the deployer (CAIRN_WEBHOOK_ALLOWED_HOSTS). An administrator
opens "Webhooks" from the Administration area and adds a webhook with its event types and organization: an address on
a host that is not allowed is refused with the message of the server; the list shows the host only, never the path.
"Send a test" queues a test call; the sender of the job worker (one pass, called by the test with a local HTTPS
server for `other.example`, no sleep) sends it, signed, and the deliveries show it as sent. A delivery that failed is
queued again with "Retry". A product owner has no link to the page.

The harness is the one of tests/test_e2e_sign_in.py (a stub issuer, real sign-in). The browser reaches only the app
and the issuer: the webhook call goes from the test, as the worker would. The webhook is named `e2e-nw-hook`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import base64
import concurrent.futures
import json
import os
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect
from psycopg_pool import AsyncConnectionPool

import test_e2e_sign_in
from cairn import net
from cairn.app import create_app
from cairn.config import Settings
from cairn.jobs import store as jobs_store
from cairn.jobs import worker
from cairn.jobs.registry import JobContext
from cairn.notify import send
from cairn.telemetry import Telemetry
from test_e2e_sign_in import AUDIENCE, CLIENT_ID, USERS, StubIssuer, User, _serve, sign_in_as
from test_net_guard import HOST_CERT, PUBLIC, Server, to_server
from test_net_guard import _serve as serve_tls

demo_database = test_e2e_sign_in.demo_database
built_ui = test_e2e_sign_in.built_ui
browser = test_e2e_sign_in.browser
page = test_e2e_sign_in.page
issuer = test_e2e_sign_in.issuer

pytestmark = pytest.mark.xdist_group("e2e_notify_webhooks")

HOOK = "e2e-nw-hook"
SECRET_NAME = "e2e-nw-secret"  # noqa: S105 (a name)


@pytest.fixture(scope="module")
def base_url(demo_database: str, built_ui: Path, issuer: StubIssuer) -> Iterator[str]:
    """The app of tests/test_e2e_sign_in.py, with `other.example` allowed for webhooks."""
    settings = Settings(
        database_url=demo_database,
        ui_dir=str(built_ui),
        auth_mode="oidc",
        oidc_issuer=issuer.issuer,
        oidc_audience=AUDIENCE,
        oidc_client_id=CLIENT_ID,
        webhook_allowed_hosts=("other.example",),
    )
    with _serve(create_app(settings, http_get=issuer.http_get)) as origin:
        issuer.app_origin = origin
        test_e2e_sign_in._ISSUERS[origin] = issuer
        try:
            yield origin
        finally:
            del test_e2e_sign_in._ISSUERS[origin]


@pytest.fixture(scope="module", autouse=True)
def administrator() -> Iterator[None]:
    """`nw-ada`, an administrator, for the stub issuer of this module only."""
    USERS["nw-ada"] = User("sub-nw-ada", "nw-ada", "Ada Admin", ("admin",))
    try:
        yield
    finally:
        del USERS["nw-ada"]


@pytest.fixture
def receiver() -> Iterator[Server]:
    yield from serve_tls(HOST_CERT, HOST_CERT.with_name("test-only-other-key.pem"))


def send_due(url: str, server: Server, secret: str) -> send.Sent:
    """One pass of the sender, as the job notify.pump runs it, to the local HTTPS server."""
    way = send.Transport(resolver=lambda h, p: [PUBLIC], connect=to_server(server.port, []),
                         environ={"CAIRN_SECRET_E2E_NW_SECRET": secret})  # fmt: skip
    guard = net.Guard.build("other.example", ca_bundle=str(HOST_CERT))
    later = datetime.now(UTC) + timedelta(seconds=2)
    telemetry = Telemetry.create(Settings(database_url=url))

    async def go() -> send.Sent:
        async with AsyncConnectionPool(url, min_size=1, max_size=2, open=False) as pool:
            ctx = JobContext(1, "notify.pump", 1, worker.log, jobs_store.Db(pool, telemetry))
            return await send.send_pass(ctx, guard, lambda: later, None, 20, way)

    try:
        # In a thread of its own: the sync API of Playwright runs an event loop in this one.
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, go()).result()
    finally:
        telemetry.shutdown()


def test_e2e_an_administrator_adds_a_webhook_tests_it_and_retries_a_delivery(
    page: Page, base_url: str, demo_database: str, receiver: Server
) -> None:
    sign_in_as(page, base_url, "nw-ada")
    page.goto("/ui/administration")
    page.get_by_role("link", name="Webhooks", exact=True).first.click()
    expect(page.get_by_role("heading", level=1, name="Webhooks")).to_be_visible()
    expect(page).to_have_title("Webhooks · Cairn")

    page.get_by_role("button", name="Add a webhook").click()
    page.get_by_label("Code").fill(HOOK)
    page.get_by_label("Name", exact=True).fill("E2E receiver")
    page.get_by_label("Address").fill("https://evil.example/hooks/e2e-t0k3n")
    page.get_by_label("Secret name", exact=True).fill(SECRET_NAME)
    page.get_by_label("Note added").check()
    page.get_by_role("button", name="Add webhook").click()
    expect(page.get_by_role("alert")).to_contain_text("is not allowed")

    page.get_by_label("Address").fill("https://other.example/hooks/e2e-t0k3n")
    page.get_by_role("button", name="Add webhook").click()
    expect(page.get_by_role("status")).to_contain_text("E2E receiver is added.")
    row = page.get_by_role("table", name="Webhooks").get_by_role("row").filter(has_text="E2E receiver")
    expect(row).to_contain_text("other.example")
    expect(row).to_contain_text("Note added")
    expect(row).not_to_contain_text("e2e-t0k3n")

    page.get_by_role("button", name="Send a test to E2E receiver").click()
    expect(page.get_by_role("status")).to_contain_text("A test call to E2E receiver is queued.")
    deliveries = page.get_by_role("table", name="Deliveries, newest first")
    expect(deliveries.get_by_role("row").nth(1)).to_contain_text("Waiting")

    secret = "whsec_" + base64.b64encode(os.urandom(32)).decode()
    assert send_due(demo_database, receiver, secret).sent == 1
    [(path, headers, body)] = receiver.calls
    assert path == "/hooks/e2e-t0k3n" and headers["webhook-signature"].startswith("v1,")
    assert json.loads(body)["events"][0]["type"] == "test.ping"

    page.get_by_role("button", name="Deliveries of E2E receiver").click()
    expect(deliveries.get_by_role("row").nth(1)).to_contain_text("Sent")
    expect(deliveries.get_by_role("row").nth(1)).to_contain_text("HTTP 204")

    # A delivery that failed after every attempt is sent again with Retry.
    with psycopg.connect(demo_database) as conn:
        conn.execute(
            b"update notify.delivery set state = 'failed', attempts = 8, last_status = 500, last_error = 'status' "
            b"where webhook_id = (select id from notify.webhook where code = %s)",
            (HOOK,),
        )
    page.get_by_role("button", name="Deliveries of E2E receiver").click()
    failed = deliveries.get_by_role("row").nth(1)
    expect(failed).to_contain_text("Failed")
    expect(failed).to_contain_text("HTTP 500: The receiver answered with an error")
    failed.get_by_role("button", name=re.compile(r"^Retry delivery [0-9]+$")).click()
    expect(page.get_by_role("status")).to_contain_text("is queued again.")
    expect(deliveries.get_by_role("row").nth(1)).to_contain_text("Waiting")


def test_e2e_a_product_owner_has_no_link_to_the_webhooks(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "ana")
    page.goto("/ui/")
    nav = page.get_by_role("navigation", name="Main")
    expect(nav).to_be_visible()
    expect(nav.get_by_role("link", name="Webhooks", exact=True)).to_have_count(0)
