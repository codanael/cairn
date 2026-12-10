# ADR 0031: Reconciliation: the apply step

- Status: proposed
- Date: 2026-12-10

## Context

Step 4 of phase 4 (roadmap 4.1, part 3). A run of a source is planned
(ADR 0029): each record has an action. Now Cairn must write: create items,
add identifiers, write the claims of the source and their winners (ADR 0030),
and link items. Runs can be large (a first load of 100,000 records), a job can
be stopped at any time (ADR 0010: jobs run at least once), and a write must
never cross the rights of the source (ADR 0028).

Facts that shape the choices:

- No new SECURITY DEFINER function may be added (the tests hold exact lists).
- Every trigger of `cmdb.ci`, `cmdb.ci_identifier` and `cmdb.ci_rel` must run
  for a sync, as for an API write: class rights, write scope, lifecycle rules,
  uniqueness rules, relationship rules, history.
- A trigger that refuses a row fails the whole statement.
- ADR 0030 asks the apply step to lock the item rows before it writes claims.

## Decision

- **When a run applies.** After the plan, the job goes on, unless the run must
  wait for a person: its mode is `review`, or it is the first run of its source
  (`first_run_approved` is false). Such a run stays `planned` and says why
  (`stop_reason`). `POST /sync-runs/approve?run_id=` puts it back to `loaded`
  and adds its job: it is planned again (data may have moved; `prepare_run`
  also takes the records an earlier plan of the same run took) and applied.
  Only an administrator approves the first run of a source, which marks the
  source as approved (in its history); later runs may be approved by an
  importer with write access to the source's organization too.
  `POST /sync-runs/cancel?run_id=` gives up a run that is not finished; a run
  that is applying stops after its current batch, and what was applied stays.
  The safety stop and the state `held` come with step 6.
- **One run applies at a time, of all sources** (a unique index on the state
  `applying`). The job matches, plans and moves a run to `applying` in one
  transaction that holds the apply lock (`recon.apply_lock`, a transaction
  advisory lock), which every batch takes too: no batch of another run
  commits while a run matches, so a match is never older than the last apply
  of another run, and two sources cannot both create the same item. When
  another run is applying, the job is added again 30 seconds later before it
  matches (or, when that run started in between, the plan is rolled back).
  An applying run that has no job left (its job gave up after its last
  attempt) gets its job again from the next run that waits, and goes on from
  its last batch: the slot is never held forever. An administrator can also
  cancel it.
- **Batches.** `start_apply` cuts the run into numbered batches of about
  1,000: first the items to write (create, update, or unchanged but the source
  no longer gives a field it claimed), then the items that only get claims
  (unchanged), then the records whose relationships change or may change, then
  the items seen again whose `last_seen_at` is older than a day. Each batch is
  one transaction opened as the source: `cmdb.begin_change` with the origin
  `sync`, the actor `source:<code>`, the run's uid as request id and the
  reason `Sync run <id>`; the batches that only write claims use
  `rights.set_caller` and open no change set. The change sets of a run are
  kept in `recon.run_change_set`.
- **Resumable, never twice.** The run keeps the last batch applied
  (`applied_batch`) and a heartbeat, in the same transaction as the batch. A
  job that is stopped goes on from the next batch; a batch already applied is
  skipped.
- **Set-based, then record by record.** A batch is one statement per kind of
  write. When a trigger refuses it (rights, rules, uniqueness, row level
  security, a constraint, a value), the job applies the same batch again,
  record by record, each in a sub-transaction: a refused record keeps the
  message of the refusal (an error of the record, also a lifecycle change the
  rules refuse) and the others are applied. An error outside a record fails
  the run with its message.
- **Lock, then claims.** The item rows of a batch are locked (`for update`,
  by id) before anything is written (ADR 0030).
- **What a source claims.** Exactly the fields its record gives: a field it
  no longer gives loses its claim. The item then takes the winner of each
  field the sources may claim (name, lifecycle, owner, attributes); a name, a
  lifecycle or an owner is never emptied. A field another claim wins (set by
  hand, by default) keeps its value, and the record says so ("not changed,
  another claim wins: CPU count (set by hand)").
- **Never move without a rule.** The owner organization is claimed only by an
  owner rule `move` (ADR 0029). Without one, an item keeps its owner.
- **Identifiers add up**, with the code of the source in
  `ci_identifier.source`.
- **Relationships.** A record names its links:
  `[{"rel_type", "to", "to_type", "to_identifier": {"kind", "value"},
  "direction"}]`. The other end is the item of the record of the same source
  with the key `to` (and the type `to_type`), or the item with that
  identifier; `direction` is `out` (default) or `in`. A link that cannot be
  resolved is a message of its record, which is taken again by the next run,
  and such a record loses no relationship. Otherwise the source claims every
  relationship its record gives (`recon.rel_claim`, with the record), a
  relationship it no longer gives loses that claim, and is deleted when a sync
  made it (its first version has the origin `sync`) and no other source claims
  it. A relationship a person made is never deleted by a sync.
- **What the records keep.** A record whose item was created is linked to it
  with the status `matched` and `matched_by` `created`: matching (step 2)
  counts only `matched` records when it looks for two records of a source on
  one item. A record refused by the apply step has the status `error` and is
  taken again by the next run.
- **No new SECURITY DEFINER function.** Everything runs as the source.

## Consequences

- A run of a new source writes nothing until an administrator approves its
  first run, also before step 6 adds the safety stop.
- A long first load holds the apply slot: the runs of other sources wait (they
  are planned again when they get it).
- A relationship given by two records of one source belongs to the last
  record that gave it: when that record drops it, the claim goes, until the
  other record is processed again.
- The `atomic` mode of a run (files, step 7) is not used yet: every run is
  applied in batches.
- The first load of 100,000 records is measured by
  `tests/test_recon_apply_scale.py` (limit 30 minutes); the time is in
  [data access](../data-access.md).
- Undo: see the head of migration 0035. Items, identifiers, relationships and
  claims written by runs stay.
