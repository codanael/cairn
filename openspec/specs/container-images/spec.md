# container-images Specification

## Purpose

TBD - created by archiving change intent-2-use-redhat-s-hardened-images. Update Purpose after archive.

## Requirements

### Requirement: Hardened base images

Every container image built for Cairn SHALL start from a Red Hat hardened
image listed in `ci/approved-base-images.txt`.

#### Scenario: AC1 approved base accepted

- **WHEN** a Dockerfile's `FROM` lines all use an approved registry prefix
- **THEN** the check passes

#### Scenario: AC1 other base rejected

- **WHEN** a Dockerfile uses a base outside the approved prefixes, or an unresolved variable
- **THEN** the check fails and names the file and line

#### Scenario: AC1 multi-stage aliases

- **WHEN** a `FROM` refers to an earlier build stage or `scratch`
- **THEN** it is accepted

#### Scenario: AC1 repository scan

- **WHEN** `make test` runs
- **THEN** every project Dockerfile or Containerfile (outside `.factory/`) is checked
