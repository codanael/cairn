# Delta for cmdb-core

## ADDED Requirements

### Requirement: Owners and criticality in the impact and the dependencies

Each item of `GET /cis/{id}/impact` and of `GET /cis/{id}/dependencies`
SHALL have its `criticality` (null when not set) and its `owners`: the
people and teams with the role `owner`, by name, each with id, kind and
name. They SHALL be read as the caller, in the same statement: an owner the
caller may not read SHALL be left out, and an item of another organization
SHALL stay only counted (`hidden`), with no name and no owner.

#### Scenario: AC1 owners of the impacted items

- **WHEN** a person of unit A asks for the impact of a shared server
- **THEN** each impacted item of unit A lists its owners and its
  criticality
- **AND** an owner who is a person of unit B is not listed, and the items of
  unit B are only counted
