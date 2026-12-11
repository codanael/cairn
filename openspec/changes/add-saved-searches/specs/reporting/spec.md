# Delta for reporting

## ADDED Requirements

### Requirement: Saved searches are definitions

A saved search SHALL store a query of the filter engine with a name, a
description, an owner and who sees it (`private`, `organization` or
`everyone`). Running or exporting it SHALL run the engine as the caller,
so each caller SHALL get only the items they may read. The code of a
search SHALL be made by the server from its name and SHALL never change.

#### Scenario: AC1 a read-only role saves privately and cannot share

- **WHEN** a person with the role `rssi` saves a search and stars it, then
  tries to share it with an organization or with everyone (through the API,
  or by SQL as `cairn_scoped`)
- **THEN** the private search and the star are saved, and every sharing is
  refused with 403 (SQLSTATE `CMD03` from the trigger)

#### Scenario: AC2 sharing rules

- **WHEN** a writer shares a search with an organization it may write, or
  with another organization, or with everyone; and an administrator shares
  one with everyone
- **THEN** only the first and the last are allowed; only the owner or an
  administrator changes or deletes a search

#### Scenario: AC3 a shared search gives each caller their own rows

- **WHEN** two units run and export the same search shared with everyone
- **THEN** each gets the items of their unit (and the shared ones), with
  their own total, and nothing of the other unit: no item, no total, no
  private search of others, no search or version shared with an
  organization they do not read

### Requirement: Export by URL

`GET /saved-queries/{code}/export` SHALL give the items of a saved search
as CSV or Excel, as `POST /exports/cis` does (limits, time limit, two
exports at a time), with the bearer token of a person or of a machine
client. The log of API calls SHALL keep each call (who, when, which search).

#### Scenario: AC4 a machine client exports by URL

- **WHEN** a machine client with a read grant fetches the export of a
  search shared with everyone
- **THEN** it gets the file with the items of its organization only, and
  the call is in the log of API calls with the code of the search

### Requirement: A search the model no longer fits

A saved search that names what the data model no longer has (a deleted
attribute) SHALL stay stored, SHALL be marked "needs a fix" in the list and
on its page, and running or exporting it SHALL answer 422 with the error of
the engine, never 500.

#### Scenario: AC5 a deleted attribute

- **WHEN** an attribute that a saved search names is deleted
- **THEN** the list marks the search `needs_fix` with the problem in
  words, running and exporting it answer 422, and a new query fixes it

### Requirement: Safe with hostile input

Names, descriptions, codes and stored queries SHALL never reach SQL text
and SHALL never cause a 500.

#### Scenario: AC6 hostile names, codes and stored queries

- **WHEN** names hold quotes, `$1`, accents, control characters or NUL,
  codes in the address hold quotes or paths, and stored queries hold SQL in
  every place of the format
- **THEN** each answer is a normal answer, a 404 or a 422; the queries that
  do not run are marked "needs a fix"; no data changes

### Requirement: Tenancy of the schema reporting

Every table of the schema `reporting` SHALL have row level security, a
grant and policies for `cairn_scoped`, and no function of the schema SHALL
be SECURITY DEFINER. A private search and a star SHALL be visible to their
owner only; a search shared with an organization to the readers of that
organization; a version of the history as the search was in that version.

#### Scenario: AC7 fail closed

- **WHEN** a transaction runs as `cairn_scoped` without a caller
- **THEN** it sees only the searches shared with everyone, no star, and
  changes nothing
