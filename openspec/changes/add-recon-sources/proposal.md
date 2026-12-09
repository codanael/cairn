# Sources, runs and raw records

## Why

Roadmap item 4.1, part 1 [Data synchronization engine]. Cairn must take data
from several sources (vCenter, the directory, files). The first step is a
place for the sources, a way for a source to send its records, and the rules
on who may send and read them. Decisions in
[ADR 0027](../../../docs/adr/0027-reconciliation-sources-runs-and-the-identity-of-a-run.md).

## What changes

- Migration 0032, schema `recon`:
  - `recon.source` (one seeded `manual` source), `recon.source_config`,
    `recon.config_history`, `recon.run`, `recon.run_record` (records of
    open runs), `recon.source_record`
  - functions that run as the caller: add and change a source, open a run,
    store a batch of records, complete and abort a run
  - row level security, policies and grants on every table
- API: `GET /sources`, `POST /sources`, `GET /sources/{code}`,
  `PATCH /sources/{code}`, `GET /sources/{code}/history`,
  `POST /sources/{code}/runs`, `POST /sources/{code}/runs/{run_id}/records`,
  `POST /sources/{code}/runs/{run_id}/complete`,
  `POST /sources/{code}/runs/{run_id}/abort`, `GET /sync-runs`.
- Web UI: a "Sources" page: the list, one source with its runs and history,
  and a form to add or change a source.

## Out of scope

- Reading the records: mapping, matching and the plan (step 2), claims
  (step 3), applying (step 4), missing records and the safety stop (step 6).
- A job that starts when a run is complete (step 2), connectors and the SDK
  (step 9 and later), deleting a source.
