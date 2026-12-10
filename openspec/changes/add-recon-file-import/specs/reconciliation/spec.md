# Delta for reconciliation

## ADDED Requirements

### Requirement: A CSV file is a run of a file source

A person SHALL be able to send a CSV file to a source of the kind `file`. The rows SHALL become the records of a new
run that waits in `open` with a mapping of its own: the mapping saved on the source, else one proposed from the
header, where the columns of the old CSV format (`class`, `name`, `lifecycle`, `organization`, `identifier:<kind>`,
attribute codes) map to their field. The person SHALL be able to change the mapping, plan the run, read the plan, and
approve it. The source `manual-import` SHALL be seeded: its runs write as the person who sent the file, with change
sets of origin `csv`, the person as the actor and `manual` claims, and match rows by class and name.

#### Scenario: AC1 a file in the old format needs no mapping

- **WHEN** a file in the format of the old CSV import is sent to `manual-import`, planned and approved without a
  change to the mapping
- **THEN** the items, their attributes and lifecycle are the same as after the old endpoint, and a second file updates
  the item of the same class and name

#### Scenario: AC2 other column names work after mapping

- **WHEN** a file has the columns `Host` and `CPUs`, and the person maps them to `name` and `cpu_count` with a class
  for every row
- **THEN** the plan creates the items with those values; a field that does not exist is refused when the mapping is
  saved

#### Scenario: AC3 an import stays inside the write scope

- **WHEN** a person who may write only one organization sends a file whose `organization` column names another one,
  or no organization
- **THEN** the rows of the other organization are errors of the plan, the other rows get the person's organization,
  and other people cannot read the run

### Requirement: All or nothing

The approval of a run of a file with at most 20,000 records SHALL be able to ask for `atomic`: every batch SHALL be
written in one transaction, and one refused record SHALL roll back the whole run, which fails with "nothing was
written" while each refused record says why. A plan with errors SHALL never be applied all or nothing. Without
`atomic` the run SHALL be applied in batches, and refused records SHALL be reported.

#### Scenario: AC4 one bad row writes nothing

- **WHEN** a file of three rows, one of which is refused when written, is approved all or nothing
- **THEN** no item is created, the run is `failed`, and the refused row says why; in batches the two other rows are
  written

### Requirement: The old CSV import is unchanged

The endpoints `POST /imports/cis` and `POST /imports/relationships`, their SQL functions and their tests SHALL keep
working as before.

#### Scenario: AC5 the old endpoint answers as before

- **WHEN** a script sends a file to the old endpoint after this change
- **THEN** it gets the same answer and the same items as before
