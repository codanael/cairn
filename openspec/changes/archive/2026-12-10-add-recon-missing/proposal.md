# Missing and stale records, and the safety stop

## Why

Roadmap item 4.3 [Missing items; Safety stop; Stale items]. Runs write what a
source sends (step 4), but nothing happens to an item a source no longer
sends. This change acts on missing and stale records, with a safety stop so
that a broken export never retires real items. Decisions in
[ADR 0032](../../../docs/adr/0032-reconciliation-missing-stale-and-safety-stop.md).

## What changes

- Migration 0037, schema `recon`:
  - `source_record.dropped_run`; `run_item.restore`, `missing_runs` and
    `missing_policy`; the action `missing`
  - the missing step (batch kind `missing`, `recon.apply_missing`): claims
    go, then the policy (`nothing`, `mark`, `retire`, `delete`)
  - `recon.match_deleted`: restore an item the sync deleted, review one a
    person deleted (status `suppressed`)
  - the safety stop in `recon.start_apply`
  - `recon.source_silence`, `recon.check_silent_sources`, the job
    `recon.check_silent` and the schedule `recon_check_silent`
  - the heartbeat batch uses the run's change set (no empty change set)
  - row level security on the new table; no new `SECURITY DEFINER` function
- API: a source shows `silent_since`; run items have the action `missing`
  and the results `gone`, `retired` and `deleted`; the review queue has the
  status `suppressed`.
- Web UI: missing and safety stop fields on the source form; a held run shows
  its plan with Approve and Cancel on the Sources page; "No successful run
  since"; the item page says "Not seen by ... since".

## Out of scope

- A state `held` (ADR 0032: `planned` with a `stop_reason` is used).
- Files and the `atomic` mode (step 7).
