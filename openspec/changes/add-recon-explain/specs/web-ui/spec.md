# Delta for web-ui

## ADDED Requirements

### Requirement: Sources section of the item page

The item page SHALL have a "Sources" section that shows, for each field, the value, the source that gives it (or who
set it by hand), since when and the run. The claims that lost, with why they lost, SHALL be shown on demand. A user
who may change the item SHALL see Unlock on a field set by hand; after a confirmation, the field takes the value of the
next source and the page shows it. The section SHALL list the records of the sources linked to the item, with the raw
record on demand when the user may see it. The section SHALL be loaded on first use and SHALL not make the first
download grow beyond its budget.

#### Scenario: A field shows its source and the claims that lost

- **WHEN** an administrator opens an item whose CPU count is set by hand and claimed by a source
- **THEN** the section shows "Set by hand by olga" for the field, and on demand the claim of the source, its value and
  "priority 100 against 0"

#### Scenario: Unlock gives the value of the source

- **WHEN** the administrator presses Unlock on that field and confirms
- **THEN** the item shows the value of the source, and the field comes from the source

#### Scenario: A reader sees no Unlock and no raw record

- **WHEN** a user whose roles only read opens the item
- **THEN** the section shows the sources and the records, without Unlock and without raw record

### Requirement: Set by hand marks in the edit form

The edit form SHALL mark each field set by hand that a source also claims, say who set it and when, and name the
value the next source gives. A field that only people set SHALL get no mark, so the form stays quiet.
A user who may change the item SHALL see Unlock there; the field then takes the new value, and the other changes of
the form stay as typed.

#### Scenario: The form marks a field set by hand

- **WHEN** an administrator edits an item whose CPU count is set by hand and claimed by a source
- **THEN** the field shows "Set by hand by olga on" with the date, and "vCenter gives 16"
