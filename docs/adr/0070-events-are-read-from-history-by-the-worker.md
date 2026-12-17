# ADR 0070: Events are read from history by the worker

- Status: accepted
- Date: 2026-12-17

## Context

Roadmap item 7.2: webhooks and notifications need events ("item X was
changed"), each with the organization it belongs to, so that unit B never
gets an event of unit A. Every write already opens a change set
(`cmdb.begin_change`), and history (`cmdb.ci_history`,
`cmdb.ci_rel_history`, `collab.history`, the notes) already holds the
operation, the changed fields, the change set and the organization of each
version. A write of 2,000 items in one statement takes 3 to 6 seconds with
the triggers of today, and a first sync writes 100,000 items. The design of
phase 7 (section 2.4, question 1) chose the worker over a trigger on every
write.

## Decision

- **No event is written by a request.** `cmdb.change_set` gets one column,
  `events_pending` (true by default for new change sets, false for the
  ones before migration 0082), with a partial index. `cmdb.begin_change`
  does not change. No new trigger on items or relationships, no new index
  on a history table, no SECURITY DEFINER function.
- **The job worker reads them.** The job `notify.pump` (every minute) makes
  passes of `notify.collect`: in one transaction it takes up to 100
  pending change sets (`cmdb.take_pending_changes`: `for no key update
  skip locked`, the flag cleared), builds their events and inserts them
  into `notify.event`. Only committed change sets are visible, so a change
  set that commits late is taken by a later pass, and two collectors at
  once never take the same one. A change set is never read twice. A
  high-water mark on the id would skip a change set that commits late.
- **Each module publishes its events** with one function of a fixed name
  and fixed columns, as for the delete preview: `cmdb.events_of(bigint[])`
  (items and relationships) and `collab.events_of(bigint[])` (notes, web
  links, files, ticket links). History has no index on the change set; the
  cmdb function reads history from the start of the oldest change set on,
  through the BRIN indexes on `valid_from`.
- **The organization of an event** is the one of the version: the item at
  that time, the source of a relationship, the item of a note. A move
  gives `ci.moved` to the new organization and `ci.moved_out`, with the old
  name only, to the old one. A relationship between two organizations
  gives no id of the other end (a relationship is visible only to who
  reads both ends). `GET /events` is read as the caller; the policy is
  `org_id = any (rights.read_orgs())`, as for items.
- **Volume guard, until triggers exist.** `notify.collect_rule()` says
  which origins and types a pass keeps. In this step it reads the setting
  `collect_origins` (default: every origin but `sync`) and keeps every
  type. Step 6 replaces this one function with "the types and origins that
  an enabled trigger listens to", so the collector builds only what
  someone listens to. The flag is cleared in all cases.
- **A pump run never sleeps.** The design planned passes for 55 seconds
  with a wait of 5 seconds. A worker runs one job at a time, so a sleeping
  run would hold back every other job: a run goes on only while a pass
  took a full batch, for at most 50 seconds. An event comes within about a
  minute (the schedule) plus the tick of the worker.
- **Retention**: the daily job `notify.cleanup` deletes the events older
  than the setting `event_days` (30). A check on `notify.setting` takes
  only a whole number of days from 1 to 3650 for `event_days`, and only
  origins of a change set for `collect_origins`.
- **One `ci.deleted` per item.** A soft delete gives `ci.deleted`. A hard
  delete gives it too, but not when the item was already deleted (the
  old `deleted_at` in the diff of the version is set): that item had its
  event at the soft delete.

## Consequences

- A write costs the same as before: one more column and one index entry per
  change set, not per row (`tests/test_notify_events_scale.py`: 2,000
  items, 3.3 seconds with and without the migration on PostgreSQL 16).
- Events come late (up to about a minute), and they stop while no worker
  runs. Nothing is lost: the flags wait. Only what is in a change set
  gives an event; work without a change set (feeds, data quality, date
  alerts) will add its events from its own job.
- History stays the one source of truth; events are a derived copy that
  can be dropped and kept for 30 days only.
- Undo: drop the schema `notify`, the three published functions and the
  column (the undo is in migration 0082). Nothing is lost that history
  does not keep.
