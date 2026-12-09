# Delta for web-ui

## ADDED Requirements

### Requirement: Identifiers on the item screens

The item page SHALL list the identifiers (kind, value, source). The item form SHALL let the user add, change and
remove identifiers (a kind and a value per row) and SHALL send them only when they changed. A value refused by a rule
SHALL show the message of the server.

#### Scenario: AC9 item form and page

- **WHEN** a user creates a server with a serial number, then creates a second server with the same number in lower
  case
- **THEN** the item page lists the identifier; the duplicates page pairs the two servers with "Same serial number"

### Requirement: Uniqueness rules and duplicates pages

A "Uniqueness rules" page SHALL list the rules (class, value, scope) and the latest changes; administrators SHALL add
a rule (class, value, scope) and remove one, each with a reason. A "Possible duplicates" page, in the main menu, SHALL
list the pairs with their reasons, filtered by class, a page at a time. Both pages SHALL load with the catalog pages,
not in a chunk of their own.

#### Scenario: AC10 rules page

- **WHEN** an administrator adds a rule on the serial number of servers while two servers share one, then after one
  changes, adds it again, and a user then creates a third server with that number
- **THEN** the first try shows the shared value and the items; the second adds the rule; the third server is refused
  with "Serial number "..." is already used by the item ..."
