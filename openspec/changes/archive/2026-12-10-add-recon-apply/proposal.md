# Apply the plan of a run

## Why

Roadmap item 4.1, part 3 [Apply the plan]. Steps 1 to 3 load the records of a
source, match them to items and make a plan. Nothing is written to the items
yet. This change writes the plan: it creates and changes items, identifiers,
relationships and claims, safely and so that a second run of the same data
writes nothing. Decisions in
[ADR 0031](../../../docs/adr/0031-reconciliation-the-apply-step.md).

## What changes

- Migration 0035, schema `recon`:
  - new columns on `recon.run`: `approved_at`, `heartbeat_at`,
    `applied_batch`, `batches`; one run applies at a time
  - `recon.run_change_set` (the change sets of a run) and `recon.run_seen`
    (items seen again in a run)
  - `recon.start_apply`, `recon.apply_batch` (set-based, or one record at a
    time in a sub-transaction), `recon.finish_apply`, `recon.approve_run`,
    `recon.cancel_run`
  - `recon.rel_claim.record_id`: the record that gives a relationship
  - row level security, policies and grants on every new table; no new
    `SECURITY DEFINER` function
- The job `recon.run` goes on after the plan: it waits for an approval when
  the source has never had an approved run or is in review mode, else it
  applies the batches one by one, with a heartbeat after each batch.
- API: `POST /sync-runs/approve?run_id=`, `POST /sync-runs/cancel?run_id=`.
  A run shows its progress, heartbeat, approval and why it waits.
- Web UI: Approve and Cancel buttons on the runs of the Sources page.

## Out of scope

- The missing and stale steps, the safety stop and the daily check (step 6).
- The "Sources" section of the item page and the Unlock button (step 5).
- The `atomic` mode of a source (one change set for the whole run).
