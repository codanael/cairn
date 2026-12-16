# Sync runs page, and follow-ups of phase 4

## Why

Roadmap item 4.8 (step 13 of phase 4): people need one place to see what the
sources did: which runs ran, which wait for a person, which failed, what a
run wrote and which records it refused. The reviews of steps 1 to 12 also
found five small gaps, closed here in the same migration.

## What changes

- A lazy-loaded page "Sync runs" (`/sync-runs`): runs with source, time,
  state, records, result and why a run waits; filters by source and state;
  the sources with no recent successful run (the daily check of step 6).
- A page of one run (`/sync-runs/:id`): its facts, Approve and Cancel for
  those allowed, its records with their action and messages (the errors
  alone on request), and the change sets it wrote with the items each one
  changed, linked to their page and history.
- API: `GET /sync-runs/change-sets?run_id=`, and the filter `errors` on
  `GET /sync-runs/items`.
- Migration 0041:
  - the review queue gives the raw payload only to callers who may read the
    records of the source (as the explain panel);
  - the daily job `recon.expire_uploads` cancels files sent to the import
    by hand and not imported within 24 hours;
  - the read rule of the person who sent a file also checks the source of
    the row;
  - a scoped caller who adds or changes a source gets 403, not 500;
  - the default mapping of a connector never overwrites a mapping saved
    meanwhile.
- Jobs API: running a schedule now and turning it on or off need the
  administrator role when sign-in is on (ADR 0010).
- `docs/roadmap.md`: phase 4 status, and the order the owner decided
  (phase 5, then 8.1, 8.2 and 8.10, then phases 6 and 7).

## Out of scope

- A page of one change set (the item pages show their history).
- Hiding "Run now" on the Jobs page from users who are not administrators:
  the API refuses it and the page shows why.
