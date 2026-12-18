# collaboration Specification

## Purpose

Collaboration on an item (module `collab`, ADR 0067, ADR 0068, ADR 0069): notes, web links, files and ticket links, whose rights and tenancy follow the item.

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

### Requirement: Files on an item

An item SHALL have files of 1 byte to 10 MiB (`CAIRN_ATTACHMENT_MAX_BYTES`
may only lower it), at most 50 that are not removed. The API SHALL read at
most the limit plus one byte and answer 413 above it. The type SHALL come
from the first bytes of the file, never from the client: PDF, PNG, JPEG,
GIF, ZIP, UTF-8 text, else `application/octet-stream`. A program or a
script (MZ, ELF, Mach-O, `#!`) SHALL be refused (422). The database SHALL
check the limits, the name, the size and the SHA-256 against the bytes,
and refuse a program too. Only who may change the item SHALL add or remove
a file; a read-only role SHALL get 403, also with a read grant.

#### Scenario: AC1 a 10 MiB file comes back the same

- **WHEN** a writer uploads a file of exactly 10 MiB, then downloads it
- **THEN** the upload answers 201 with its SHA-256, the download gives the
  same bytes, and a file one byte larger answers 413 and stores nothing

#### Scenario: AC2 programs and the 51st file are refused

- **WHEN** a writer uploads an ELF file, or a 51st file on an item
- **THEN** the API answers 422 and the list does not change

#### Scenario: AC3 a reader may not upload

- **WHEN** a person with the role `rssi` and a read grant on the item uploads
  or removes a file
- **THEN** the API answers 403; the same person lists and downloads the files

### Requirement: A download is always a file

A download SHALL answer `Content-Disposition: attachment;
filename*=UTF-8''<name>`, `X-Content-Type-Options: nosniff`,
`Content-Security-Policy: default-src 'none'; sandbox`,
`Cross-Origin-Resource-Policy: same-origin` and `Cache-Control: private,
no-store`, with the stored type. The log of API calls SHALL keep each upload
and download, with the id of the file and of its item for a download, never
the content.

#### Scenario: AC4 an HTML file cannot run

- **WHEN** a writer uploads an HTML page with a script, sent as `text/html`,
  and downloads it
- **THEN** it is stored as `text/plain` and comes back as an attachment with
  `nosniff` and the sandbox policy

### Requirement: The virus scan of a file

With `CAIRN_CLAMD_ADDRESS` set, the API SHALL send the file to the ClamAV
daemon (`INSTREAM`) before it stores it. A virus found SHALL answer 422
and store nothing; a daemon down or slower than the time limit (30 s by
default) SHALL answer 503 and store nothing. Without the setting, the file
SHALL be stored as `not_scanned`.

#### Scenario: AC5 the scanner finds a virus or is down

- **WHEN** a fake daemon answers `FOUND`, or no daemon listens
- **THEN** the upload answers 422, or 503, and no row of `collab.attachment`
  nor `collab.attachment_blob` is written

### Requirement: Removed files and their purge

A removed file SHALL no longer be listed nor downloaded (404); who removed
it and when SHALL stay, and each add and removal SHALL be a version in
`collab.history`. The daily job `collab.purge` SHALL delete the bytes of
files removed more than 30 days ago and keep their rows. The delete
preview SHALL count the files that are not removed (`files`).

#### Scenario: AC6 the purge keeps the row

- **WHEN** a file removed 31 days ago and one removed today are purged
- **THEN** only the bytes of the first are deleted, and both rows stay

### Requirement: Files follow the tenancy of the item

The tables of files SHALL have row level security that asks that the
item (or the file) is visible to the caller, and no SECURITY DEFINER
function. An item or a file the caller may not read SHALL answer 404.

#### Scenario: AC7 unit B cannot download a file of unit A

- **WHEN** a writer of unit B lists, downloads or removes a file of an item of
  unit A, with read isolation on
- **THEN** every call answers 404 and no answer holds a byte of the file

### Requirement: Ticket tools

An administrator SHALL add, change and remove ticket tools: a code, a
name, a URL template, an optional pattern of references, whether it is the
default (one at most) and whether it is on. Other roles SHALL get 403;
every caller SHALL read the tools. A template SHALL start with `https://`
or `http://`, hold `{ref}` exactly once after the host, hold no other
brace and no `javascript:`. A pattern SHALL compile, alone and as
`^(?:...)$` (so unbalanced parentheses cannot escape the whole match), hold
at most 200 characters and no back reference. A pattern SHALL be trimmed
on add as on change. A tool with ticket links SHALL NOT be
removed: it is turned off, and its links stay. No tool SHALL be seeded.

#### Scenario: AC1 a bad template is refused

- **WHEN** an administrator saves a template without `{ref}`, with it
  twice or in the host, or with `javascript:`
- **THEN** the API answers 422, and the database refuses it too

#### Scenario: AC2 only an administrator manages the tools

- **WHEN** a product owner, an importer or a risk manager adds, changes or
  removes a tool
- **THEN** the API answers 403 before any lookup, and the database refuses
  the add with CMD03

### Requirement: Ticket links of an item

An item SHALL have links to tickets: a tool that is on, a reference of 1
to 100 characters and an optional label, once per item, tool and
reference. The reference SHALL match the whole pattern of the tool, when
it has one. Only who may change the item SHALL add or remove a ticket
link; a read-only role SHALL get 403, also with a read grant. The address
SHALL be built by the database (`collab.ticket_url`) with the reference
percent-encoded, and every answer SHALL carry it. The delete preview
SHALL count the ticket links (`tickets`); they stay with a deleted item.

#### Scenario: AC3 the template gives the link

- **WHEN** a writer links an item to `OPS-12` of a tool with the template
  `https://jira.example/browse/{ref}` and the pattern
  `^[A-Z][A-Z0-9]+-[0-9]+$`
- **THEN** the answer carries `https://jira.example/browse/OPS-12`, and
  `OPS-12/../x` is refused (422) by the pattern

#### Scenario: AC4 a reference is encoded

- **WHEN** a tool has no pattern and a reference holds `?`, `#`, `/` or
  a space
- **THEN** each is percent-encoded in the address (`A?b#c` gives
  `A%3Fb%23c`)

#### Scenario: AC5 a reader may not add a ticket link

- **WHEN** a person with the role `rssi` and a read grant adds or removes a
  ticket link
- **THEN** the API answers 403; the same person lists the links

### Requirement: The items of a ticket

`GET /tickets?system=&ref=` SHALL list the items linked to one ticket
that the caller reads, with the address of the ticket; an unknown tool
SHALL answer 404. With the write check on and read isolation off, a
writer of another unit SHALL read the links of an item but get 403 when
adding or removing one.

#### Scenario: AC6 each unit sees its own items

- **WHEN** an administrator links an item of unit A, one of unit B and
  one of a shared organization to the same ticket, with read isolation on
- **THEN** unit A lists its item and the shared one, unit B its item and
  the shared one, and unit B gets 404 on the links of the item of unit A

### Requirement: The tickets of changes

`GET /ticket-links?ref=` SHALL give, for 1 to 100 references of changes
(`change_set.ticket_ref`), in the same order, the address of each in the
default tool, or null: no default tool, a default tool turned off, a
reference longer than 100 characters or not valid, or one that does not
match the pattern of the tool. The database SHALL run the pattern; the
browser SHALL NOT. More than 100 references SHALL answer 422. The answer
SHALL tell nothing about items.

#### Scenario: AC9 the database decides the link of a change

- **WHEN** the default tool Jira has the pattern `^[A-Z][A-Z0-9]+-[0-9]+$`
  and a caller asks `OPS-12`, `OPS-12/../x` and a reference of 101
  characters
- **THEN** the first gets `https://jira.example/browse/OPS-12` and the
  others null; with the tool turned off or not the default, all get null;
  101 references answer 422

### Requirement: Mentions in notes

A note SHALL mention a person by `@username`. When a note is added, the
names of its text SHALL be resolved in the same statement, as the caller,
against the active people the caller may see; each person found SHALL be
recorded once for the note. A name that is not found, and the name of a
person the caller may not see, SHALL stay plain text, and the answer of
the API SHALL be the same for both. A note SHALL hold at most 50 different
names (422). The note SHALL give its mentions (id, user name, name) for
the people the reader may see now, and none once it is removed. An email
address SHALL NOT be a mention. Notes stay append only: a name is resolved
once, when the note is added.

#### Scenario: AC1 a mention is resolved

- **WHEN** a writer adds the note "@jdoe please look, and again @JDoe"
- **THEN** the note answers with one mention, the person `jdoe`

#### Scenario: AC2 no existence leak

- **WHEN** with read isolation on, a writer of unit A mentions a person of
  unit B, and then an unknown name
- **THEN** both notes answer the same, with no mention, and no mention is
  recorded; with read isolation off the person of unit B is mentioned

#### Scenario: AC3 a reader may mention

- **WHEN** a person with a read-only role and a read grant adds a note that
  mentions `@jdoe`
- **THEN** the note has the mention and jdoe is told
