# web-ui Specification

## Purpose

TBD - created by archiving change intent-25-see-cis-and-their-relationships-in-a-rea. Update Purpose after archive.

## Requirements

### Requirement: CI list page

`/ui/` SHALL show the CI list: a search box by name, a class filter, a table (name, class, lifecycle, last update)
and paging. `/` SHALL redirect to `/ui/`.

#### Scenario: AC4 list

- **WHEN** a user opens `/ui/`
- **THEN** the table, the search box and the class filter are shown, and `/` redirects to `/ui/`

### Requirement: CI detail page

`/ui/cis/{id}` SHALL show the name, class, lifecycle, dates, attributes as a key/value list, relationships grouped by
type and direction with each related CI linked to its own page, and the history (when, what, by whom, reason).

#### Scenario: AC5 attributes

- **WHEN** a user opens the detail page of a CI
- **THEN** name, class, lifecycle, dates and attributes are shown

#### Scenario: AC6 relationships

- **WHEN** the detail page is shown
- **THEN** relationships are grouped under labels such as "runs on" and "is used by", each related CI a link

#### Scenario: AC7 history

- **WHEN** the detail page is shown
- **THEN** each version lists when, what changed, by whom and the reason

### Requirement: Deep links and errors

Any `/ui/...` URL SHALL show the same page after a browser reload. An unknown CI id or an API failure SHALL show a
clear message, never a blank page.

#### Scenario: AC8 reload

- **WHEN** a browser reloads `/ui/cis/{id}`
- **THEN** the server answers with `index.html` and the same page appears

#### Scenario: AC9 messages

- **WHEN** the CI does not exist or the API fails
- **THEN** a message says so

### Requirement: Create and edit configuration items

`/ui/cis/new` SHALL create a CI: class (concrete classes only), name, lifecycle, and one field per attribute of the
class with a control that fits its type. `/ui/cis/{id}/edit` SHALL change the name, lifecycle and attributes, send
only what changed, and send the version it read. Each change SHALL ask for the person's name (remembered in the
browser until sign-in exists), a reason and a ticket, all optional. Adding or removing a relationship and
deleting a CI ask for the same.

#### Scenario: AC14 create

- **WHEN** a user fills the form of a new CI and saves
- **THEN** the CI is created with its attributes and its page opens

#### Scenario: AC15 field errors

- **WHEN** a field has a value of the wrong type, or the name is empty
- **THEN** the field says what is wrong and nothing is sent

#### Scenario: AC16 someone else changed the item

- **WHEN** the CI changed since the edit form was opened
- **THEN** the API answers 409, nothing is overwritten and the form says so

### Requirement: Delete a configuration item

The detail page SHALL delete a CI after a confirmation. The CI and its history stay in the database.

#### Scenario: AC17 delete

- **WHEN** a user confirms the deletion
- **THEN** the CI is deleted with the given reason and the list opens

### Requirement: Add and remove relationships

The detail page SHALL add a relationship of a type that a rule allows for the class of the CI, to a CI found by
name in the allowed class, and SHALL remove a relationship after a confirmation.

#### Scenario: AC18 add a relationship

- **WHEN** a user chooses a relationship type, finds a CI and adds it
- **THEN** the relationship is created in the right direction and the page shows it; items already linked by that
  type are not offered

#### Scenario: AC19 remove a relationship

- **WHEN** a user confirms the removal of a relationship
- **THEN** it is deleted and its history is kept

### Requirement: Writes in one place

Only the API service of the UI SHALL call the write operations of the API.

#### Scenario: AC20 writes in one place

- **WHEN** the UI sources are scanned
- **THEN** no file other than the API service calls a write operation

### Requirement: Import from a CSV file

`/ui/import` SHALL send a CSV file of CIs or of relationships to be checked, show what each row would do with the
errors first, and offer to import only after a check without errors. The import SHALL ask for the change details like
any other change.

#### Scenario: AC29 check then import

- **WHEN** a user chooses a file and checks it, and no row has an error
- **THEN** the page shows what each row does and an import button; after the import, each new item links to its page

#### Scenario: AC30 errors

- **WHEN** the check finds errors
- **THEN** they are listed first, by line, and nothing can be imported
