# reporting Specification

## Purpose

Reporting: saved searches, data quality rules and dashboards, always computed as the caller.

## Requirements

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

### Requirement: Data quality rules

A data quality rule SHALL have a code, a name, a description (how to fix
the item), a category, a scope (a query of the filter engine without
columns and sort), a test (a filter of the engine), `test_finds`
(`errors`: the items of the scope that match the test are wrong; `valid`:
those that do not match it are wrong), a severity (`low`, `medium`,
`high`), `enabled` and a state (`ok`, or `broken` with a message). A rule
SHALL be stored as JSON and turned into SQL only by the functions
`cmdb.filter_*` (ADR 0052): no value of a rule enters the SQL text. Every
role SHALL read the rules. Only an administrator (or a caller without
roles, with sign-in off) SHALL create, change, delete or run them now: the
database refuses everyone else with SQLSTATE `CMD03` (403). Every write
SHALL be a version in `reporting.history` with its change set. Six example
rules SHALL be seeded, turned on, at severity medium.

#### Scenario: AC1 who may write rules

- **WHEN** a writer that is not an administrator, or a read-only role,
  creates, changes, deletes or runs the rules (through the API, or by SQL
  as the database user with the roles of that person)
- **THEN** each is refused with 403 (`CMD03` by SQL), and each can still
  read the rules, the summary and the runs; an administrator's writes are
  versions with the change set

#### Scenario: AC2 a rule the engine refuses

- **WHEN** an administrator saves a rule whose test names an attribute
  that does not exist, or a scope with columns
- **THEN** the answer is 422 with the message of the engine

### Requirement: The run of the rules

The job `reporting.quality_run` SHALL run every rule that is on, every
night and on demand, in the worker as the owner of the tables, so a
finding is true for the whole CMDB. For each rule it SHALL run one
set-based statement (never one per item) that adds a finding for each new
item in error, deletes the findings of items that are right again, keeps
`since` for the findings that stay, and writes the counts of the day per
organization (items checked, items in error). A finding and a count SHALL
carry the organization of its item. A rule that fails SHALL be marked
broken with a plain message, keep its findings, and not stop the run.

#### Scenario: AC3 add, remove, keep since

- **WHEN** a rule runs, an item is fixed, a new item is wrong, an item
  moves to another organization, and the rule runs again
- **THEN** the fixed item has no finding, the new item has one with a new
  `since`, the others keep their `since`, and the moved item's finding
  carries its new organization

#### Scenario: AC4 a second run with no change

- **WHEN** the rules run twice with no change between
- **THEN** the second run writes no finding, no rule and no version; it
  writes only the counts of the day (and its own run row)

#### Scenario: AC5 a broken rule

- **WHEN** a rule names an attribute that was deleted, or a stored rule is
  hostile (SQL in a field name or a class, a group that is not a list)
- **THEN** each is marked broken with a message that holds no SQL of the
  rule, the other rules run, and a hostile value only finds nothing

#### Scenario: AC6 one statement per rule on the large seed

- **WHEN** the job runs on the large seed
- **THEN** it runs one statement per rule (plus its time limit), a start
  and an end, and each rule takes less than 10 seconds

### Requirement: Data quality follows the read scope

`GET /quality-rules`, `GET /quality-rules/{code}` and `GET
/quality/summary` SHALL count only the items of the organizations the
caller reads (policies on `quality_finding` and `quality_daily` for
`cairn_scoped`). `GET /quality/runs` and the result of the job (`GET
/jobs`) SHALL hold no count of items. Only the run (the owner, with no
caller and no change set) SHALL write the state of a rule.

#### Scenario: AC7 unit A sees nothing of unit B

- **WHEN** the rules ran on items of two units and a person of unit A
  reads the rules, one rule, the summary per organization (also filtered on
  unit B) and the runs, and reads the tables by SQL as `cairn_scoped`
- **THEN** no name, id or count of unit B is in any answer, the counts of
  a rule are those of the same search as that person, and `cairn_scoped`
  without a scope sees no finding and no count

### Requirement: The error list of a data quality rule

`GET /quality-rules/{code}/items` SHALL give a page (`limit` 1 to 200,
`offset`) of the items that broke the rule at the last run, by name, with
the class, the lifecycle, the organization of the item and `since`, and
the total. With `organization` (and `include_sub_organizations`), only the
findings of these organizations. It SHALL run as the caller in one
statement: only the findings of the organizations the caller reads, and
only the items the caller may read now. An unknown code SHALL be 404.

#### Scenario: AC1 a unit sees only its findings

- **WHEN** a product owner of unit A reads the error list of a rule that
  found items of units A and B
- **THEN** the list holds only items of unit A, its total equals the
  errors of the rule that unit A reads on the other screens, and nothing
  of unit B (no name, no id) is in the answer; the same function called by
  SQL as `cairn_scoped` gives the same

#### Scenario: AC2 paging

- **WHEN** a caller reads the list one item at a time
- **THEN** each page has the same total, the pages differ, and the order
  is by name

### Requirement: The export of the error list of a rule

`GET /quality-rules/{code}/export` SHALL give the error list as a CSV or
an Excel file (`format`, `separator`, `headers`, `raw`, `organization`),
with the columns `name`, `class`, `organization`, `lifecycle`, `since`
(UTC) and `id`, through the export of step 5: the rows are read in blocks
from one statement, at most 100,000 items (more is 422), the time limit
and the number of exports at once of every export. It SHALL run as the
caller. Every export, this one included, SHALL be in the log of API calls
(who, when, which rule; never the content). The list itself is a read and
SHALL NOT be in the log.

#### Scenario: AC3 the export follows the caller and is logged

- **WHEN** units A and B export the error list of the same rule
- **THEN** each file holds only the items of its unit, and the log of API
  calls holds both exports with the actor, the status and the code of the
  rule; an unknown rule is 404 and is in the log too

### Requirement: The rules an item breaks

`GET /cis/{ci_id}/quality` SHALL give the rules the item broke at the last
run, the most severe first, with the description (how to fix) and
`since`. An item the caller may not read SHALL be 404, as an unknown one.

#### Scenario: AC4 the item page

- **WHEN** a caller opens the page of an item that breaks a rule
- **THEN** the section "Data quality" lists the rule with a link to its
  page; an item that breaks no rule shows no section; an item of another
  unit is 404

### Requirement: Data quality screens

The UI SHALL have a lazy page "Data quality" (every rule by category, with
the items checked, the errors, the percent in plain text, a trend of 30
days, the counts per organization, and a filter by organization), the page
of a rule (what it checks and when an item is wrong, in words, how to fix,
the error list with paging, the export and its address), and for
administrators the rule editor, built with the condition builder of the
search screen (the same component, not a copy), with a live count of the
items that would be errors among those the user reads. A broken rule SHALL
show why in plain words, without the places of the engine. The screens
follow `docs/ui-design.md`: no colour but for a broken rule, labels on
every control, the focus moves to a new condition.

#### Scenario: AC5 an administrator edits a rule and runs it now

- **WHEN** an administrator opens a rule, adds a condition to its items
  checked with the condition builder, changes "Wrong when", saves and runs
  the rules now
- **THEN** the editor shows the live count, the rule page shows the new
  words, and after the run the page lists the items that the run found

#### Scenario: AC6 a unit user on every screen

- **WHEN** a product owner of unit A opens "Data quality", the page of a
  rule and its export
- **THEN** the counts, the list and the file hold only the items of unit A
  (and shared ones), and there is no "New rule", "Edit" or "Run now"

#### Scenario: AC7 a broken rule

- **WHEN** a rule is broken ("the test: where.field: there is no field
  attr:gone")
- **THEN** the list and the page of the rule say "The test: there is no
  field attr:gone." and the page keeps the list of the earlier run

### Requirement: Dashboards are widgets computed as the caller

A dashboard SHALL store a name, a description, an owner, who sees it
(`private`, `organization` or `everyone`) and at most 12 widgets: `count`,
`groups` (counts per value of a field, the `top` groups and "Other"),
`list` (the first rows of a query) and `quality` (the errors per data
quality rule). A widget SHALL hold a query of the filter engine or the code
of a saved search. `GET /dashboards/{code}/data` SHALL compute every widget
in one statement as the caller, so each caller SHALL get only the counts
and rows of the items they may read. Nothing SHALL be cached.

#### Scenario: AC1 the widgets give the right counts

- **WHEN** the seeded Overview and a dashboard with every kind of widget
  are read on the demo estate
- **THEN** each count, each group and each row is the one of the same query
  in SQL, and the groups plus "Other" add up to the count of the query

#### Scenario: AC2 a shared dashboard gives each unit its own numbers

- **WHEN** two units read the same dashboard shared with everyone, through
  the API and by SQL as `cairn_scoped`
- **THEN** each gets its own counts, a group by organization gives only the
  organizations of its items, and nothing of the other unit is in any
  answer (no item, no total, no name, no private dashboard of others)

### Requirement: Rights of dashboards in the database

The trigger of `reporting.dashboard` SHALL check every write, also a direct
SQL write: every role may make a private dashboard; sharing with an
organization needs a role that may write and write access to it; sharing
with everyone needs an administrator (CMD03, 403); only the owner or an
administrator changes or deletes a dashboard; the owner comes from the
change set; every widget must run when saved (CMD01).

#### Scenario: AC3 sharing rules by SQL

- **WHEN** a read-only role, a writer and an administrator write
  dashboards by SQL with each sharing
- **THEN** only the private ones, the writer's share with its own
  organization and the administrator's share with everyone are saved, and
  row level security hides the dashboards of others from writes

### Requirement: A widget that no longer runs

A widget that names what the data model no longer has, or a saved search
that is gone or not shared with the caller, SHALL give `needs_fix` and a
plain message; the other widgets SHALL still show; nothing SHALL answer
500. Stored widgets of a hostile shape SHALL be refused on save and SHALL
be harmless when stored past the trigger.

#### Scenario: AC4 a deleted attribute

- **WHEN** an attribute that a widget names is deleted
- **THEN** that widget needs a fix with a message that names the attribute,
  the list marks the dashboard, and the other widgets keep their numbers

#### Scenario: AC5 hostile stored widgets

- **WHEN** widgets with SQL in their kind, field, numbers, values and codes
  are saved, or stored past the trigger
- **THEN** each save is refused with CMD01, each stored one gives
  `needs_fix` (or, for a value, a count of 0), and no statement holds the
  input

### Requirement: Time of a dashboard

The Overview dashboard SHALL answer quickly on the large seed, for the owner and for a scoped caller.

#### Scenario: AC6 the Overview on the large seed

- **WHEN** the Overview is read on the large seed as the owner and as a
  scoped caller
- **THEN** it answers well under the time limit of 15 seconds (the test
  keeps 5 seconds; about 50 milliseconds measured)

### Requirement: Every person writes their own dashboards through the API

`POST /dashboards`, `PATCH /dashboards/{code}` and `DELETE /dashboards/{code}`
SHALL make, change and delete dashboards for every role, the read-only roles
too. The server SHALL make the code from the name. The triggers of the
database SHALL check every write: sharing with an organization needs a role
that may write and write access to it, sharing with everyone needs an
administrator, and only the owner or an administrator changes or deletes a
dashboard (403); every widget must run for the caller (422, naming the
widget). A dashboard the caller may not open SHALL answer 404 to every call.
A change with an old `row_version` SHALL answer 409.

#### Scenario: AC1 a read-only role makes its own dashboard

- **WHEN** a person with a read-only role makes, changes, stars and deletes
  a private dashboard through the API
- **THEN** each call succeeds, the owner is that person, the code comes from
  the name (`my-apps`, then `my-apps-2`), and the stars go with the dashboard

#### Scenario: AC2 sharing and changes follow the rules of saved searches

- **WHEN** a read-only role, a writer and an administrator share dashboards,
  and others try to change them
- **THEN** only the writer's share with its own organization and the
  administrator's share with everyone are saved, others get 403 (or 404 for
  a dashboard they may not open), and shared dashboards keep versions

#### Scenario: AC3 a widget that does not run is refused

- **WHEN** a dashboard is saved with a widget that names a field that does
  not group, a saved search that is gone, or keys its kind does not have
- **THEN** the save answers 422 with the place of the widget, and nothing
  is written

### Requirement: The preview computes as the caller and writes nothing

`POST /dashboards/preview` SHALL compute 1 to 12 widgets that are not saved,
as `GET /dashboards/{code}/data` does, as the caller, and SHALL write
nothing.

#### Scenario: AC4 two units preview the same widgets

- **WHEN** two units preview the same widgets, through the API and by SQL as
  `cairn_scoped`
- **THEN** each gets its own numbers and nothing of the other unit; a
  widget that does not run, or that names a private search of another
  person, gives `needs_fix`; no dashboard and no version is written

### Requirement: Stars on dashboards

`PUT` and `DELETE /dashboards/{code}/favourite` SHALL set and remove the
caller's star. `GET /dashboards` SHALL list the starred dashboards first;
`favourites=true` only them. Row level security SHALL let a person star
only a dashboard they may read, and only for themselves.

#### Scenario: AC5 stars are the caller's own

- **WHEN** a person stars dashboards and a saved search, and another person
  tries to star or change their stars by SQL as `cairn_scoped`
- **THEN** the two lists of stars stay apart, a star on a dashboard the
  caller may not read is refused, and a star never moves
