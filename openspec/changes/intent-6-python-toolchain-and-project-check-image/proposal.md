# Python toolchain and project check image

## Why

Intent #6: `make check` only lints docs. Cairn needs its real gates (ruff,
strict mypy, pytest on PostgreSQL 18) in one pinned image, so every later
intent is checked the same way locally and in CI.

## What changes

- `pyproject.toml`, `uv.lock` (uv), empty `cairn` package under `src/`.
- `ci/Dockerfile` on Red Hat hardened images (ADR 0005), `ci/requirements.txt`
  (hashed export of `uv.lock`), `ci/entrypoint.py`.
- `tests/conftest.py`: `postgres` fixture, a throwaway PostgreSQL over a unix
  socket (no network).
- `docs/dependencies.md` entries with licence and Trivy result.

Out of scope: application code, Angular tooling.

## Owner action: wire the gates (protected files)

Apply to `Makefile`:

<!-- pyml disable md010,md012 -->

```make
FACTORY_CHECK_TARGETS := lint typecheck test
export FACTORY_DOCKERFILE := ci/Dockerfile

.PHONY: lint typecheck test

lint:
	yamllint --strict .
	pymarkdown --config .pymarkdown.json scan -r --exclude .git --exclude .factory .
	ruff check src tests ci
	ruff format --check src tests ci

typecheck:
	mypy --strict

test:
	pytest -q tests
```
<!-- pyml enable md010,md012 -->

`FACTORY_DOCKERFILE := ci/Dockerfile` replaces the commented line. CI
must keep `FACTORY_CHECK_NETWORK=none` (the default).

## Open points

Licences needing owner approval (ADR 0004): yamllint (GPL-3.0), shellcheck-py
(wraps GPL-3.0 shellcheck), pathspec (MPL-2.0). The base image names
`hummingbird/python:3.14` and `hummingbird/postgresql:18` and the PostgreSQL
path `/usr/pgsql-18` are assumptions to verify.
