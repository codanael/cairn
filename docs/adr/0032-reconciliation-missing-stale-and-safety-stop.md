# ADR 0032: Reconciliation: missing and stale records, and the safety stop

- Status: proposed
- Date: 2026-12-10

## Context

Step 6 of phase 4 (roadmap 4.3). A run writes what its source sends
(ADR 0031). Now Cairn must act on what a source no longer sends: a server
that left the source should, after a while, lose the claims of that source
and maybe be retired. This step can retire real items, so it needs a safety
stop: a broken export (no records, half the records) must never retire half
the estate.

Facts that shape the choices:

- No new SECURITY DEFINER function may be added.
- Step 4 already keeps a run that waits for a person in the state `planned`
  with a `stop_reason`, and has approve and cancel.
- Items can be made by a person, by one source, or seen by several sources.
- A soft delete (ADR 0027) can be undone with `cmdb.restore_ci`.

## Decision

- **Only a full run says "missing".** A record of the run's types (every type
  when the run names none) that a full run did not send adds 1 to
  `source_record.missing_runs`; a run that sends it puts it back to 0. A
  partial run never counts anything missing.
- **Grace, then the claims go.** When the count reaches
  `missing_grace_runs`, the missing step (a batch kind `missing`, after the
  links, as the source, origin `sync`) removes the claims and relationship
  claims of this source on the item, and each field takes the winner of the
  claims left. A relationship a sync made that no other source claims is
  deleted.
- **The policy applies only to items of the sync that no one else sees.**
  When a sync created the item and no other source still sees it (a live
  record of another source the caller can see, or a claim of another source
  that is not manual), the policy of the source applies: `nothing`, `mark`
  (default: the record is `gone` and the item page says "not seen since"),
  `retire` (lifecycle `retired`, through the transition rules; a refused
  transition is an error of the record) or `delete` (soft delete). Otherwise
  the item only loses the claims of the source. With `nothing` the claims
  still go; only the status of the record stays.
- **A run that cannot see every source never retires or deletes.** With
  read isolation, a run sees only the records of the sources whose
  organization it may write (row level security, no SECURITY DEFINER). A
  source of another organization may have matched the item with no claim
  yet (its run waits for approval, or it may not write the item). So when
  the run is not of an administrator and some other source's records are
  hidden from it, `retire` and `delete` act as `claims`: the item only
  loses the claims of the source, and the plan says why.
- **Rights.** `retire` needs the update right, `delete` and the restore of an
  item need the `delete` right of the class for the source, and the write
  scope. The importer role has no `delete` right by default, so `delete`
  must be granted on purpose. A record the source may not act on is an error
  of that record.
- **Seen again.** The record keeps the run that dropped its claims
  (`dropped_run`). The next run that sends it takes it again and gives the
  claims back. An item that a sync deleted (the origin of its current
  version is `sync`) is restored as the source. An item that a person
  deleted is not touched: the record becomes `suppressed` and waits in the
  review queue.
- **Stale, for sources that never send a full list.** A record not seen for
  `stale_after_hours` counts as missing at once (no grace), checked only
  inside a run of that source that applies. A source that stops sending
  retires nothing.
- **The daily silent check.** The job `recon.check_silent` (schedule
  `recon_check_silent`, 03:45) only notes "no successful run since ..." for
  an enabled source with no `done` run for `stale_after_hours` (24 hours when
  not set), in `recon.source_silence`. It writes no item.
- **The safety stop.** After the plan and before any write, a run waits for a
  person when: it is the first run of its source; its mode is `review`; it
  has no record; its missing records (all of them that are not yet dropped)
  are more than `stop_missing_pct` of the live records in its scope; its
  creates or updates are more than `stop_create_pct` or `stop_update_pct` of
  the records known before the run; or it is a full run with fewer records
  than `stop_min_records_pct` of the last full run that was applied. Every
  reason is kept in `stop_reason`, joined by a semicolon. Nothing is written, not
  even the missing counts. An administrator, or an importer with write access
  to the source's organization, approves the run (only an administrator
  approves the first run): it is planned again and applied without the stop.
- **No state `held`.** The design named a state `held`. We keep the state
  `planned` with a `stop_reason`: a run commits `planned` only when it waits
  for a person (a run that may go on is moved to `applying` in the same
  transaction), so `planned` already means "held". A new state would change
  the state machine, the API enum and tests of step 4 for no gain.
- **The heartbeat batch reuses the run's change set.** `last_seen_at` writes
  no version, but the history trigger needs a change set. The heartbeat
  batch now uses the change set that opened the run (its push request),
  which no version points to; a run without one still opens a change set.
  A daily run that changes nothing leaves no empty change set of a sync.
- **No new SECURITY DEFINER function.** Everything runs as the source.

## Consequences

- An item is retired or deleted only after `missing_grace_runs` full runs
  without it, and never by a silent source.
- A retire writes the lifecycle directly. A lifecycle set by hand then shows
  that the item differs from the manual claim.
- A record that keeps its claims dropped but is not sent again stays
  `gone`; nothing else happens to it.
- The limits use the records the caller can see. A source run by an identity
  that sees less counts less.
- Undo: see the head of migration 0037. Items retired or deleted by runs stay
  so; deleted items can be restored by hand.
