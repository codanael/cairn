# Delta for cmdb-core

## ADDED Requirements

### Requirement: A search at a past date

A query of the filter engine SHALL take the key `at`: a date (the end of
that day in UTC) or a date and time in ISO 8601 (UTC without an offset).
With `at`, the engine SHALL answer the whole query (class, field and
attribute tests, link tests, identifiers, text, columns, sort, total and
page) from the versions valid at that time, in one statement run as the
caller, with the values of the query read from its parameter only. A time
in the future SHALL give the same answer as no `at`. Contact tests,
`contact:<role>` columns and the field `last_seen_at` SHALL be refused at a
date (422) with a message that says they are not kept as of a date. A
value of `at` that is not one of these forms SHALL be refused (422) by the
API and by the database.

#### Scenario: AC1 the count of last month

- **WHEN** the count and the names of a class, of a link test, of an
  identifier test and of a text search are taken, then items are renamed,
  deleted, added and linked again, and that history is moved 40 days back
- **THEN** the same queries with `at` set to that day give the same counts
  and names, and without `at` they give those of today

#### Scenario: AC2 a link test of that date

- **WHEN** an instance ran on server A last month and runs on server C
  today
- **THEN** "servers that host an instance" as of last month gives A, and
  today gives C; the other end is tested with its name of that time

#### Scenario: AC3 a scoped caller at a date

- **WHEN** an item moves from unit B to unit A and back, and a user of
  unit A searches as of each time
- **THEN** they see the item only while it was in unit A, no total, link
  count, text search or column names an item, an identifier or a
  relationship of unit B, and an administrator sees all of them

#### Scenario: AC4 parts not kept at a date

- **WHEN** a query with `at` holds a contact test, a `contact:<role>`
  column or `last_seen_at`
- **THEN** the search, the check and the export answer 422 with "not kept
  as of a date"; a quality rule with `at` in its scope is refused

#### Scenario: AC5 hostile values

- **WHEN** `at` is not a date (text, SQL, a number, a list, year 0, year
  275000) or a hostile query is sent with `at`
- **THEN** the answer is 422 or a normal page, and the built statement
  holds no value of the query

### Requirement: The export at a past date

`POST /exports/cis` SHALL export a query with `at` as of that time, with
the same rules, in the log of API calls, with the date of `at` in the name
of the file.

#### Scenario: AC6 export of last month

- **WHEN** a user exports servers as of last month as CSV
- **THEN** the file holds the servers, identifiers and linked items of
  that day, its name is `cairn-server-<that day>.csv`, and the call is in
  the log of API calls

### Requirement: Cost of a page at a past date

A page at a past date SHALL stay under the time limit of a search on the
large seed with ten versions per item, as the owner and as a scoped
caller.

#### Scenario: AC7 plans on the large seed

- **WHEN** seven kinds of query (all items, a field, a name, a link test,
  three levels of link tests, text, identifier and link columns) run now,
  at a recent date and at an old date
- **THEN** each page takes less than 3 seconds (best of 3 runs); the owner
  reads the versions through the period index
