# Delta for cmdb-core

## ADDED Requirements

### Requirement: List CIs

`GET /cis` SHALL return a page of CIs that are not deleted, sorted by name, with the total count. Query parameters:
`q` (case-insensitive part of the name), `class` (a class and all its subclasses), `limit` (default 50, max 200) and
`offset` (default 0). The query SHALL be one SQL statement that uses an index for the name search.

#### Scenario: AC1 page, search and class filter

- **WHEN** `GET /cis?q=bill&class=application&limit=2` is called
- **THEN** the answer holds at most 2 matching items sorted by name, and the total of all matches

#### Scenario: AC1 limits

- **WHEN** `limit` is above 200 or `offset` is negative
- **THEN** the answer is 422

### Requirement: Relationships of a CI

`GET /cis/{id}/relationships` SHALL return the relationships of the CI in both directions, not deleted, each with its
type, its direction and the other CI as a `CIRef`.

#### Scenario: AC2 both directions

- **WHEN** a CI is the source of one relationship and the target of another
- **THEN** the answer holds one `outgoing` and one `incoming` entry, each with the other CI

### Requirement: List classes

`GET /classes` SHALL return the classes of the metamodel with code, label and parent.

#### Scenario: AC3 classes

- **WHEN** `GET /classes` is called
- **THEN** every class is listed, parents before children

### Requirement: Demo data

`python -m cairn.demo` SHALL load a small fictional estate of about 30 CIs named `demo-...` over 2 datacenters, with
relationships. Running it again SHALL create no duplicates. The Helm chart SHALL run it after the migrations only when
`demoData.enabled` is true (default false).

#### Scenario: AC13 idempotent load

- **WHEN** the demo job runs twice
- **THEN** the second run creates no CI and no relationship
