# Delta for reconciliation

## ADDED Requirements

### Requirement: Push API

A source's client SHALL open a run (`POST /sources/{code}/runs`), send its records in batches of at most 5,000
(`POST /sources/{code}/runs/{run_id}/records`) and complete the run with the counts by type it sent
(`POST /sources/{code}/runs/{run_id}/complete`). A record SHALL be stored once per source, type and key, as its latest
state from runs that completed; a run that fails or is cancelled while open SHALL not change it. A batch sent twice
SHALL change nothing, and `complete` sent again after a success SHALL return the run. A run SHALL take records only
while it is open. One run per source SHALL be open or loaded at a time (422 for a second, also at the same time). A
batch body over 10 MiB SHALL get 413, also when it is chunked.

#### Scenario: AC1 two batches, sent twice

- **WHEN** a machine client opens a run, sends 2 batches, sends the first again and completes with the right counts
- **THEN** each record is stored once, the repeated batch writes nothing, and the run is `loaded` with the counts it
  received; in the next run a changed record moves `last_changed_run` and an unchanged one does not

### Requirement: Counts are checked

When the counts given to `complete` differ from the records that arrived, the run SHALL become `failed` with a message
that names the types, and the API SHALL answer 409.

#### Scenario: AC2 wrong counts

- **WHEN** a client sends 2 records of type `person` and completes with 3
- **THEN** the answer is 409 "person: 3 sent, 2 arrived", the run is `failed`, the latest state of the records does
  not change, and a new run may be opened

#### Scenario: AC7 a loaded run blocks the next one

- **WHEN** a run is `loaded` and the client opens another run
- **THEN** the answer is 422 and names the loaded run; after the loaded run is cancelled, a new run opens

### Requirement: Who may send

Only an administrator, or a caller with the role `importer` whose token subject is the source's subject, SHALL send
the records of a source (403 otherwise). The caller SHALL also need write access to the source's organization while
the check of writes is on. A source that is off, or the `manual` source, SHALL open no run (422).

#### Scenario: AC3 another subject

- **WHEN** a machine client with another subject, or a product owner, opens a run or sends a batch
- **THEN** the answer is 403

### Requirement: Sources are changed by administrators

Only an administrator SHALL add or change a source (403 otherwise). Every change of a source and of its settings SHALL
be in `GET /sources/{code}/history` with who and why. The code and the kind SHALL never change; the owner organization
SHALL be active and SHALL not change while a run of the source is open or loaded; the roles SHALL not include `admin`;
the settings SHALL hold no password, token or secret (by key name, and no URL with a password); a change of the
settings alone SHALL move the source's `row_version`. Every role SHALL read the sources; only
administrators SHALL read the settings and the history.

#### Scenario: AC4 administrators and history

- **WHEN** an importer and a product owner try to add a source, then an administrator adds and changes it
- **THEN** the first two get 403, and the history lists the additions and the changes with the actor and the reason

### Requirement: Read scope of runs and records

With reading by organization on, a caller SHALL see the runs and records only of the sources whose organization they
may write, and SHALL see the organization of a source only when they may read it.

#### Scenario: AC5 another unit

- **WHEN** unit B sends a run, and a user of unit A lists the sources and the runs
- **THEN** unit A sees the source of unit B without its organization, and none of its runs or records

### Requirement: Database guards

Every table of `recon` SHALL have row level security; every table that `cairn_scoped` may read SHALL have a policy; no
function of `recon` SHALL be SECURITY DEFINER. One `manual` source SHALL exist.

#### Scenario: AC6 guards

- **WHEN** the migrations have run
- **THEN** the catalog shows row level security and policies on every table, no definer function, and one `manual`
  source
