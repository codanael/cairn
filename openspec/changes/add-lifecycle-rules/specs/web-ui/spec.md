# Delta for web-ui

## ADDED Requirements

### Requirement: Retired items in the list

The list of items SHALL leave retired and disposed items out, and a "Show retired items" box SHALL show them, kept in
the URL (`retired=show`).

#### Scenario: AC7 show retired

- **WHEN** a user searches items, one of them retired, then checks "Show retired items" and opens the retired one
- **THEN** it is first hidden, then listed, and its page shows "Retired"

### Requirement: Retired items in the relationship picker

The picker of "Add a relationship" SHALL leave retired and disposed items out, and a "Show retired items" box SHALL
offer them with their lifecycle state, so that a link to a retired item stays possible.

#### Scenario: AC7b pick a retired item

- **WHEN** a user chooses a relationship type, then checks "Show retired items" and picks a retired item
- **THEN** the retired item is first not offered, then offered as "Retired", and the relationship is added

### Requirement: Deleted items page and restore

A "Deleted items" page SHALL list the deleted items with class, organization, date, who and why, linked from the list
for users who may delete. The page of a deleted item SHALL offer "Restore" with a confirmation to those who may delete
items of its class in its organization, then say "The item is restored." and list the relationships the rules refused.
The history SHALL say "Restored".

#### Scenario: AC8 restore

- **WHEN** a user deletes an item with a reason, finds it on the "Deleted items" page and restores it
- **THEN** the row shows the reason, the item page says it is restored and offers Delete again

### Requirement: Lifecycle choices follow the rules

The item form SHALL offer, for an existing item, its current state and the states the rules of its class allow from
it; all states when there are no rules.

#### Scenario: AC9 form

- **WHEN** a class allows Active to Maintenance and to Retired, and a user edits an active item of it
- **THEN** the lifecycle choices are Active, Maintenance and Retired

### Requirement: Lifecycle rules on the data model page

The data model page SHALL show, for the selected class, its lifecycle rules or the class it follows, or that every
change is allowed; an administrator SHALL be able to set them with one box per change and remove them.

#### Scenario: AC10 data model

- **WHEN** an administrator sets rules on a class, then removes them
- **THEN** the page shows the rules and "The lifecycle rules are saved.", the history names the transitions added, and
  after the removal no rule is left
