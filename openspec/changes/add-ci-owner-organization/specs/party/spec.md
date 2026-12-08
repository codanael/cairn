# Delta for party

## ADDED Requirements

### Requirement: Organizations for tenancy

The party module SHALL publish, for other modules, the view `party.organization_info`, the functions
`party.organization_subtree`, `party.organization_name`, `party.check_owner` and `party.default_organization`, and
keep the default owner organization in `party.setting`. An organization SHALL have a `shared_read` flag (false by
default, only for organizations): every tenant may read its CIs once read isolation exists. A new organization's
history SHALL NOT show the flag while it is off.

#### Scenario: AC9 shared flag

- **WHEN** a team or a person is given `shared_read` in SQL
- **THEN** the database refuses it
