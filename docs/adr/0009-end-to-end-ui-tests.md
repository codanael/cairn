# ADR 0009: End-to-end UI tests

- Status: accepted
- Date: 2026-12-08

## Context

Nothing checks that a person can use the UI in a real browser. The owner
asked for end-to-end UI tests, so that merges are safe. The plan is in
[docs/e2e-ui-test-plan.md](../e2e-ui-test-plan.md). A browser needs system
libraries (atk, at-spi, some X11 libraries, libgbm) that the hardened image
repositories (ADR 0005) do not have.

## Decision

- **Playwright for Python, run by pytest.** The tests reuse the existing
  fixtures (throwaway PostgreSQL, the app factory) and find elements by role
  and label.
- **The browser comes from the official Playwright image**
  (`mcr.microsoft.com/playwright`), pinned by version and digest, chosen by
  the owner on 2026-12-08. It is never a base image of ours: `ci/e2e` runs it
  as a browser server. ADR 0005 still holds for every image we build.
- **A separate CI job runs `ci/e2e`.** The tests run in the check image, in
  the network namespace of the browser container, so the browser opens the
  app on `127.0.0.1`. `make check` skips them, because the check image has
  no browser.
- Every request of the browser to another host than the app fails the test.

## Consequences

- The e2e job needs the Playwright image and the npm registry, or internal
  mirrors of them (`CAIRN_PLAYWRIGHT_IMAGE`, `npm_config_registry`).
- The browser image and the `playwright` package must keep the same
  major.minor version; `tests/test_e2e_ci.py` checks it.
- The job is `e2e` in `.github/workflows/ci.yml`, added at the owner's
  request (CI is a protected path, CONSTITUTION rule 4).
