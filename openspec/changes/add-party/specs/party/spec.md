# Delta for party

## ADDED Requirements

### Requirement: Organizations as a tree

Organizations SHALL live in the schema `party`, not as CIs. An organization MAY belong to a parent organization.
The database SHALL refuse an organization under itself or under one of its sub-organizations, also when two moves
run at the same time, and a parent that is not an organization. Two active organizations under one parent SHALL NOT
share a name (case ignored). `GET /organizations/tree` SHALL give every organization depth first, siblings by name,
with its depth, parent, number of sub-organizations, active teams and active people. `GET /organizations/{id}` SHALL
give its ancestors (root first), sub-organizations and teams.

#### Scenario: AC1 tree and cycles

- **WHEN** an admin builds Group > IT > Infrastructure, then moves Group under Infrastructure or under itself
- **THEN** the tree lists Group, its children by name, then Infrastructure at depth 2; the moves are refused
  with 422 and a plain message; two opposite moves started at the same instant leave exactly one refused with
  422 (CMD01) and never fail with a deadlock; a move under an organization and its deactivation at the same instant
  never both succeed

### Requirement: Teams, people and memberships

A team SHALL belong to one organization. A person SHALL have a display name and MAY have an email, a directory
account (unique, case ignored), a Keycloak subject (unique), an external id, an organization and a manager (a person;
no cycle of managers). A membership SHALL link an active person to an active team as `member` or `lead`, once.
`GET /people/{id}` SHALL give the organization, manager, teams (with role) and the people they manage. `GET /people`
and `GET /teams` SHALL search by part of the name (case ignored, `%` and `_` literal), filter by organization, and
page.

#### Scenario: AC2 people and teams

- **WHEN** an admin adds a person with a manager to two teams, as lead in one
- **THEN** the person page shows both teams with the roles and the manager; the manager shows the person; adding the
  same member twice is 409; adding a member to an unknown team is 404; an unknown person as member, a manager cycle,
  a team as manager, or a person as organization is 422

### Requirement: Deactivate, never delete

`DELETE` on an organization, team or person SHALL deactivate it; nothing SHALL be deleted. Lists SHALL hide inactive
parties unless asked. An organization with active parties under it SHALL NOT be deactivated. Nothing new SHALL be
placed under, managed by or added to an inactive party. `PATCH` with `active: true` SHALL activate it again.

#### Scenario: AC3 deactivate

- **WHEN** an admin deactivates a person, then their organization while it has active parties, then after them
- **THEN** the person page says inactive and lists hide them; the first organization deactivation is 422; nothing is
  deleted from the table

### Requirement: History with change sets

Every insert, update and delete of a party or membership SHALL write a version (diff) with the change set of the
request (actor, subject, origin, reason, ticket). `GET /parties/{id}/history` SHALL give the versions of the party
and of its memberships, oldest first, with the names of the parties named in each diff. The party module SHALL read
change sets only through the view `cmdb.change_set_info` that the cmdb module publishes, with no foreign key to the
cmdb schema (ADR 0003).

#### Scenario: AC4 history

- **WHEN** a person is created, moved to an organization with a reason and a ticket, added to and removed from a
  team, then deactivated
- **THEN** the history lists five versions in that order with diffs, names and the change sets

### Requirement: Stale versions

`PATCH` of an organization, team, person or membership SHALL take an optional `row_version` and answer 409, writing
nothing, when the row changed since.

#### Scenario: AC5 row version

- **WHEN** a client sends a change with the version it read after someone else changed the row
- **THEN** the answer is 409 "changed by someone else" and the row keeps the other change

### Requirement: Rights

With sign-in on, only `admin` and `importer` SHALL write parties and memberships: the database SHALL refuse other
roles with `CMD03` (403, "your roles do not allow changing organizations, teams and people"). Every Cairn role SHALL
read them. Without roles in the transaction (sign-in off, trusted callers) nothing SHALL be checked.

#### Scenario: AC6 rights

- **WHEN** a product owner or a risk manager creates, changes or deactivates a party, or adds a member
- **THEN** the answer is 403 and nothing changes; both read the tree and people; an admin and an importer write

### Requirement: Personal data

Names, emails and searches SHALL NOT appear in logs, spans or metrics. The demo data SHALL use made-up names and
`.invalid` emails.

#### Scenario: AC7 telemetry

- **WHEN** a person is created, searched and a duplicate account refused
- **THEN** no log line or span holds the name, the email or the search text

#### Scenario: AC8 demo data

- **WHEN** the demo data is loaded twice
- **THEN** there are at least four organizations over three levels, three teams with members and five people, once
