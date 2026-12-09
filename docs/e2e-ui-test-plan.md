# Plan: end-to-end UI tests

- Status: approved by the owner on 2026-12-08; step 1 is built. The owner
  chose a separate CI job with the Playwright image for the browser.
- Date: 2026-12-08

## Goal

When a pull request is green, we want to know that a person can still use the
UI in a real browser: open the list, search, open a CI, follow a link, and
soon create, edit and import CIs. Today the checks test the API and the
Angular code in parts (unit tests in jsdom). Nothing opens the real UI,
served by the real API, on a real PostgreSQL. This plan fills that gap.

Phases 1 and 2 are built: `tests/test_e2e_ui.py` (read) and
`tests/test_e2e_edit.py` (write). The `e2e` CI job runs them with `ci/e2e`.
`tests/test_e2e_sign_in.py` runs the app with sign-in on, and a stub OIDC
issuer on a second port of 127.0.0.1, for these tests only. The issuer is
another origin, as in production, so the browser calls it with CORS. There,
the browser may reach exactly the app and the stub issuer.
`tests/test_e2e_rights.py` reuses that harness for rights per class
(roadmap 1.3), `tests/test_e2e_api_log.py` for the API log (roadmap
1.4), and `tests/test_e2e_party.py` for organizations, teams and people
(roadmap 2.1 and 2.2). `tests/test_e2e_tenancy_org.py` reuses the harness of
`tests/test_e2e_edit.py` for the owner organization of a CI (roadmap 2.7),
and `tests/test_e2e_metamodel.py` for the data model page (roadmap 3.1).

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
- When the plan was written, the UI was read-only: list with name search and
  class filter, CI detail with attributes, relationships and history, and a
  "not found" page. Create, edit, delete and CSV import came next; phase 2
  covers them.

## Decision 1: the tool

We recommend **Playwright for Python**, driven by **pytest**.

| Option | For | Against |
|---|---|---|
| Playwright for Python (recommended) | Same runner as all other tests (pytest). Reuses the `postgres` fixture and the app factory. Data setup in plain SQL, like the other tests. Auto-wait, so few flaky tests. Apache-2.0. | Playwright supports Debian and Ubuntu officially, not our hardened Red Hat image, so the browser runs in the official Playwright image (Decision 2). |
| Playwright for TypeScript (`@playwright/test`) | Same language as the UI. Best tooling (trace viewer, code generator). | A second test runner. It must start PostgreSQL and the API by itself, so we write the setup twice. Same browser problem. |
| Cypress | Known by many people. | Runs only in a browser it controls, weaker for multi-page flows. Some features are paid cloud services. We do not want that on-prem. |
| Selenium | Mature, many browsers. | No auto-wait: more sleeps, more flaky tests. More code for the same test. |

New dependencies, recorded in `docs/dependencies.md` with a Trivy scan, as
ADR 0004 asks: `playwright` (Apache-2.0) and its one transitive package
`greenlet` (MIT and PSF-2.0). We do not use `pytest-playwright`: a few lines
of our own fixtures do the same, with fewer packages. They are development
tools only: they are never in the runtime image.

## Decision 2: where the browser comes from

We first tried to put Chromium in the check image. Its libraries (atk,
at-spi, some X11 libraries, libgbm) are not in the hardened image
repositories. The owner chose (2026-12-08) to keep the check image as it is
and to take the browser from the official Playwright image instead
(`mcr.microsoft.com/playwright`, Ubuntu, with Chromium and its libraries),
in a separate CI job.

- `ci/e2e` starts a Playwright browser server (`playwright run-server`) in
  that image, pinned by version and digest. Its major.minor version must
  match the `playwright` package in `uv.lock`; `tests/test_e2e_ci.py`
  checks it.
- The check image only gets `libatomic`, for the Node.js runtime inside the
  `playwright` Python package.
- `CAIRN_PLAYWRIGHT_IMAGE` and `npm_config_registry` point `ci/e2e` to
  internal mirrors. The browser container fetches the `playwright` npm
  package once at start.
- Only Chromium at first. The same image also has Firefox and WebKit, so we
  can add them later if users need them (see open questions).

## Decision 3: how the tests run

- Test files `tests/test_e2e_*.py`. `make check` skips them: the check image
  has no browser.
- The e2e CI job runs `ci/e2e`. It starts the browser container, then runs
  the tests in the check image (`ci/in-container`) inside the browser
  container's network namespace. So the browser opens the app on
  `127.0.0.1`, and the tests reach the browser on `127.0.0.1:3000`
  (`CAIRN_E2E_WS`). When `CAIRN_E2E_WS` is set, a missing browser is a
  failure, never a skip.
- The job is `e2e` in `.github/workflows/ci.yml`, on the same self-hosted
  runners as `check`. The owner asked for it on 2026-12-08.
- Fixtures, once per test file (Playwright must stop before other test files
  run their own event loop):
  1. build the UI once (`npm run build`, into a temporary folder);
  2. start the throwaway PostgreSQL, apply the migrations, load the demo data;
  3. start the API with uvicorn on `127.0.0.1` and a free port, in a
     background thread, with the built UI;
  4. give each test a fresh browser page on `http://127.0.0.1:<port>/ui/`.
- On your machine: run `ci/e2e` (tested with docker; podman should work
  but is untested). Or, without containers: `npm ci` in `ui/`,
  `uv sync`, `uv run playwright install chromium-headless-shell`, then
  `uv run pytest tests/test_e2e_ui.py` (with `PG_BIN` set). Set
  `CAIRN_E2E_BROWSER` to use another Chromium binary.
- No external calls: a route rule makes every request of the browser to
  another host than the app fail, and the test fails with it (this also
  guards the on-prem rule).

## Decision 4: test data

- Read tests use the demo estate (`demo_data.sql`). It is small, fixed, and
  every name starts with `demo-`.
- Tests that need more rows (for example paging, more than 50 CIs) add them
  with their own SQL, with names like `e2e-<test name>-<n>`.
- Write tests (create, edit, delete, import) live in their own file,
  `tests/test_e2e_edit.py`, so they get their own database (the fixtures are
  per file), and the read tests never see what they write. Each write test
  uses names that start with `e2e-` and its own word, so the write tests do
  not see each other's items either. Order of tests does not matter.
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
3. The class filter keeps only CIs of that class.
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

### Phase 2: create, edit, delete and CSV import (built, `tests/test_e2e_edit.py`)

Rule for every UI pull request from now on: **a new screen or flow comes with
its end-to-end test in the same pull request.**

- Create a CI: fill the form, save, land on the new CI, see it in the list.
- Validation: a missing or wrong value shows a message next to the field and
  saves nothing.
- Edit a CI: change a value, save, see the new value and a new history line.
- CSV import: upload a good file, see the summary, find the new CIs in the
  list. Upload a file with bad rows: see which rows failed, and that nothing
  was saved.
- Two people edit the same CI: the second save shows a conflict message and
  saves nothing.
- Save without a change: the form says there is nothing to save.
- Delete a CI after a confirmation (Cancel keeps it).
- Add a relationship from the detail page, then remove it.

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
- Goal: the e2e job takes **less than 5 minutes** in phase 1 (most of it is
  starting the containers and building the UI), and `make check` does not
  get slower. If the job grows past 10 minutes, we run tests in parallel
  (`pytest-xdist`), one database per worker.

## Steps to build it

1. Pull request 1: the harness, one smoke test (test 1 above) and `ci/e2e`.
   Pull request 2 adds the e2e job to the CI file.
2. Next pull request: the other phase 1 tests.
3. Then: each create, edit or import pull request adds its own tests (phase 2).
4. ADR 0009 records the choice of tool and where the browser comes from.

## Open questions for the owner

1. Do you have internal mirrors for the Playwright image and the npm
   registry? `ci/e2e` uses the public ones by default.
2. Which browsers do your users have (Chromium-based only, or Firefox too)?
   We start with Chromium.
