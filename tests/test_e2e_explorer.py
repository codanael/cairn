"""End-to-end UI tests: a seeded random walk of the UI, checking the no-surprises properties at every step.

Why: docs/research/ui-testing/application-to-cairn.md, after the Bombadil talk: the example-based tests guard the
happy paths, and a cheap layer of "doesn't crash"-style properties catches the rest. The walk is seeded (a failure
replays exactly, docs/testing.md: a flaky test is a bug) and counts actions, not time (docs/testing.md §3).

Same harness as tests/test_e2e_ui.py (sign-in off, the demo estate); the module-scoped fixtures give this file its
own database. `ci/e2e` runs this file with no change: it runs every tests/test_e2e_*.py.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import random
from collections import Counter

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

from playwright.sync_api import (
    ConsoleMessage,
    Page,
    Response,
)
from playwright.sync_api import (
    Error as PlaywrightError,
)
from playwright.sync_api import (
    TimeoutError as PlaywrightTimeoutError,
)

import test_e2e_ui

# The harness of tests/test_e2e_ui.py; module scope, so this file gets its own database, server and browser.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page

SEED = 20261214
ACTIONS = 15  # The walk counts actions, not time (docs/testing.md §3).
SETTLE_MS = 15_000  # The outer limit that only catches a hang (docs/testing.md §2).
WORDS = ("server", "database", "app", "cluster")

# An action is (weight, kind, value, key): kind is "link", "button" or "input".
Action = tuple[float, str, str, str]

QUIET_FRAMES = 5  # Frames drawn with no request in flight: Angular has drawn the last answer (counted, not timed).

# Settled: no request in flight for QUIET_FRAMES frames, and something rendered. A blank page after `goto` is not
# settled: Angular boots after the load event and fetches the data of the page. And "no request pending" alone comes
# true too early: the answer is still read and drawn after it arrives, so a link drawn from it (like "New" on the
# product models) was there in one walk and not yet in the other.
_SETTLED = f"window.__quiet >= {QUIET_FRAMES} && document.querySelector('h1, h2, a[href], button, input') !== null"

# Counts the requests in flight (a fetch until its body is read), and the frames drawn since the last one ended, so
# the walk waits for events, never for a sleep. Installed once per page, even when a second walk adds it again.
_COUNT_IN_FLIGHT = """
if (!window.__counting) {
    window.__counting = true;
    window.__inflight = 0;
    window.__quiet = 0;
    const start = () => { window.__inflight += 1; window.__quiet = 0; };
    const end = () => { window.__inflight -= 1; window.__quiet = 0; };
    const originalSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.send = function (...args) {
        start();
        this.addEventListener("loadend", end);
        return originalSend.apply(this, args);
    };
    const originalFetch = window.fetch;
    window.fetch = function (...args) {
        start();
        return originalFetch.apply(this, args).then(
            (response) => {
                response.clone().arrayBuffer().then(end, end);
                return response;
            },
            (error) => {
                end();
                throw error;
            },
        );
    };
    const frame = () => {
        if (window.__inflight === 0) window.__quiet += 1;
        requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
}
"""


def _collect(page: Page, base_url: str, visits: Counter[str], with_buttons: bool) -> list[Action]:
    """The actions of the current page, weighted toward fresh places: a place visited n times keeps 40 % of its
    weight each further visit (the video's action weighting, without the nav-vs-form guard: the network guard of
    the `page` fixture already refuses every other host)."""
    hrefs: list[str] = [str(href) for href in page.eval_on_selector_all("a[href]", "els => els.map(el => el.href)")]
    candidates: list[Action] = []
    seen: set[str] = set()
    for href in hrefs:
        if not href.startswith(base_url) or href in seen:
            continue
        seen.add(href)
        key = f"link {href}"
        candidates.append((3.0 * max(0.05, 0.4 ** visits[key]), "link", href, key))
    if with_buttons:
        labels: list[str] = [
            str(label)
            for label in page.eval_on_selector_all(
                "button:not([disabled])",
                "els => els.map(el => el.innerText.trim() || el.getAttribute('aria-label') || '?')",
            )
        ]
        for index, label in enumerate(labels):
            key = f"button {label}"
            candidates.append((1.0 * max(0.05, 0.4 ** visits[key]), "button", str(index), key))
    inputs = page.locator("input[type='search'], input[type='text']:not([readonly])")
    for index in range(inputs.count()):
        key = f"input {index}"
        candidates.append((2.0 * max(0.05, 0.4 ** visits[key]), "input", str(index), key))
    return candidates


def _pick(rng: random.Random, candidates: list[Action]) -> Action:
    return rng.choices(candidates, weights=[weight for weight, _, _, _ in candidates], k=1)[0]


def _run(page: Page, rng: random.Random, kind: str, value: str) -> str:
    """Performs one action and returns its trace line. The caller catches a gone element."""
    if kind == "link":
        # networkidle: the code of a page loads on first use (ADR 0023), a script that the fetch count does not see.
        page.goto(value, wait_until="networkidle")
        return f"goto {value}"
    if kind == "button":
        page.locator("button:not([disabled])").nth(int(value)).click()
        return f"click button #{value}"
    word = rng.choice(WORDS)
    field = page.locator("input[type='search'], input[type='text']:not([readonly])").nth(int(value))
    field.fill(word)
    field.press("Enter")
    return f"search {word!r} in field #{value}"


def _surprises(page: Page, console: list[str], exceptions: list[str], server: list[str]) -> list[str]:
    """The no-surprises properties of the current page (the spec delta: "The UI gives no surprises")."""
    found: list[str] = []
    if console:
        found.append(f"console errors: {console}")
    if exceptions:
        found.append(f"uncaught exceptions: {exceptions}")
    if server:
        found.append(f"server errors: {server}")
    if not page.title().strip():
        found.append("the page has no title")
    broken: int = int(
        page.evaluate("() => [...document.images].filter(i => i.complete && i.naturalWidth === 0).length")
    )
    if broken:
        found.append(f"{broken} broken images")
    dumped: bool = bool(page.evaluate("() => document.body.innerText.includes('[object Object]')"))
    if dumped:
        found.append("the page shows an internal object dump")
    return found


def _walk(page: Page, base_url: str, seed: int, actions: int, with_buttons: bool) -> tuple[list[str], list[str]]:
    """Walks the UI: pick a weighted action, perform it, wait for the requests in flight, check the properties.
    Returns the trace and the surprises; it stops at the first surprise, so the trace ends where the bug is."""
    rng = random.Random(seed)  # noqa: S311 (a seeded walk to replay, never a security choice)
    visits: Counter[str] = Counter()
    trace: list[str] = []
    surprises: list[str] = []
    console: list[str] = []
    exceptions: list[str] = []
    server: list[str] = []

    def on_console(message: ConsoleMessage) -> None:
        if message.type == "error":
            console.append(message.text)

    def on_page_error(error: PlaywrightError) -> None:
        exceptions.append(str(error))

    def on_response(response: Response) -> None:
        if response.status >= 500:
            server.append(f"{response.status} {response.url}")

    page.add_init_script(_COUNT_IN_FLIGHT)
    page.on("console", on_console)
    page.on("pageerror", on_page_error)
    page.on("response", on_response)
    page.on("dialog", lambda dialog: dialog.dismiss())  # a confirmation of a destructive action: cancelled

    page.goto(f"{base_url}/ui/", wait_until="networkidle")
    page.wait_for_function(_SETTLED, timeout=SETTLE_MS)
    for step in range(actions):
        candidates = _collect(page, base_url, visits, with_buttons)
        if not candidates:
            trace.append(f"nowhere to go on {page.url}")
            break
        weight, kind, value, key = _pick(rng, candidates)
        visits[key] += 1
        try:
            performed = _run(page, rng, kind, value)
        except PlaywrightError:
            performed = f"{key} (the element was gone)"
        trace.append(performed)
        try:
            page.wait_for_function(_SETTLED, timeout=SETTLE_MS)
        except PlaywrightTimeoutError:
            surprises.append(f"step {step} after {performed}: the page did not settle")
        for surprise in _surprises(page, console, exceptions, server):
            surprises.append(f"step {step} after {performed}: {surprise}")
        console.clear()
        exceptions.clear()
        server.clear()
        if surprises:
            break
    return trace, surprises


def test_e2e_a_seeded_walk_of_the_ui_finds_no_surprises(page: Page, base_url: str) -> None:
    trace, surprises = _walk(page, base_url, SEED, ACTIONS, with_buttons=True)
    assert surprises == [], "the walk found surprises after:\n" + "\n".join(trace)


def test_e2e_the_same_seed_replays_the_same_walk(page: Page, base_url: str) -> None:
    first, _ = _walk(page, base_url, SEED, 10, with_buttons=False)
    second, _ = _walk(page, base_url, SEED, 10, with_buttons=False)
    assert first == second, f"the walk is not reproducible:\n{first}\n---\n{second}"
