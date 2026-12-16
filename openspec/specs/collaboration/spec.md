# collaboration Specification

## Purpose

Collaboration on an item (module `collab`, ADR 0067): notes and web links, whose rights and tenancy follow the item.

## Requirements

### Requirement: Notes on an item

An item SHALL have notes: Markdown texts of 1 to 20,000 characters, newest
first, each with its author and time. A note SHALL never change. The
author SHALL come from the change set of the write, never from the input.
Whoever may read the item and has its organization in their scope (a grant
of any level that covers it, write access to it, or no scope check) SHALL
be able to add a note, also with a read-only role; an organization read
only because it is shared SHALL NOT be enough (403).

#### Scenario: AC1 a writer and a reader add notes

- **WHEN** a writer of unit A adds a note on an item of A, and a person with
  the role `rssi` and a read grant on A adds one too
- **THEN** both answer 201 with the author of the token, the list shows them
  newest first with `may_add` true, and the same reader gets 403 on an item of
  a shared organization they have no grant on

### Requirement: Removing a note

The author of a note or an administrator SHALL be able to remove it. A
removed note SHALL keep who removed it and when, and its text SHALL be
erased in the database. Anyone else SHALL get 403; a second removal SHALL
answer 422.

#### Scenario: AC2 a removed note shows who and when and no text

- **WHEN** the author removes a note that holds personal data
- **THEN** the list shows the note with `removed` true, `removed_by`,
  `removed_at` and no `body`, and no row of `collab.note` holds the text

### Requirement: Web links on an item

An item SHALL have web links: a label (1 to 200 characters, one line, no
invisible format character) and an address. The address SHALL be http or
https, with a host and no user name, no space, no control character and
no other Unicode space or invisible format character (zero-width or bidi
characters such as U+202E), at most 2,000 characters; the database SHALL
refuse any other (422). Only who may change the item (the class right
`update` and write access to its organization) SHALL add, change or
remove a link; a read-only role SHALL get 403. Every write of a link
SHALL write a version in `collab.history`. A change of a link that names
neither the label nor the address SHALL be refused (422).

#### Scenario: AC3 a javascript address is refused

- **WHEN** a writer adds or changes a link with the address
  `javascript:alert(1)`, `data:...`, `ftp://...` or `https://user:pw@host/`
- **THEN** the API answers 422, and an insert in SQL is refused with CMD01

#### Scenario: AC4 a read-only role gets 403 on links

- **WHEN** a person with only the role `rssi` adds, changes or removes a link
- **THEN** the API answers 403 and the links stay as they were

### Requirement: Notes and links follow the tenancy of the item

Every table of the schema `collab` SHALL have row level security with a
policy for `cairn_scoped` that asks that the item is visible to the
caller; no function of `collab` SHALL be SECURITY DEFINER. An item the
caller may not read SHALL answer 404 on its notes and links, as an id that
does not exist.

#### Scenario: AC5 a reader of unit B gets 404

- **WHEN** a reader or a writer of unit B reads, adds or removes the notes or
  the links of an item of unit A, with read isolation on
- **THEN** every call answers 404 and no answer holds a word of unit A

### Requirement: Notes and links in the delete preview

The delete preview SHALL count the notes that are not removed and the web
links of the items (`collab.ci_delete_effects`). Notes and links SHALL stay
with a deleted item and show again after a restore; a deleted item SHALL
take no new note or link (422).

#### Scenario: AC6 the preview counts them

- **WHEN** an item with one note, one removed note and one link is previewed
  for a delete, then deleted
- **THEN** the preview gives `notes` 1 and `links` 1, and after the delete the
  list still has both notes and a new note is refused with 422
