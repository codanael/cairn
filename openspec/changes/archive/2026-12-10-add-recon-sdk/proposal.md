# Connector toolkit and the sync of people and teams

## Why

Roadmap item 4.5, part 1 (step 9 of phase 4). Connectors (LDAP, vCenter,
OpenShift) need one small toolkit to send their records, a way to run inside
the worker on a schedule, and the directory needs a way to write people and
teams, which are not items (ADR 0015). Decisions in
[ADR 0035](../../../docs/adr/0035-reconciliation-connector-toolkit-and-party-sync.md).

## What changes

- `cairn.recon.sdk` (standard library only): `Record`, the `Connector` and
  `Sink` protocols, `HttpSink` (push API, bearer token, no redirects),
  `run_connector` (batches of 5,000, counts, complete, abort on error),
  `dry_run` and `ListConnector` (read the plan), `read_secret`.
- `cairn.recon.collect`: `DbSink` (the push API's SQL functions from the
  worker) and the registry of built-in connectors.
- Job kind `recon.collect`: runs the connector of a source with `DbSink`;
  the run then goes on as the job `recon.run`.
- Migration 0040: `party.sync_parties(rows)`, published by the party
  module; `recon.sync_party_batch` sends records of the types `person`,
  `team` and `membership` to it; `recon.prepare_run` leaves them out of
  the items; the `schedule` setting of a connector source keeps one row of
  `jobs.job_schedule`.
- `python -m cairn.recon.load` uses the toolkit.
- `docs/connectors.md`: how to write a connector.

## Out of scope

- The LDAP, vCenter and OpenShift connectors (steps 10 to 12).
- A mapping of people fields (people records use the party field names).
- New API endpoints or screens.
