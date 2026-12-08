"""End-to-end UI tests: a real browser opens the built UI, served by the real API, on a real PostgreSQL.

Plan: docs/e2e-ui-test-plan.md. The browser is not in the check image, so `make check` skips these tests. They run
in their own CI job, `ci/e2e`: it starts a Playwright browser server from the official Playwright image and runs
these tests in the check image, which reaches it through CAIRN_E2E_WS (a ws:// address). The two containers share
one network namespace, so the browser opens the app on 127.0.0.1.

On a developer machine, either set CAIRN_E2E_WS, or install a browser (`playwright install chromium-headless-shell`)
and, if wanted, set CAIRN_E2E_BROWSER to the path of another Chromium binary.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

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
    """The production build of the UI, in a temporary folder (ui/dist is left to the build test)."""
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
    out = tmp_path_factory.mktemp("ui-build")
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
    browser_files = out / "browser"
    assert (browser_files / "index.html").is_file()
    return browser_files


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
