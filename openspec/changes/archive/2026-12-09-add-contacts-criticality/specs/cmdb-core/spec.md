# Delta for cmdb-core

## ADDED Requirements

### Requirement: Business criticality

A CI SHALL have an optional business criticality: critical, high, medium or low. It SHALL be read, written, removed
(null) and kept in the history like the other fields, and the list SHALL filter on it. `criticality` SHALL be refused
as the code of an attribute.

#### Scenario: AC1 set, filter and remove

- **WHEN** an importer creates an application with criticality high, lists the CIs with criticality high or critical,
  and then sets it to null
- **THEN** the list contains it, the CI reads null after the change, and its history has both versions

### Requirement: Effective criticality

The effective criticality of a CI SHALL be the highest criticality among the CI and the CIs its failure impacts, with
the CI it comes from (the nearest, then by name). Only the CIs the caller may read SHALL count, and the answer SHALL
give the number of impacted CIs the caller may not read (`hidden_impacted`), as the impact does, so that a caller knows
the value may be too low.

#### Scenario: AC2 a server under a critical service

- **WHEN** a server runs an application that a critical business service depends on
- **THEN** the effective criticality of the server is critical, from that service

#### Scenario: AC3 a service of another unit

- **WHEN** a server of unit A also runs an application of unit B whose service is critical, and a product owner of
  unit A reads its effective criticality
- **THEN** it counts only the items of unit A and of shared organizations, names no item of unit B, and says that
  one impacted item is not counted (`hidden_impacted` is 1); an administrator gets critical and 0

### Requirement: Criticality in the CSV import

The CSV import SHALL take an optional `criticality` column; an empty value SHALL keep no criticality, and any other
value than the four levels SHALL be refused with the line number.

#### Scenario: AC4 a bad level

- **WHEN** a file has a row with criticality `urgent`
- **THEN** the import is refused, says which line and lists the four levels

### Requirement: Plan check (contacts criticality)

The effective criticality and the owned items SHALL be checked with `EXPLAIN` on the large seed, as a trusted caller
and as a scoped caller (role `cairn_scoped`).

#### Scenario: AC5 large seed

- **WHEN** the effective criticality of a data centre and of a server, and the owned items of a person, are read on
  the large seed
- **THEN** each answer comes in less than one second
