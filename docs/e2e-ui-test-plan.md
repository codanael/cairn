# Plan: end-to-end UI tests

- Status: approved by the owner on 2026-12-08; step 1 is built and green in CI
- Date: 2026-12-08

## Goal

When a pull request is green, we want to know that a person can still use the
UI in a real browser: open the list, search, open a CI, follow a link, and
soon create, edit and import CIs. Today the checks test the API and the
Angular code in parts (unit tests in jsdom). Nothing opens the real UI,
served by the real API, on a real PostgreSQL. This plan fills that gap.

Step 1 (the harness and one smoke test) is in `tests/test_e2e_ui.py`.

## What we have today

- `make check` runs everything in the check image (`ci/Dockerfile`), with no
  network. CI runs only `make check`, on `[self-hosted, linux, x64, docker]`
  runners (`tests/test_ci_runners.py` enforces this).
- The `Makefile`, CI files and `AGENTS.md` are protected (CONSTITUTION rule 4).
  This is why ADR 0008 runs the Angular checks as pytest tests in
  `tests/test_ui_checks.py`.
- `tests/conftest.py` already starts a throwaway PostgreSQL 18. The tests
  already apply every migration and can load `src/cairn/demo_data.sql`.
- The API serves the built UI under `/ui/` (ADR 0008). So one process gives
  the full app on one origin.
- The UI is read-only today: list with name search and class filter, CI
  detail with attributes, relationships and history, and a "not found" page.
  Another thread is adding create, edit and CSV import.

## Decision 1: the tool

We recommend **Playwright for Python**, driven by **pytest**.

| Option | For | Against |
|---|---|---|
| Playwright for Python (recommended) | Same runner as all other tests (pytest). Reuses the `postgres` fixture and the app factory. Data setup in plain SQL, like the other tests. Auto-wait, so few flaky tests. Apache-2.0. | Playwright supports Debian and Ubuntu officially. Our image is Red Hat (UBI); Chromium works there, but we must install its system libraries with `dnf` ourselves. |
| Playwright for TypeScript (`@playwright/test`) | Same language as the UI. Best tooling (trace viewer, code generator). | A second test runner. It must start PostgreSQL and the API by itself, so we write the setup twice. Same browser problem on UBI. |
| Cypress | Known by many people. | Runs only in a browser it controls, weaker for multi-page flows. Some features are paid cloud services. We do not want that on-prem. |
| Selenium | Mature, many browsers. | No auto-wait: more sleeps, more flaky tests. More code for the same test. |

New dependencies, recorded in `docs/dependencies.md` with a Trivy scan, as
ADR 0004 asks: `playwright` (Apache-2.0) and its one transitive package
`greenlet` (MIT and PSF-2.0). We do not use `pytest-playwright`: a few lines
of our own fixtures do the same, with fewer packages. They are development
tools only: they are never in the runtime image.

## Decision 2: where the browser comes from

The check run has no network, so the browser must be in the check image.

- At image build time, `playwright install chromium-headless-shell` downloads
  the browser into `/opt/pw-browsers`. `PLAYWRIGHT_DOWNLOAD_HOST` points it to an internal mirror,
  like `npm_config_registry` does for npm today.
- `ci/install-browser.sh` adds the system libraries Chromium needs, named
  by library file (for example `libnss3.so()(64bit)`). The hardened image
  repositories have most of them, and `libatomic` for the Playwright
  driver. The others (atk, at-spi, some X11 libraries, libdrm, libgbm) and
  a font come from the Red Hat UBI 10 repositories (signed, checked with
  pinned Red Hat release keys). They are installed into a separate root, and only the
  missing files are copied to `/opt/browser-libs`, which is on
  `LD_LIBRARY_PATH`. The base image stays the hardened one, and none of this
  is in the shipped image. The build fails if `ldd` still finds a missing
  library.
- The image grows by about 150 to 250 MB.
- Only Chromium at first. Firefox can be added later if users need it (see
  open questions).

This changes `ci/Dockerfile`. CI and the `Makefile` stay as they are.

## Decision 3: how the tests run

- New test files `tests/test_e2e_*.py`, run by `pytest` inside `make check`,
  like the Angular checks. No new CI job and no `Makefile` change.
- Fixtures, once per test file (Playwright must stop before other test files
  run their own event loop):
  1. build the UI once (`npm run build`, same as the build test today);
  2. start the throwaway PostgreSQL, apply the migrations, load the demo data;
  3. start the API with uvicorn on `127.0.0.1` and a free port, in a
     background thread, with the built UI;
  4. give each test a fresh browser page on `http://127.0.0.1:<port>/ui/`.
- Outside the check image the tests skip, like the Angular checks do today.
  To run them on your machine: `npm ci` in `ui/`, `uv sync`,
  `uv run playwright install chromium-headless-shell`, then
  `uv run pytest tests/test_e2e_ui.py` (with `PG_BIN` set). Set
  `CAIRN_E2E_BROWSER` to use another Chromium binary.
- No external calls: the browser only talks to `127.0.0.1`. A route rule
  blocks every other host, so a test fails if the UI ever loads something
  from outside (this also guards the on-prem rule).

## Decision 4: test data

- Read tests use the demo estate (`demo_data.sql`). It is small, fixed, and
  every name starts with `demo-`.
- Tests that need more rows (for example paging, more than 50 CIs) add them
  with their own SQL, with names like `e2e-<test name>-<n>`.
- Write tests (create, edit, import) get their own empty database, made fast
  from a PostgreSQL template database (`create database ... template ...`),
  so one test never sees what another test wrote. Order of tests does not
  matter.
- Tests check what must be there, not the full page ("contains", not
  "equals"), as `AGENTS.md` asks.

## Decision 5: rules for stable tests

- Find elements the way a user does: by role, label and text
  (`get_by_role("link", name="demo-app-billing")`). No CSS classes or ids.
  This also checks that the screens stay accessible.
- Use Playwright's waiting assertions (`expect(...).to_have_text`). Never
  `sleep`.
- No retries. A flaky test is a bug: fix it or report it, never skip it
  (CONSTITUTION rule 5).
- On failure, save a Playwright trace (with screenshots of each step) under
  `test-results/` (ignored by git). The owner can later add an upload step to
  CI, if wanted.

## What we test

### Phase 1: the UI we have today (about 10 tests)

1. The home page `/` redirects to `/ui/` and shows the list of CIs with the
   demo data.
2. Search by part of a name filters the list; a name with no match shows
   "No configuration items match."
3. The class filter keeps only CIs of that class (and its sub-classes).
4. Search and filter stay in the URL: reload and the back button keep them.
5. Paging: with more than 50 CIs, the count and the next page are right.
6. Click a CI: the detail page shows its name, attributes, relationships and
   history.
7. Click a related CI: we land on its detail page. The back link returns to
   the list.
8. A deep link (`/ui/cis/<id>`) works after a reload.
9. An unknown path shows the "Page not found" page; an unknown CI id shows a
   clear message.
10. When the API fails (the test makes it answer 500), the page shows an
    error message, not a blank page.

### Phase 2: create, edit and CSV import (added with those features)

Rule for every UI pull request from now on: **a new screen or flow comes with
its end-to-end test in the same pull request.**

- Create a CI: fill the form, save, land on the new CI, see it in the list.
- Validation: a missing or wrong value shows a message next to the field and
  saves nothing.
- Edit a CI: change a value, save, see the new value and a new history line.
- CSV import: upload a good file, see the summary, find the new CIs in the
  list. Upload a file with bad rows: see which rows failed and why, and that
  nothing half-done was saved (if that is the rule the feature defines).
- Two people edit the same CI: the second save shows a conflict message, if
  the feature handles it.

### Later, if wanted

- A smoke test of the real production image (`deploy/Dockerfile`): start it
  with a PostgreSQL, open `/ui/`, check one page. This needs a container
  engine inside the CI job, so it is a separate decision.
- An accessibility scan (for example axe-core). This is one more dependency,
  so it is a separate decision too.

## Run time

- Building the UI: once per e2e test file, into a temporary folder (a few
  seconds; the build test in `tests/test_ui_checks.py` makes its own).
- Start of PostgreSQL and the API: a few seconds, once per run.
- Each test: about 0.5 to 2 seconds in headless Chromium.
- Goal: **phase 1 adds less than 1 minute** to `make check`, and the full
  suite stays under 3 minutes added when phase 2 is done. If it grows past
  that, we run tests in parallel (`pytest-xdist`), one database per worker.

## Steps to build it (after approval)

1. Pull request 1: the check image gets Playwright, Chromium and its system
   libraries; dependencies recorded in `docs/dependencies.md`; one smoke test
   (test 1 above) to prove the harness works in `make check` on the
   self-hosted runner.
2. Pull request 2: the other phase 1 tests.
3. Then: each create, edit or import pull request adds its own tests (phase 2).
4. An ADR records the choice of tool and the browser rules, once pull
   request 1 is green.

## Open questions for the owner

1. Do you agree with Playwright for Python inside `make check`?
2. Do you have an internal mirror for the Playwright browser download (like
   the one for npm)? If not, the image build downloads it from Microsoft's
   public CDN at build time only; the test run itself stays offline.
3. Which browsers do your users have (Chromium-based only, or Firefox too)?
   We start with Chromium.
4. Is it OK that the check image grows by about 200 MB?
