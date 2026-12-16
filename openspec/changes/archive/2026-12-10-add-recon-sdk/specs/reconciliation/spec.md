# Delta for reconciliation

## ADDED Requirements

### Requirement: A connector is written with the toolkit and runs with both sinks

`cairn.recon.sdk` SHALL use the standard library only. A connector SHALL give a `name`, the record types it sends in
full, a default mapping and `collect(config)`, which yields records. `run_connector` SHALL open a run, send the records
in batches of at most 5,000, complete the run with the counts by type, and abort the run on any error; it SHALL log
counts only, never a payload. `HttpSink` SHALL use the push API with a bearer token and follow no redirect. `DbSink`
SHALL call the same SQL functions from the worker, as the source.

#### Scenario: AC1 a sample connector runs with both sinks

- **WHEN** a sample connector of about 20 lines (hosts and a person) runs with `HttpSink` against the API, and as the
  job `recon.collect` of a connector source with `DbSink`
- **THEN** each run is loaded, planned and applied, the hosts become items and the person a party, written as the
  source with change sets of origin `sync`

#### Scenario: AC2 an error aborts the run

- **WHEN** the connector raises, or Cairn refuses a batch
- **THEN** the run is aborted, and the job error names the kind of error only, never data of the system

#### Scenario: AC3 a connector source runs on a schedule

- **WHEN** a connector source has the setting `schedule` (a cron expression)
- **THEN** one row of `jobs.job_schedule` runs `recon.collect` for it; clearing the setting deletes the row; the
  secret is read by its name from the worker's environment or a mounted file

### Requirement: People and teams sync through the party module

Records of the types `person`, `team` and `membership` SHALL NOT become items. Once the run may apply, they SHALL be
written by `party.sync_parties`, which runs as the caller through the party triggers and history. A person or team
SHALL be matched by external id, then (a person) by username, never by name. A missing person or team SHALL be
deactivated, never deleted; a missing membership removed. The sync SHALL never write the Keycloak subject. A row a rule
refuses SHALL be an error of its record, and the other rows SHALL be written.

#### Scenario: AC4 people records create, update and deactivate people

- **WHEN** a full run sends two people, a team and memberships, then a run where one person changes an email and the
  other is gone
- **THEN** the people and the team are created, the email is updated, the missing person is deactivated and their
  membership removed, each with a version in `party.history` whose change set has the origin `sync` and the actor
  `source:<code>`

#### Scenario: AC5 a team that holds a grant keeps its members

- **WHEN** the check of writes is on and a source adds a member to a team that holds an access grant
- **THEN** the record is an error ("only an administrator can change the members of a team with access grants") and
  the other memberships of the run are written
