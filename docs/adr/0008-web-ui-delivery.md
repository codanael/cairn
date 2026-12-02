# ADR 0008: Web UI delivery

- Status: accepted
- Date: 2026-12-02

## Context

Cairn needs a first web UI (intent #25). ADR 0002 chose Angular with a client
generated from the OpenAPI spec. We still have to decide how the UI is built,
served and checked, on-prem and with hardened images (ADR 0005).

## Decision

- **One image, one origin.** The API image serves the built UI as static files
  under `/ui/` (`cairn/ui.py`). No CORS, no second service, no CDN. `/`
  redirects to `/ui/`. Any `/ui/...` path that is not a file returns
  `index.html`, so deep links survive a reload. `index.html` is not cached;
  files with a content hash in their name are cached for a year.
- **Node.js only at build time.** `deploy/Dockerfile` builds the UI in a
  `hi/nodejs:24-builder` stage and copies the `browser` output into the Python
  runtime image, which has no Node.js.
- **Generated client.** `npm run api:generate` (`@hey-api/openapi-ts`) writes
  `ui/src/app/api` from the committed `openapi.json`. The result is committed,
  and a check fails when it is out of date.
- **Checks in `make check`.** The check image has Node.js and the UI's npm
  packages (installed at image build time: the check run has no network).
  `ci/ui-package.json` and `ci/ui-package-lock.json` are copies of the files in
  `ui/`; a test fails when they differ. Lint, unit tests and the build run as
  tests in `tests/test_ui_checks.py`, because the `Makefile` is protected.
- **Configurable npm registry.** `npm_config_registry` (a build argument of both
  images, or an `.npmrc`) points to an internal mirror. The lock file keeps
  the public host; npm replaces it with the configured registry.

## Consequences

- The API image grows by the UI bundle (a few hundred kilobytes).
- A change to `ui/package.json` needs `cp ui/package*.json ci/ui-package*.json`
  (the file names get a `ui-` prefix).
- The UI is open, like the API, until sign-in exists (ADR 0007).
