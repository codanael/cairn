# Delta for reconciliation

## ADDED Requirements

### Requirement: A run shows its errors and its change sets

`GET /sync-runs/items?run_id=&errors=true` SHALL return only the records of the run with an error (refused by the
plan or by the apply step, or with a message). `GET /sync-runs/change-sets?run_id=` SHALL return the change sets the
run wrote, one per batch, with who, when, the kind of the batch, and the items the batch created, updated, retired or
deleted that the caller may read (their number and the first 20). Both SHALL answer 404 for a run the caller may not
read.

#### Scenario: AC1 a run with creates and an error

- **WHEN** the first run of a source sends two new hosts and one record of an unknown class, waits for approval, and
  is approved and applied
- **THEN** the error filter returns the one record with its message, and the change set of the write batch lists the
  two created items

#### Scenario: AC2 a unit user sees only the runs they may read

- **WHEN** reading by organization is on, and a unit user lists runs, reads the records or the change sets of a run
  of another unit
- **THEN** the list holds only the runs of sources whose organization they may write, and the other calls answer 404

### Requirement: The review queue hides the payload from those who may not read the records

A record of `GET /sync-review` SHALL have its payload only when the caller may read the records of its source
(`recon.may_read_payload`: a role that may write, with write access to the organization of the source); else the
payload SHALL be null.

#### Scenario: AC3 a role that only reads

- **WHEN** a user with a role that only reads, and a write grant on the source's organization, reads the review queue
- **THEN** the record is listed with a null payload; an administrator and a product owner with the grant read it

### Requirement: Files left in the import by hand expire

The daily job `recon.expire_uploads` SHALL cancel a run of the import by hand still open, loaded or planned 24 hours
after it started. Its staged rows SHALL be deleted and its records closed, so that they no longer count as a source
that sees an item. It SHALL write no item.

#### Scenario: AC4 a file not imported within a day

- **WHEN** a planned file and an open file were sent 25 hours ago, and another file 1 minute ago, and the job runs
- **THEN** the two old runs are cancelled with a message, their records are closed, and the recent run is unchanged

### Requirement: Sources and their mapping

A scoped caller (reading by organization on) who is not an administrator SHALL get 403 "only an administrator" when
they add or change a source. The job `recon.collect` SHALL write the default mapping of a connector only when the
source has no mapping once its row is locked.

#### Scenario: AC5 a scoped importer changes a source

- **WHEN** a scoped importer sends `PATCH /sources/{code}` or `POST /sources`
- **THEN** the answer is 403 and the source does not change

#### Scenario: AC6 a mapping saved meanwhile

- **WHEN** an administrator saves a mapping while the job writes the default mapping
- **THEN** the job waits for the lock and keeps the administrator's mapping
