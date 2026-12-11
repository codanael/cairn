# ADR 0057: Past state is read from history

- Status: proposed
- Date: 2026-12-11

Number: the design of phase 6 planned ADR 0055 for this decision. Steps take
the next free number when they merge, so this ADR takes 0057.

## Context

Roadmap item 6.5, step 9 of phase 6 (design
`docs/design/phase6-search-quality-reporting.md`, sections 5 and 6). People
want to see an item as it was at a past date: its fields, attributes,
relationships and identifiers, for an audit or after an incident. Step 10
adds the search and the export as of a date on the same base.

The history already holds everything: every change of an item writes its
full row (`snapshot`) to `cmdb.ci_history` with the period in which that
version was the current one (`valid_from` to `valid_to`). Relationships do
the same in `cmdb.ci_rel_history`, identifiers keep each version with its
time in `cmdb.ci_identifier_history`. The policies of migration 0016 decide
who reads each version.

## Decision

### The state at a time comes from the history tables, with no new data

The item at time T is its version whose period `[valid_from, valid_to)`
holds T. Its relationships are the relationship versions whose period holds
T and that are not deleted, when the item itself is not deleted at T. Its
identifiers are, for each identifier, the last version written at or
before T, unless that version removed it. An identifier version counts at
the time the history screen shows it: the latest of its own time and of the
version of the item written by the same change set.

No snapshot table, no copy per day, no new column on `cmdb.ci`. The one
function `cmdb.ci_state_at(item, time)` builds the answer of
`GET /cis/{ci_id}/state?at=...` in one statement.

### Indexes

Two GiST indexes on the period (`tstzrange(valid_from, valid_to)`), one on
`ci_history` and one on `ci_rel_history`. Range types are built in: no
extension. They serve "every version valid at T" (the list of step 10) and
the relationships of an item at a time when few versions are valid then.
One item reads the primary key of `ci_history` and the indexes on the two
ends of `ci_rel_history`.

The two ends of a relationship version become generated columns
(`source_ci_id`, `target_ci_id`) with btree indexes, in place of the
indexes on the expressions `snapshot ->> 'source_ci_id'` and
`snapshot ->> 'target_ci_id'`. Under row level security PostgreSQL uses an
index only for a condition whose functions are LEAKPROOF: `=` on uuid is,
`->>` on jsonb is not. With the expressions, a scoped caller read every
version of every relationship to find those of one item.

On the large seed, 2,000 item updates in one statement take the same time
with and without the period indexes (about 6 seconds on PostgreSQL 16, the
difference is in the noise of the machine), and each index is built in
under 0.1 second. The state of one item takes 1 to 3 milliseconds, as the
owner and as a scoped caller.

### The history policies decide what a caller sees

`cmdb.ci_state_at` runs as the caller (SECURITY INVOKER). A version of an
item is visible when the item belonged to one of the caller's
organizations when the version was written; a move writes a new version.
So a scoped caller sees an item exactly in the periods when it was theirs,
and gets 404 for the other periods, as for an unknown item. It does not
matter whether the caller may read the item today.

A relationship version is visible when both ends were the caller's when it
was written. On top of that the function asks for the other item's own
version at T, through its policy: a relationship written while both ends
were the caller's, whose other end moved to another unit later, shows
nothing of that item after the move.

The price: identifiers written while the item belonged to another unit
stay hidden from the new owner, also at a later date. The item at "now"
then shows fewer identifiers to a scoped caller than the item page does
(which reads the live table). This is the same rule as the history screen,
and it never shows more than the caller may read.

### Times

`at` is ISO 8601 with an offset or `Z`. A time without an offset is UTC.
A date alone is the end of that day in UTC (23:59:59.999999), so
"on 1 June" includes the changes of that day. A `+` of an offset sent
without URL encoding arrives as a space and is read as `+`. No `at`, or a
time in the future, is the item now (the current version has
`valid_to = infinity`).

## Consequences

- Only what the history holds is shown at a date: the item, its
  attributes, relationships and identifiers. Contacts, software,
  exposures, claims, impact, graphs and the location path read live tables
  and are not shown; `last_seen_at` is not exact (a heartbeat writes no
  version) and is not shown. The screen says so.
- Names of classes, relationship types, organizations, product models and
  identifier kinds are those of today.
- Each version costs one more index entry per period index, and closing a
  version is no longer a HOT update. Measured above: no visible cost.
- Step 10 reads the same versions through the period index, with
  `jsonb_populate_record` to give the engine rows of the type `cmdb.ci`.
