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

### Requirement: The data of the scope is guarded

While the write scope is checked, a caller with roles but without `admin` SHALL NOT give a person a Keycloak subject,
change or remove it, make a person with a subject active again, add or remove a member of a team that holds a grant,
or make such a team active again (CMD03, 403). A person, a team or an organization with grants SHALL NOT be deleted
(CMD01) until its grants are removed. An inactive person or team SHALL have no scope. The party module SHALL check
this through the functions the cmdb module publishes (`rights.party_has_grants`, `rights.organization_granted`,
`rights.scope_checked`).

#### Scenario: AC7 an importer cannot widen their scope

- **WHEN** an importer with a write grant on Shop adds themselves to a team with a grant, removes a member of it,
  changes the sign-in subject of a person, or creates a person with a sign-in subject
- **THEN** each change is refused with 403; renaming a person and adding a member to a team without grants work; an
  administrator may add the member

#### Scenario: AC7 grants keep their grantee and organization

- **WHEN** a person, team or organization with grants is deleted in SQL; a person and a team with grants are
  deactivated
- **THEN** the delete is refused with "this organization, team or person has access grants: remove them first"; the
  deactivated person and the members of the deactivated team can no longer write
