"""End-to-end UI tests: a real browser opens the built UI, served by the real API, on a real PostgreSQL.

Plan: docs/e2e-ui-test-plan.md. The browser is not in the check image, so `make check` skips these tests. They run
in their own CI job, `ci/e2e`: it starts a Playwright browser server from the official Playwright image and runs
these tests in the check image, which reaches it through CAIRN_E2E_WS (a ws:// address). The two containers share
one network namespace, so the browser opens the app on 127.0.0.1.

On a developer machine, either set CAIRN_E2E_WS, or install a browser (`playwright install chromium-headless-shell`)
and, if wanted, set CAIRN_E2E_BROWSER to the path of another Chromium binary.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import fcntl
import os
import re
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
import uvicorn
from playwright.sync_api import Browser, Error, Page, Playwright, Route, expect, sync_playwright

from cairn import demo, migrate
from cairn.app import create_app
from cairn.config import Settings

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
RESULTS = ROOT / "test-results"  # traces of failed tests; open one with `playwright show-trace <file>`


# --- The app under test: built UI + API + PostgreSQL, on 127.0.0.1 ----------------------------------------------


@pytest.fixture(scope="module")
def demo_database(postgres: Postgres) -> str:
    """A fresh database with every migration and the demo estate."""
    name = f"e2e_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url) > 0
    return url


@pytest.fixture(scope="module")
def built_ui(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The production build of the UI, built once per test run and shared by every file and every xdist worker."""
    shared = tmp_path_factory.getbasetemp()
    if "PYTEST_XDIST_WORKER" in os.environ:  # each worker has its own folder in the one of the run
        shared = shared.parent
    out = shared / "ui-build"
    with (shared / "ui-build.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not out.exists():
            _build_ui(shared / "ui-build-part").rename(out)
    return out / "browser"


def _build_ui(out: Path) -> Path:
    """Build the UI into `out` (ui/dist is left to the build test). Call it under the lock: it may link node_modules."""
    link = UI / "node_modules"
    made_link = False
    if not (link.exists() or link.is_symlink()):
        deps = os.environ.get("UI_DEPS")
        if not deps:
            if in_project_image():
                pytest.fail("UI_DEPS is not set in the check image")
            pytest.skip("the UI's npm packages are not installed (run `npm ci` in ui/, or make check)")
        link.symlink_to(deps)
        made_link = True
    env = {**os.environ, "CI": "1", "NG_CLI_ANALYTICS": "false", "NO_COLOR": "1"}
    try:
        done = subprocess.run(
            ["npm", "run", "build", "--", "--output-path", str(out)],
            cwd=UI,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        if made_link:
            link.unlink()
    assert done.returncode == 0, f"npm run build failed:\n{done.stdout[-4000:]}\n{done.stderr[-2000:]}"
    assert (out / "browser" / "index.html").is_file()
    return out


@pytest.fixture(scope="module")
def base_url(demo_database: str, built_ui: Path) -> Iterator[str]:
    """Run the API, which also serves the built UI, with uvicorn on a free port of 127.0.0.1."""
    app = create_app(Settings(database_url=demo_database, ui_dir=str(built_ui)))
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, log_config=None))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        assert thread.is_alive(), "the API server stopped during start-up"
        assert time.monotonic() < deadline, "the API server did not start within 20 seconds"
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()


# --- The browser ---------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    """Chromium. Module scope: Playwright's sync API must stop before other tests run their own event loop."""
    with sync_playwright() as pw:
        browser = _connect_or_launch(pw)
        try:
            yield browser
        finally:
            browser.close()


def _connect_or_launch(pw: Playwright) -> Browser:
    remote = os.environ.get("CAIRN_E2E_WS")
    if remote:  # the e2e CI job: a browser that is not there is a failure, never a skip
        return pw.chromium.connect(remote, timeout=60_000)
    try:
        return pw.chromium.launch(executable_path=os.environ.get("CAIRN_E2E_BROWSER") or None)
    except Error as exc:
        pytest.skip(f"no browser ({exc.message.splitlines()[0]}); the e2e CI job runs these tests: ci/e2e")


@pytest.fixture
def page(browser: Browser, base_url: str, request: pytest.FixtureRequest) -> Iterator[Page]:
    """A fresh browser page. It may only reach the app: any other host fails the test (on-prem rule).

    On failure, a Playwright trace (screens, DOM, network) is saved under test-results/.
    """
    context = browser.new_context(base_url=base_url)
    outside: list[str] = []

    def block(route: Route) -> None:
        outside.append(route.request.url)
        route.abort()

    context.route(re.compile(rf"^(?!{re.escape(base_url)}/)"), block)
    context.tracing.start(screenshots=True, snapshots=True)
    failed_before = request.session.testsfailed  # the call's report is counted before this teardown runs
    try:
        yield context.new_page()
    finally:
        failed = request.session.testsfailed > failed_before or bool(outside)
        try:
            if failed:
                RESULTS.mkdir(exist_ok=True)
                context.tracing.stop(path=RESULTS / f"{request.node.name}.zip")
            else:
                context.tracing.stop()
        finally:
            context.close()
    assert outside == [], f"the UI tried to reach other hosts: {outside}"


# --- Phase 1: the read-only UI ---------------------------------------------------------------------------------


def test_e2e_home_opens_the_list_of_configuration_items(page: Page) -> None:
    page.goto("/")
    expect(page).to_have_url(re.compile(r"/ui/$"))
    expect(page).to_have_title("Configuration items · Cairn")
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    expect(page.get_by_text(re.compile(r"Showing 1–\d+ of \d+"))).to_be_visible()
    for name in ("demo-app-billing", "demo-svc-invoicing", "demo-dc-north"):
        expect(page.get_by_role("link", name=name, exact=True)).to_be_visible()


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


def _ci_id(url: str, name: str) -> str:
    return str(_scalar(url, "select id from cmdb.ci where name = %s and deleted_at is null", name))


def test_e2e_search_by_part_of_a_name_filters_the_list(page: Page) -> None:
    page.goto("/ui/")
    expect(page.get_by_role("link", name="demo-dc-north", exact=True)).to_be_visible()
    page.get_by_label("Name").fill("billing")
    expect(page).to_have_url(re.compile(r"[?&]q=billing"))
    expect(page.get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-dc-north", exact=True)).to_have_count(0)
    page.get_by_label("Name").fill("no-such-item")
    expect(page.get_by_text("No configuration items match.")).to_be_visible()


def test_e2e_class_filter_keeps_only_that_class(page: Page, demo_database: str) -> None:
    label = str(_scalar(demo_database, "select label from cmdb.ci_class where code = 'database_instance'"))
    page.goto("/ui/")
    expect(page.get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()
    page.get_by_label("Class").select_option(label=label)
    expect(page).to_have_url(re.compile(r"[?&]class=database_instance"))
    expect(page.get_by_role("link", name="demo-db-billing", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-app-billing", exact=True)).to_have_count(0)


def test_e2e_search_and_filter_stay_in_the_url_after_reload_and_back(page: Page) -> None:
    page.goto("/ui/?q=portal")
    expect(page.get_by_label("Name")).to_have_value("portal")
    expect(page.get_by_role("link", name="demo-app-portal", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-app-crm", exact=True)).to_have_count(0)
    page.reload()
    expect(page.get_by_label("Name")).to_have_value("portal")
    page.get_by_role("link", name="demo-app-portal", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="demo-app-portal")).to_be_visible()
    page.go_back()
    expect(page).to_have_url(re.compile(r"[?&]q=portal"))
    expect(page.get_by_label("Name")).to_have_value("portal")
    expect(page.get_by_role("link", name="demo-app-portal", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-app-crm", exact=True)).to_have_count(0)
    page.goto("/ui/?class=database_instance")
    expect(page.get_by_role("link", name="demo-db-crm", exact=True)).to_be_visible()
    page.reload()
    expect(page.get_by_role("link", name="demo-db-crm", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="demo-app-crm", exact=True)).to_have_count(0)


def test_e2e_paging_shows_50_items_per_page(page: Page, demo_database: str) -> None:
    with psycopg.connect(demo_database) as conn:  # one transaction: every write needs a change set
        conn.execute(b"select cmdb.begin_change('e2e', 'Rows for the paging test', gen_random_uuid(), null)")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle)"
            b" select k.id, 'e2e-page-' || lpad(n::text, 2, '0'), 'active'"
            b" from cmdb.ci_class k, generate_series(1, 60) n where k.code = 'server'"
        )
    page.goto("/ui/?q=e2e-page")
    expect(page.get_by_text("Showing 1–50 of 60")).to_be_visible()
    expect(page.get_by_role("row")).to_have_count(51)  # the header row and 50 items
    page.get_by_role("link", name="Next").click()
    expect(page.get_by_text("Showing 51–60 of 60")).to_be_visible()
    expect(page.get_by_role("row")).to_have_count(11)
    page.get_by_role("link", name="Previous").click()
    expect(page.get_by_text("Showing 1–50 of 60")).to_be_visible()


def test_e2e_detail_page_shows_attributes_relationships_and_history(page: Page) -> None:
    page.goto("/ui/?q=demo-db-billing")
    page.get_by_role("link", name="demo-db-billing", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="demo-db-billing")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="Attributes")).to_be_visible()
    expect(page.locator("#attributes").get_by_text("PostgreSQL", exact=True)).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="Relationships")).to_be_visible()
    expect(page.get_by_role("link", name="demo-srv-db-01", exact=True)).to_be_visible()
    # In #relationships: the impact section, loaded later, lists the same item.
    expect(page.locator("#relationships").get_by_role("link", name="demo-app-billing-prod", exact=True)).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="History")).to_be_visible()
    expect(page.get_by_role("table", name="History of this item, newest first")).to_be_visible()
    expect(page.get_by_text("No history is recorded.")).to_have_count(0)
    expect(page.get_by_role("alert")).to_have_count(0)


def test_e2e_related_item_link_opens_its_page_and_back_link_returns_to_the_list(page: Page) -> None:
    page.goto("/ui/?q=demo-db-billing")
    page.get_by_role("link", name="demo-db-billing", exact=True).click()
    page.get_by_role("link", name="demo-srv-db-01", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="demo-srv-db-01")).to_be_visible()
    # In #relationships: the impact section, loaded later, lists the same item.
    expect(page.locator("#relationships").get_by_role("link", name="demo-db-billing", exact=True)).to_be_visible()
    page.get_by_role("link", name="← All configuration items").click()
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()


def test_e2e_deep_link_to_an_item_survives_a_reload(page: Page, demo_database: str) -> None:
    page.goto(f"/ui/cis/{_ci_id(demo_database, 'demo-svc-invoicing')}")
    expect(page.get_by_role("heading", level=1, name="demo-svc-invoicing")).to_be_visible()
    page.reload()
    expect(page.get_by_role("heading", level=1, name="demo-svc-invoicing")).to_be_visible()
    expect(page.get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()


def test_e2e_unknown_page_and_unknown_item_show_a_clear_message(page: Page) -> None:
    page.goto("/ui/no/such/page")
    expect(page.get_by_role("heading", level=1, name="Page not found")).to_be_visible()
    expect(page).to_have_title("Page not found · Cairn")
    page.get_by_role("link", name="Go to the list of configuration items.").click()
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    page.goto("/ui/cis/00000000-0000-4000-8000-000000000000")
    expect(page.get_by_role("alert")).to_contain_text("was not found")


def test_e2e_a_server_error_shows_a_message_not_a_blank_page(page: Page, base_url: str) -> None:
    page.route(re.compile(rf"^{re.escape(base_url)}/cis(\?|$)"), lambda route: route.fulfill(status=500))
    page.goto("/ui/")
    expect(page.get_by_role("alert")).to_contain_text("the server answered with an error (500)")
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
