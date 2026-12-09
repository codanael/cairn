# Mapping, identification and the plan

## Why

Roadmap item 4.1, part 2 [Data synchronization engine; Choose the matching
keys]. A source can now send its records (part 1). Cairn must read them: map
each record to the fields of an item, find the item it is about, and say
what it would change, before anything is written. Decisions in
[ADR 0029](../../../docs/adr/0029-reconciliation-mapping-identification-and-the-plan.md).

## What changes

- Migration 0033, schema `recon`:
  - `recon.source_mapping`, `recon.org_rule`, `recon.ident_rule` (seeded),
    `recon.run_item`; new columns of `recon.source_record` (the status,
    candidates and decision a run and a person leave)
  - functions that run as the caller: `prepare_run`, `match_run`,
    `plan_run`, the mapping and rules, the review queue; `complete_run` adds
    the job and `abort_run` also cancels a matching or planned run
  - row level security, policies and grants on every new table
- Jobs: the job `recon.run` (maps, matches and plans a run as its source and
  stops at `planned`), the daily job `recon.cleanup_items`, and
  `JobContext.transaction` in `cairn.jobs` (a transaction with a set-up
  statement, as a request has).
- API: `GET/PUT /sources/{code}/mapping`,
  `GET/PUT /sources/{code}/owner-rules`, `GET /identification-rules`,
  `PUT /identification-rules/{code}`, `GET /sync-runs/items?run_id=`,
  `GET /sync-review`, `POST /sync-review/{record_id}/decide`.
- Web UI: the pages "Mapping of a source", "Identification rules" and
  "Records to review", loaded on first use.

## Out of scope

- Writing to items: claims (step 3), applying a plan (step 4).
- Missing records and the safety stop (step 6), connectors (step 9 and
  later), a page with the plan of a run (the API has it).
