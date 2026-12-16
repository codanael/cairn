# Delta for web-ui

## ADDED Requirements

### Requirement: Contacts and criticality on screen

The item page SHALL show the criticality as plain text, the effective criticality and the item it comes from when it
comes from another item, "Items of other organizations are not counted (N)" when N impacted items are hidden from
the user, and a Contacts section: each person or team with their role, linked to their page. A user who
may change the item SHALL add a person or a team found by name, with a role, and remove a contact after a
confirmation. Contact changes SHALL be in the history of the item. The form SHALL have a criticality field; the list
SHALL filter on criticality and show it. The person and team pages SHALL list their owned items.

#### Scenario: AC7 add a contact

- **WHEN** an importer opens an application, adds a person as technical owner, and removes it
- **THEN** the Contacts section lists the person with the role, then no longer lists it

#### Scenario: AC8 owned items

- **WHEN** a user opens the page of a team that supports two servers
- **THEN** the "Owned items" section lists the two servers with the role
