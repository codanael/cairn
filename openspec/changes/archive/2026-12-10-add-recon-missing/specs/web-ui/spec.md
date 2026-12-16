# Delta for web-ui

## ADDED Requirements

### Requirement: Missing records and safety stop on the source form

The source form SHALL let a person set the missing policy, the grace in runs, the hours before a record is stale and
the limits of the safety stop (missing, creates and updates in %, and the records of a full run against the last
one). A value that is not a whole number in range SHALL show an error next to its field and nothing SHALL be saved.
The source page SHALL show the limits in words, and when a source has had no successful run for a while.

#### Scenario: A person changes the limits of a source

- **WHEN** a person sets "Missing records above (%)" to 20 and saves
- **THEN** the source page says that a run waits with "more than 20% missing"

### Requirement: A held run shows its plan

On the Sources page, a source with a run that waits for a person SHALL offer to show the plan of that run, loaded
only when asked: its records, its counts (create, update, missing, retire, delete) and why it waits, with Approve and
Cancel for a person who may manage the runs of the source.

#### Scenario: A person approves a held run

- **WHEN** a run with 1 of 9 records missing waits for a limit of 10%, and a person opens its plan and presses Approve
- **THEN** the page says the run is approved, the run is applied, and the item page of the missing record says "Not
  seen by" the source "since" a date
