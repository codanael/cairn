# Delta for party

## ADDED Requirements

### Requirement: People and teams for grants

The party module SHALL publish, for other modules, the view `party.grantee_info` (people and teams) and the functions
`party.parties_of_subject(subject)` (the active person with that Keycloak subject and their active teams) and
`party.check_grantee(party)` (CMD01 unless an active person or team).

#### Scenario: AC5 a grant to an organization

- **WHEN** an administrator gives access to an organization instead of a person or a team, or to an unknown id
- **THEN** the API answers 422 with "access is given to a person or a team, not to an organization" or "unknown
  person or team"
