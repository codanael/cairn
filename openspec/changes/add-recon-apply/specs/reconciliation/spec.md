# Delta for reconciliation

## ADDED Requirements

### Requirement: A run applies its plan

After the plan, the job SHALL write the plan in batches: it SHALL create the new items, change the items whose winning
values changed, add the identifiers of the records and the relationships they give, and keep the claims of the source.
Each batch SHALL be one change set with the origin `sync`, the actor `source:<code>` and the run, and SHALL lock the
items it writes (`select ... for update`) before it writes them.

#### Scenario: AC1 a first run creates items, identifiers and relationships

- **WHEN** a source pushes records for new servers with a relationship between them and the run is approved
- **THEN** the items, their identifiers and the relationship exist, and their history shows the origin `sync`, the
  actor `source:<code>` and the run

#### Scenario: AC2 the same data writes nothing

- **WHEN** the same records are pushed again
- **THEN** the run ends `done` with no new version and no new change set

### Requirement: The winner decides the value

A run SHALL write a field only when the claim of the source wins it. A field set by hand that ranks first SHALL keep
its value, and the record SHALL say which claim wins.

#### Scenario: AC3 a change in the source and a field set by hand

- **WHEN** a value changes in the source and a person has set another field by hand
- **THEN** the first value changes on the item, the field set by hand keeps its value, and the claim data of the item
  shows the claim of the source and the manual claim that wins

### Requirement: Errors of a record

A record the run identity may not write (no class right, no write scope), a lifecycle change the rules refuse, and a
record whose data is wrong SHALL be an error of that record with a message, and the other records SHALL be applied. A
batch that fails on such an error SHALL be done again one record at a time.

#### Scenario: AC4 refused records

- **WHEN** a run holds records of a class the source may not write, and records of an organization outside its write
  scope
- **THEN** those records are errors and nothing is written for them; the other records are applied

#### Scenario: AC5 a refused lifecycle change

- **WHEN** a record asks for a lifecycle change that the lifecycle rules refuse
- **THEN** the record is an error with the reason, and the run ends `done`

### Requirement: An item keeps its organization

A run SHALL change the organization of an item only when a `move` rule allows it.

#### Scenario: AC7 no move without a rule

- **WHEN** a record gives another organization for an existing item, without a `move` rule
- **THEN** the item keeps its organization; with the rule, it moves

### Requirement: A run goes on after a kill

The run SHALL keep its last applied batch and a heartbeat. A job that starts again SHALL go on from the next batch, and
a batch already applied SHALL write nothing. Only one run SHALL apply at a time; another run SHALL wait.

#### Scenario: AC6 a killed job

- **WHEN** the connection of the job is killed during the second batch, and the job runs again
- **THEN** the run ends `done`, every item is written once, and the first batch has one change set only

### Requirement: Approve and cancel

The first run of a source, and every run of a source in review mode, SHALL wait in the state `planned` with the
reason. `POST /sync-runs/approve?run_id=` SHALL start the apply of a planned run; only an administrator SHALL approve
the first run of a source. `POST /sync-runs/cancel?run_id=` SHALL stop a run that is not ended; the batches already
applied stay. Both SHALL need the administrator role, or the importer role with write scope on the organizations of
the source.

#### Scenario: A first run waits for an administrator

- **WHEN** a source pushes its first records
- **THEN** the run is `planned` and says it waits for an approval; an administrator approves it and the plan is
  applied; the next run of the source is applied without an approval

### Requirement: First load

A first load of 100,000 records SHALL be applied within the limit of the test.

#### Scenario: AC8 100,000 records

- **WHEN** a source pushes 100,000 new records and the run is approved
- **THEN** the run ends `done` with 100,000 items created within the limit
