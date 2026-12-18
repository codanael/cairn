# Delta for collaboration

## ADDED Requirements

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
