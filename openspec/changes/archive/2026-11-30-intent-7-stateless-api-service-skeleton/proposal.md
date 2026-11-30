# Stateless API service skeleton

## Why

Intent #7: Cairn needs a minimal API that runs as stateless pods on OpenShift
against an external PostgreSQL, is observable from the first line and has a
committed OpenAPI contract, so features land on a production-shaped base.

## What changes

- `cairn.app`, `cairn.config`, `cairn.db`, `cairn.telemetry`,
  `cairn.observability`: FastAPI app with `/healthz` and `/readyz`, env-only
  configuration, OpenTelemetry traces, metrics and JSON logs over OTLP/HTTP.
- `cairn.migrate`: `python -m cairn.migrate`, versioned SQL files in
  `src/cairn/migrations/`, advisory-locked.
- `cairn.openapi` and the committed `openapi.json`; a test fails on drift.
- `deploy/Dockerfile`, `deploy/requirements.txt`: hardened, non-root image.
- Runtime dependencies in `pyproject.toml`, `uv.lock`, `docs/dependencies.md`.

Out of scope: authentication (#12), Helm chart, business endpoints.

## Owner actions (protected files, not changed here)

1. `Makefile`: the project image is still not wired (see intent #6), so
   `make check` runs the kit's image, which lacks the runtime dependencies. The
   new tests then skip. Apply the wiring from intent #6:
   `export FACTORY_DOCKERFILE := ci/Dockerfile` and
   `FACTORY_CHECK_TARGETS := lint typecheck test`, with a `typecheck` target
   running `mypy --strict`.
2. `ci/Dockerfile` copies PostgreSQL from `/usr/pgsql-18`; the current
   `registry.access.redhat.com/hi/postgresql:18` has its binaries in
   `/usr/bin`, so the check image does not build. Not touched here.
3. Licences needing approval: psycopg (LGPL-3.0, named in ADR 0002) and
   certifi (MPL-2.0). Trivy was not available: scan `uv.lock` before merge.
