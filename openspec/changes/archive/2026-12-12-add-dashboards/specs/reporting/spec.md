# Delta for reporting

## ADDED Requirements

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
