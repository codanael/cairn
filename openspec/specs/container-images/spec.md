# container-images Specification

## Purpose

TBD - created by archiving change intent-2-use-redhat-s-hardened-images. Update Purpose after archive.

## Requirements

### Requirement: Hardened base images

Every image built from a project Dockerfile or Containerfile SHALL start
from a Red Hat hardened image, from `scratch`, or from an earlier stage of
the same file.

#### Scenario: AC1 hardened base accepted

- **WHEN** a Dockerfile's `FROM` names an image under an allowed prefix
- **THEN** the base image check passes

#### Scenario: AC1 other base rejected

- **WHEN** a Dockerfile's `FROM` names an image outside the allowed prefixes
- **THEN** the base image check fails and names the file and line

#### Scenario: AC1 build argument resolved

- **WHEN** a `FROM` uses a build argument with a default value
- **THEN** the check validates the resolved image name
