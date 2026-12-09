# Delta for cmdb-core

## ADDED Requirements

### Requirement: Write scope by organization

A grant SHALL give a person, a team or a machine client (its Keycloak subject) the level `read`, `write` or
`overseer` on an organization and every organization under it; `overseer` SHALL give the same access as `write`.
A signed-in caller SHALL be the active person whose Keycloak subject is the token's `sub`, with the grants of that
person, of the active teams they are in, and of the subject itself. When the check is on, a caller with roles SHALL
create, change, delete or restore only CIs of organizations their write grants cover, and SHALL move a CI only between
two such organizations; the `admin` role SHALL write everywhere. A refused write SHALL raise CMD03 (403) with a message
that names no organization. The rights per class SHALL still apply. Sign-in off and callers without roles (the
worker, migrations, the demo loader) SHALL NOT be checked. When the check is off, every caller SHALL write as before.

#### Scenario: AC1 a unit changes only its own items

- **WHEN** a product owner with a write grant on Retail changes, moves or deletes a CI of Health, moves a CI of
  Retail to Health, or creates a CI in IT
- **THEN** each write is refused with 403 and "you have no write access to the organization of this item" (or "...
  you chose", "... of the new item"); changing and deleting their Retail CI works

#### Scenario: AC1 the owner of a new item

- **WHEN** a caller with one write grant creates a CI without an organization; an overseer of two organizations does
  the same; a caller without a grant does the same
- **THEN** the first CI belongs to the organization of the grant; the second is refused with 422 ("choose the
  organization"), then works with an organization; the third is refused with 403

#### Scenario: AC8 a grant under another grant

- **WHEN** a caller with a write grant on Retail and an overseer grant on Shop (under Retail) creates a CI without an
  organization
- **THEN** the CI belongs to Retail: a grant covered by another of the caller's write grants is not a second choice

#### Scenario: AC9 restore and relationship import outside the scope

- **WHEN** a writer of Retail restores a deleted CI of Health, or applies a relationship CSV with a row between
  Retail and Health
- **THEN** the restore is refused with CMD03; the import is not applied (422) and the row is an error

#### Scenario: AC2 overseers, subtrees, teams, machines and administrators

- **WHEN** an overseer of Retail and Health, a writer of Retail on a CI of Shop (under Retail), a member of a team
  with a grant, a machine client with a grant on the root, and an administrator without a grant write
- **THEN** each write inside the scope works, a team member removed from the team is refused, a machine client
  without a grant is refused

### Requirement: Links across organizations

A relationship SHALL need write access to the organization of one end and read access to the other, for a new
relationship, a change of its ends (old and new ends) and a delete. Read access SHALL be any grant, or an organization
marked `shared_read`. Relationships deleted with their CI SHALL NOT be checked again.

#### Scenario: AC3 shared infrastructure

- **WHEN** a writer of Retail links a Retail application to a database of the shared IT department, then to an
  application of Health, and a writer of Health deletes the first link
- **THEN** the first works; the second and the third are refused with 403

### Requirement: CSV import inside the write scope

The CI import SHALL report, as row errors, a new or changed item outside the caller's write scope (old and new
organization of a move) and a new item without an organization when the caller has several write grants; a new item
without an organization SHALL get the caller's only write grant. The relationship import SHALL report links outside the
scope as row errors.

#### Scenario: AC4 CSV

- **WHEN** a writer of Retail checks a file that changes a Retail item, creates an item without an organization,
  changes a Health item, creates an item in Health and moves a Shop item to Health
- **THEN** the first two rows are fine (the new item goes to Retail) and the last three are errors that say why

### Requirement: Grants are data with history

Grants SHALL be stored in the database, one per grantee and organization, for active people and teams on active
organizations. Only an administrator SHALL change grants and the switch (CMD03 otherwise, also in SQL). Every change
SHALL be kept with its change set. `GET /grants/history` SHALL give the changes of grants and of the switch, newest
first, with who and why.

#### Scenario: AC5 history of grants

- **WHEN** a product owner tries to give a grant; an administrator gives one with a reason, gives it again, changes
  its level, changes it with an old `row_version`, removes it and turns the check on
- **THEN** the product owner gets 403, the second grant 409, the stale change 409; the history lists the switch, the
  removal, the change and the new grant, with the actor and the reason

### Requirement: The check is a switch

The check SHALL be off after the migration and SHALL be turned on and off by an administrator (`PUT /write-scope`).
Roles set without a resolved scope SHALL be refused every write while it is on. `GET /me/organizations` SHALL give
whether it is on, whether the caller writes everywhere, the owner of a new item without a choice, and each active
organization the caller may read or write with the highest level.

#### Scenario: AC6 nothing changes for others

- **WHEN** the check is on and a client writes with sign-in off, or in SQL without roles; then the check is off and a
  product owner without grants writes
- **THEN** every write works, and a new CI without an organization gets the default organization
