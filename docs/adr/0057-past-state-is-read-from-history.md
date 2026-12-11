# ADR 0057: Past state is read from history

- Status: proposed
- Date: 2026-12-11 (step 10 added the same day)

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

## Step 10: search and export at a past date

Added with migration 0064 (design section 5, step 10).

### The key `at` of a query runs the whole query on the versions of that time

A query of the filter engine (ADR 0052) may hold `at`, in the same forms
as above (a date alone is the end of that day in UTC; no offset is UTC).
The engine then builds the same statement, with one change: the alias `c`
is not the table `cmdb.ci` but the versions of `cmdb.ci_history` valid at
that time and not deleted, turned back into rows of `cmdb.ci`
(`jsonb_populate_record`). So class, field and attribute tests, sort,
columns, total, page and export work unchanged. The other parts read
their own history at the same time:

- a link test reads the relationship versions valid at that time (through
  the index on their end) and the item at the other end through its own
  version then (the primary key of `ci_history`);
- `identifier:<kind>`, the words of `text` and the identifier columns read
  the identifiers at that time (`cmdb.ci_identifiers_at`, the rule of
  `cmdb.ci_state_at`);
- `older_than` and `within_next` count from that time (or from now when it
  is later);
- the column `rel:<type>:<direction>` gives the items linked then, with
  their names then.

A time in the future gives the CMDB as it is now (the current versions
are valid until `infinity`). Null or no `at` reads the live tables, as
before.

### What is not available at a date is refused

The engine refuses, with a plain message and 422, the parts the history
does not hold: contact tests and `contact:<role>` columns ("contacts are
not kept as of a date"), and the field `last_seen_at` in a test, a column
or a sort ("a heartbeat writes no version"). `end_of_support` and
`eol_status` are computed from the product models of today and the date
of today. A data quality rule checks the CMDB of today: a scope with `at`
is refused. A saved search may keep a date.

### Safety and tenancy stay those of ADR 0052 and of step 9

The time stays in the parameter: the statement reads
`cmdb.filter_at($1)`, a fixed text, so the text holds no value of the
query. Names still come from the metamodel. Every new function is
SECURITY INVOKER and STABLE (or IMMUTABLE), and the statement runs as the
caller, so the policies of the history tables decide what a scoped caller
counts, finds and exports at a date: only the items that were theirs
then, the relationships written while both ends were theirs and whose
other end is theirs at that time, and the identifiers written while the
item was theirs.

### Cost

For the owner, the versions valid at a time come through the GiST index
`ci_history_period`. Under row level security PostgreSQL uses an index
only for a LEAKPROOF condition, and `@>` on a range is not one, so a
scoped caller reads `ci_history` through its policy (one sequential scan;
the large seed with ten versions per item holds about 58,000 versions).
The versions of one item and the relationships of one item are read with
`valid_from <= T and valid_to > T` (LEAKPROOF comparisons) on the primary
key and the indexes on the two ends, for every caller. The time is a
plain call of a small SQL function that PostgreSQL inlines, so the planner
knows it and chooses these indexes. On the large seed with ten versions
per item (PostgreSQL 16), a page as of a date takes 20 to 500
milliseconds as the owner and 40 to 400 milliseconds as a scoped caller,
against 5 to 90 milliseconds now; the time limit of a page stays 10
seconds. `tests/test_search_at_date.py` measures it (best of 3 runs) and
keeps the plans in the file named by `CAIRN_SEARCH_AT_TIMES`.
