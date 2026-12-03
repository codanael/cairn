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

### Requirement: Read only

The UI SHALL have no button or form that changes data.

#### Scenario: AC10 read only

- **WHEN** the UI sources are scanned
- **THEN** they contain no write call to the API, no form and no button
