# Delta for web-ui

## ADDED Requirements

### Requirement: Sources page

A "Sources" page SHALL list the sources with their kind, owner organization, on or off and last run; a failed last run
SHALL be marked. Administrators SHALL see "Add a source".

#### Scenario: AC7 list

- **WHEN** a user opens "Sources" from the navigation
- **THEN** the sources are listed, the source of edits by hand among them

### Requirement: Source page

The page of a source SHALL show its settings (the connection settings to administrators only), its latest runs with
state, times, records by type and the message of a failed run, and to administrators its history.

#### Scenario: AC8 runs

- **WHEN** a client sends a complete run and a run with wrong counts
- **THEN** the page shows the first as "Received" with its counts and the second as "Failed" with the counts

### Requirement: Add and change a source

Administrators SHALL add a source with a form (code, kind, name, connector, owner organization, client subject, roles,
on, priority, missing policy, secret name and settings) and change it; only the fields changed SHALL be sent, with the
version read.

#### Scenario: AC9 add and turn off

- **WHEN** an administrator adds a connector source, then turns it off
- **THEN** its page shows it, its history has both changes, the list says "Off", and the source opens no more runs
