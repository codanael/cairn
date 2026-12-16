# UX plan step U15: "To do" and the Home of Data care

## Why

Sections 4.1, 5.1 and 5.6 of the UX plan. A person of Data care fixes the
data on five pages (Records to review, Records to link, Possible duplicates,
Data quality, Sync runs) and must open each one to learn whether anything
waits. Their Home shows the blocks of a reader. Sync runs lists every run,
most of them done, and the page of a run starts with a list of facts, not
with what the run would do.

## What changes

- `GET /home/todo` (reporting module, one statement, as the caller;
  migration 0075 adds the partial indexes of its counts): the runs that need
  a person (waiting for approval, held by the safety stop, failed and the
  newest of their source; for a file import, the newest import of the same
  person), the records to
  review, the records to link, the pairs of possible duplicates and the
  errors of the last data quality run (with the number of rules in error and
  the worst one). The records to review and to link stop at 1,001 (`bound`
  is 1,000; the page shows "1,000+"), so a scoped caller never checks the
  policy of many thousands of records. Each count is the number of the page of today for the same
  caller; a unit counts only the runs and records of its own sources and the
  items it reads. The duplicates count reuses the pairs of the duplicates
  report (`DUPLICATE_COUNT` of `cairn.cmdb.api`); the runs use the test of
  the new filter of Sync runs (`RUN_NEEDS_ACTION` of `cairn.recon.api`).
- `GET /sync-runs?needs_action=true`: the runs that need a person, with the
  same test.
- The page "To do" (`/todo`, loaded on first use): one row per kind with its
  count, each a link to the page of today, filtered; then the runs that need
  the person and the sources with no recent successful run. Nothing is
  decided there. "To do" is the first link of the navigation of Data care and
  of an administrator; Records to review, Records to link and Duplicates
  leave their short navigation (they stay with "All pages", on their own
  page, and at their address).
- Home of Data care: the "To do" counts as a row of number links, "Runs that
  need you", "Sources with no recent successful run", then the blocks of
  before. An administrator gets them too, then "Platform": the jobs that
  failed in the last 24 hours and the feeds late or in error.
- Sync runs opens on the filter "Needs action" for Data care and an
  administrator; "Show all runs" is one click away; the filter is in the
  address (`?state=needs_action`, `?state=all`).
- The page of a run starts with one sentence: "1,204 records: 12 to create,
  40 to change, 3 missing. Held: more than 10% of the records are missing."

## Out of scope

- "Platform": "tenancy switches not yet on" and "people with a role but no
  grant" need a new read; they are left out (UX plan step U17).
- "Silent sources" is not in `GET /home/todo`: the sources list
  (`GET /sources`) gives it, as on Sync runs.
- Deciding on "To do" itself (approve a run, link a record): later.
