# python-toolchain Specification

## Purpose

The Python toolchain and the check image: one `make check` that runs lint, strict types and tests the same way on a laptop and in CI.

## Requirements

### Requirement: Python gates

`make check` with the project image SHALL run `ruff check`, `ruff format --check`, `mypy --strict` and `pytest` on the Python package.

#### Scenario: AC1 gates pass on the package

- **WHEN** the gates run on `src/cairn`, `tests` and `ci`
- **THEN** ruff, ruff format and mypy strict report no problem

### Requirement: Throwaway PostgreSQL

A test that needs a database SHALL get a throwaway PostgreSQL 18 inside the check run, with no network access.

#### Scenario: AC2 PostgreSQL 18 available

- **WHEN** a test uses the `postgres` fixture
- **THEN** the server version is 18 and it listens on a unix socket only

### Requirement: Pinned hardened image

The project image SHALL start from an approved Red Hat hardened base and pin every tool version in a lock file.

#### Scenario: AC3 base and pins

- **WHEN** the image is built
- **THEN** every `FROM` is approved and tools install from `ci/requirements.txt` with hashes, exported from `uv.lock`

### Requirement: Dependencies recorded

Every locked dependency SHALL have an entry in `docs/dependencies.md` with licence and Trivy result.

#### Scenario: AC4 dependency entries

- **WHEN** a package is in `uv.lock`
- **THEN** `docs/dependencies.md` has a row for it

### Requirement: Owner wiring stated

The pull request SHALL state the exact `Makefile` and `FACTORY_DOCKERFILE` change the owner must apply.

#### Scenario: AC5 wiring in the change

- **WHEN** the pull request is opened
- **THEN** the change proposal contains the `Makefile` change and `FACTORY_DOCKERFILE`
