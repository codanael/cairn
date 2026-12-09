# Delta for web-ui

## ADDED Requirements

### Requirement: Reading by organization in the web UI

The Access page SHALL show whether reading by organization is on, and SHALL let an administrator turn it on (only
while the check of changes is on) or off. The history of access SHALL name these changes. With it on, a unit user
SHALL not see the items of other units in the list, in the search or by a direct link (the item is "not found").

#### Scenario: AC9 a unit user

- **WHEN** a product owner of Demo Finance opens the list, searches for an item of Demo Commerce, and opens its link
- **THEN** the list shows the items of Demo Finance and of the shared infrastructure only, the search finds nothing,
  and the detail says "This configuration item was not found."
