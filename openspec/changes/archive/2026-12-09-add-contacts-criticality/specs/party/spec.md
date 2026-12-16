# Delta for party

## ADDED Requirements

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
