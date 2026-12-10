# Delta for web-ui

## ADDED Requirements

### Requirement: The Sync runs page

The page "Sync runs" (`/sync-runs`, loaded on first use, linked from the Sources page) SHALL list the runs the user may
read, newest first, with their source, start time, state, records, result and why a run waits; it SHALL filter by
source and state through the address, and list the sources with no recent successful run. The page of one run
(`/sync-runs/:id`) SHALL show its facts, Approve and Cancel for those who may manage it (only an administrator
approves the first run of a source; the run of a file links to its import page), its records with their action,
item and messages, the records with an error alone on request, and the change sets it wrote with links to the items
that each changed.

#### Scenario: AC8 a person approves a held run with an error

- **WHEN** a person filters the runs by source and "Waiting for approval", opens the run, shows the records with an
  error, and approves it, and the worker applies it
- **THEN** the run page says what it created, and its change set links to the created item, whose page shows its
  history
