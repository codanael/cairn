# Delta for cmdb-core

## ADDED Requirements

### Requirement: Search inside attributes

A query SHALL take a key `text`: at most 5 words (split at spaces, tabs and
line breaks) and 200 characters. An item SHALL match when every word is a
part, case ignored, of its name, of a text or number value of its
attributes, or of the value of one of its identifiers. `%`, `_` and `\`
SHALL be plain characters. A blank text SHALL find every item. `GET /cis`
with `everywhere=true` SHALL search its `q` the same way.

#### Scenario: AC1 a part of an attribute, an IP address or a serial number

- **WHEN** a client searches with a part of a text attribute, of an IP
  address attribute or of a serial number, in any case
- **THEN** the item is found, a word that no item holds finds nothing, a
  deleted item is never found, and `50%_b` finds only a value that holds
  these characters

#### Scenario: AC2 the indexes and the cost of writes

- **WHEN** a text search runs on the large seed, and 2,000 items are
  written in one statement
- **THEN** the plan of the owner reads the trigram index of the search
  text (and of the identifiers when the table is large), a page stays under
  the time limit as the owner and as a scoped caller, and the write takes at
  most 30 % (plus 1 second) more than without the two indexes

### Requirement: Text search under tenancy and hostile input

A text search SHALL run as the caller. An item of another unit SHALL NOT be
found by its name, attributes or identifiers, and SHALL NOT show in the
items, the total, the sort order, the cells or the errors. The words SHALL
stay in the JSON parameter of the statement.

#### Scenario: AC3 another unit

- **WHEN** a caller of unit A searches for words that only items of unit B
  hold, in an attribute or an identifier, by `POST /search/cis` or by
  `GET /cis?everywhere=true`
- **THEN** nothing of unit B matches or shows, and an administrator finds
  those items with the same words

#### Scenario: AC4 hostile input

- **WHEN** quotes, comment signs, `$1`, format signs, LIKE signs, long
  strings, 6 words and wrong types are sent in `text`
- **THEN** the answer is 422 (CMD01 in the database) or a normal result,
  never 500, and the text of the statement holds nothing of the input
