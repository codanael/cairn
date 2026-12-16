# party Specification

## Purpose

Organizations, teams and people, kept apart from configuration items, and the contacts that link them to items.

## Requirements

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

### Requirement: Organizations for tenancy

The party module SHALL publish, for other modules, the view `party.organization_info`, the functions
`party.organization_subtree`, `party.organization_name`, `party.check_owner` and `party.default_organization`, and
keep the default owner organization in `party.setting`. An organization SHALL have a `shared_read` flag (false by
default, only for organizations): every tenant may read its CIs once read isolation exists. A new organization's
history SHALL NOT show the flag while it is off.

#### Scenario: AC9 shared flag

- **WHEN** a team or a person is given `shared_read` in SQL
- **THEN** the database refuses it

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

### Requirement: Parties follow the read scope

When read isolation is on, a scoped caller SHALL see an organization when it is in their read scope or under an
organization their grants cover; a team or a person when its organization is in their read scope; a person of no
organization; their own person and teams. A membership SHALL be visible when its team and its person are, and a
version of the history when every party it is about is and the organizations it belonged to when it was written are
in the read scope (the caller's own versions always); the version that moved a party in from a hidden organization
SHALL show no old values. An organization whose parent is hidden SHALL be a root of the
tree, a hidden parent or manager SHALL be null, and the ids of hidden parties SHALL be null in the history.

#### Scenario: AC1 the leak suite covers the parties

- **WHEN** a product owner of unit A reads the tree, the lists, the details and the history of people, teams and
  organizations, also with the ids of unit B
- **THEN** no name or id of unit B or of the parent organization appears, and the parties of unit B answer 404

#### Scenario: AC2 party history after a move

- **WHEN** an administrator moves a person of unit B to unit A, and an importer of unit A reads their history
- **THEN** the versions written while the person belonged to unit B, and their memberships of that time, are not
  listed, and the move shows no old values

### Requirement: Organizations are managed by administrators

While the check of writes is on, only an administrator SHALL create, change or delete an organization (CMD03, 403):
a move in the tree changes the scope of grants. A duplicate account or directory id of a person SHALL answer 409
without the value.

#### Scenario: AC3 an importer moves an organization

- **WHEN** an importer of unit A moves the shared organization under their own, detaches their own to the root,
  renames it (to a name taken elsewhere or to a free one) or creates an organization
- **THEN** each answer is 403 with the same message, nothing changes, and an administrator can do all of it

### Requirement: Contacts with a role on a CI

A person or a team SHALL have a role on a CI. The roles SHALL be data (`party.contact_role`) and only an active role
SHALL be given. A contact SHALL be an active person or team, each role once per party and CI. Its role and reason MAY
change; a contact SHALL never move to another CI or party, and SHALL be removed with a soft delete. Every version SHALL go to the party
history with the change set of the request.

#### Scenario: AC1 add, change and remove a contact

- **WHEN** an importer adds a team as support team of an application, changes its role to technical owner, and
  removes it
- **THEN** the contacts of the application list the team while it is there, and the history of the contacts shows
  the three versions with the name of the team

#### Scenario: AC2 bad contacts are refused

- **WHEN** a client adds an unknown role, a role no longer used, an organization, an inactive person, the same role
  twice, or moves a contact to another CI in SQL
- **THEN** each is refused (422, 409 for the same role twice) and nothing changes

### Requirement: Changing contacts is changing the CI

Adding, changing or removing a contact SHALL need the class right `update` on the CI and write access to its
organization. The contacts of a deleted CI SHALL not change.

#### Scenario: AC3 rights and scope

- **WHEN** an importer without write access to the organization of a CI, or without the right to update its class,
  adds a contact
- **THEN** the answer is 403 and nothing changes

#### Scenario: AC3b changes at the same time

- **WHEN** a contact is added while another transaction deletes the CI, or makes the person inactive, and commits
  first
- **THEN** the contact waits for that transaction and is refused; no contact is added to a deleted CI or an inactive
  person

### Requirement: Contacts follow the read scope

When read isolation is on, a contact SHALL be visible when its CI and its person or team are visible. A hidden CI or
party SHALL be unknown, as an id that does not exist.

#### Scenario: AC4 a contact of another unit

- **WHEN** a product owner of unit A reads the contacts of a CI of unit B, the items owned by a person of unit B, or
  the items owned by a provider team of a shared organization
- **THEN** the first two answer 404, and the third lists only the items of unit A and of shared organizations

### Requirement: Owned items

The items where a person or a team has a role SHALL be listed with the role, the criticality of the item, and, for a
person with `include_teams`, the team the role comes through.

#### Scenario: AC5 items of a person through their team

- **WHEN** a person is in a team that supports an application, and owns another one
- **THEN** their owned items with teams list both, the first through the team
