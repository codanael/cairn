# Delta for reconciliation

## ADDED Requirements

### Requirement: Links from a record to an item

Cairn SHALL keep links between a record of a source and an item, with a
role from the list `record_link_role`, how the link was made, who made it
and when. A record SHALL link to several items. A person SHALL link
records by hand, unlink them, and mark a link wrong, which keeps a
refusal; a new link by hand SHALL remove the refusal. Every change of a
link or a refusal SHALL have a version with its change set.

#### Scenario: AC1 link, search, unlink

- **WHEN** a person links a repository record to two components, searches
  the source, ignores another record and unlinks a link as wrong
- **THEN** both links are listed with their role, the search marks the
  record as linked to both, the records to link leave out the linked and
  the ignored records, the refusal is listed, and the history has the
  versions with the reason

#### Scenario: AC2 an application

- **WHEN** a component of an application and an instance of that
  component have links
- **THEN** the links of the application list both, each with its item

### Requirement: Rights and tenancy of links

Linking, unlinking and refusing SHALL need the right to change the item
(class right `update`, write access to its organization) and, to link, a
record the caller reads (CMD03 or CMD01, checked by triggers). A link
SHALL be visible when its item is; its record only to those who read the
records of its source; a search SHALL never name an item the caller may
not read.

#### Scenario: AC3 several units

- **WHEN** an administrator links a record of the IT source to a shared
  component, and a unit reads that component
- **THEN** the unit sees the link and its key but not the record, cannot
  unlink it (403), cannot link a record of the IT source (422), links a
  record of its own source to its own instance, and another unit sees
  none of it (404)

#### Scenario: AC4 direct writes

- **WHEN** a link is written in SQL without a change set, or with a forged
  key, or its item is changed
- **THEN** the write without a change set is refused, the key is the
  record's, and the change of item is refused

#### Scenario: AC5 many records

- **WHEN** a source has 5,000 records
- **THEN** a search and the first page of records to link answer within
  5 seconds
