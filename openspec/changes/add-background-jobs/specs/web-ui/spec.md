# Delta for web-ui

## ADDED Requirements

### Requirement: Jobs page

`/ui/jobs` SHALL list the schedules (name, description, how often, on or off, next run, last job) with buttons to
turn each one on or off and to run it now, and the recent jobs (number, kind, state, attempts, who started it,
created, finished, error), filtered by state and kind in the URL. All times SHALL be shown in UTC, like the cron
expressions, and the column headers SHALL say so. A main navigation SHALL link the list of
configuration items and the Jobs page.

#### Scenario: AC10 Jobs page

- **WHEN** a user opens Jobs from the navigation, runs a schedule now and turns it off
- **THEN** the new job is listed as waiting, the schedule shows Off, and a failed job shows its error
