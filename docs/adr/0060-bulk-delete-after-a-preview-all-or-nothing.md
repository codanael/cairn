# ADR 0060: Bulk delete and bulk modify after a preview, all or nothing

- Status: proposed
- Date: 2026-12-12

Number: the design of phase 6 does not name an ADR for bulk changes. Steps
take the next free number when they merge, so this ADR takes 0060.

## Context

Roadmap item 6.7, part 1, step 13 of phase 6 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.6 and 6).
People clean up the CMDB after a migration or a decommission: tens or
hundreds of items at once. One by one is slow; a delete of many items by
mistake is costly. Before a delete, people want to know what goes with the
items. What goes with an item lives in several modules (contacts in
`party`, linked records in `recon`, software lists and vulnerabilities in
`vuln`), and `cmdb` must not depend on them (ADR 0003: modules talk through
what they publish, and `party`, `recon` and `vuln` already depend on
`cmdb`).

## Decision

### The items: a list of ids or a query

`POST /bulk/cis/delete` names its items in one of two ways: `ids` (at most
2,000) or `query`, a query of the filter engine (ADR 0052) whose live
results are taken as the caller, at most 2,000 (`cmdb.search_ids`). A
query with a date (`at`) is refused: a change applies to the items of
today. 2,000 items in one statement take about 5.5 seconds with all
triggers on the large seed (PostgreSQL 16).

### A preview first; apply is all or nothing

Without `apply`, the call is a preview and writes nothing
(`cmdb.delete_preview` is STABLE, so PostgreSQL refuses a write in its
statements and in those of the STABLE functions it calls).
It gives the number of items, a token of the set (md5 of the sorted ids),
the ids that are not live items the caller may read, the items by class,
the items the caller may not delete with the reason, the relationships
deleted with the items, what depends on them, and what else goes away.
`GET /cis/{ci_id}/delete-preview` gives the same for one item; the item
page shows it before the user confirms a delete.

With `apply`, `cmdb.bulk_delete` locks the live items of the set, compares
their number with `expected_count` (required) and their token with
`expected_token` (when given), and answers 409 when the set changed since
the preview. Then one `update` soft-deletes them in the change set of the
request. A reason is required (422 in the API, CMD01 in the database). The
triggers that exist check the `delete` right on the class and the write
scope of every row: the first refusal (CMD03, 403) cancels the whole call.
The preview computes the same rules (`rights.may`, `rights.may_write_org`)
only to name the refused items first. Each item keeps its history and can
be restored from "Deleted items" (ADR 0027). The call is a POST, so the log
of API calls keeps it, with its change set (ADR 0014).

### What else goes away: one function per module, under one name

A module publishes `<schema>.ci_delete_effects(uuid[])`: SECURITY INVOKER,
STABLE, a JSON array of `{code, label, count}` for the items. The preview
finds these functions in `pg_proc` by their name and signature, among
the STABLE, SECURITY INVOKER ones the owner of the tables of Cairn owns,
and calls each by the name it read there, never from the input. A role
that may create functions cannot add one: it would not be the owner. Migration 0068 adds four: identifiers
(`cmdb`), contacts (`party`), linked records (`recon`), software lists and
open vulnerabilities (`vuln`). A new module adds its own function; `cmdb`
does not change. A list in a table was the other choice: it needs its own
policy and grants, for no gain.

### Under read isolation

Everything runs as the caller. A scoped caller sees a relationship only
when they may read both ends (migration 0016), but the cascade of a delete
(a reviewed SECURITY DEFINER trigger) also deletes the relationships to
items they may not read. Counting those would need a new SECURITY DEFINER
function; we do not add one. The preview says `read_isolated`, and the
screen says that such relationships are deleted too and not counted. What
depends on the items comes from the reviewed walk
`cmdb.impacted_by_set_full`, as the impact view: the items the caller may
read, with their highest criticality, and a count of the others, never
their names.

## Consequences

- A delete by mistake needs a preview, a reason and a button that names the
  count; it is one change set, and each item can be restored.
- A set changed by someone else between the preview and the apply is never
  deleted in part: the user sees the new preview.
- A write rule that is not a right (for example an item whose stored
  attributes no longer match its class) is not in the preview; on apply it
  refuses the whole call with its message (422), as a single delete does.
- The preview does not count relationships to items the caller may not
  read.
- Step 14 (bulk modify) reuses the selection, the page and the 409 check
  (see below).

## Step 14: bulk modify

Roadmap item 6.7, part 2 (migration 0069). The same choices, for a change
of many items.

- **The items and the check of the set** are those of the bulk delete:
  `ids` or `query`, at most 2,000, the count and the token of the
  preview, 409 when the set changed.
- **The fields.** `changes` names the fields to change: `lifecycle`,
  `organization_id`, `criticality`, `product_model_id`, `os_model_id`,
  and `attrs`, a merge patch of attributes (null empties one). A key left
  out does not change. The name and the identifiers are not changed in
  bulk: they are unique to each item. A value no item can take (an unknown
  state, an organization that is unknown, not readable or inactive) is
  refused for the whole call (422) before anything else.
- **The preview** (`cmdb.update_preview`, STABLE, as the caller) gives the
  items whose values change and those that have them already, the number
  of items per field, the old and new values of the first 50 items, and
  the items that would be refused with every reason: no `update` right on
  the class, no write access to the organization of the item or to the one
  chosen, a lifecycle change the rules do not allow, an attribute the class
  does not define, a value of the wrong type, a required attribute
  emptied, a model of a kind the class does not take, and a field a source
  manages. It computes these rules with the functions the triggers use
  (`rights.may`, `rights.may_write_org`, `cmdb.lifecycle_transition_error`,
  `cmdb.attr_value_ok`, `cmdb.model_problem`); the triggers still decide.
  A uniqueness rule (409) and the rules of the packs (racks, subnets,
  licences) are checked on apply only, as for the CSV import.
- **The lock against the sources.** A change by hand is a claim of
  `manual` (ADR 0030): the next sync no longer changes the field. The
  preview says on how many items the change puts this lock (`locks.items`)
  and on how many a source gives one of the fields today
  (`locks.sourced`). A field a source manages (a claim of a source that
  ranks before `manual`) is refused, as for an edit of one item. `recon`
  publishes `recon.source_claims(items, fields)` for this; `cmdb` calls
  it, as `cmdb.import_cis` already calls `recon.import_cis_managed`. The
  rule stays in one place: the claims of `recon`.
- **Apply** (`cmdb.bulk_update`) locks the set, checks it, then changes the
  items whose values change in one `update`, in the change set of the
  request with its required reason. An item that has the values already is
  not written. The triggers that exist check every rule and write one
  version per item and the manual claims; one refusal cancels the whole
  call (403 or 422). The call is a POST: the log of API calls keeps it.
- No new SECURITY DEFINER function, no new table.

Consequences of step 14:

- A change of many items by mistake needs a preview, a reason and a button
  that names the count. It is one change set: the history of each item
  shows the old values and the reason.
- A bulk change locks the fields it changes against the sources, like any
  edit by hand; the preview says so first. Unlocking is per item and field
  (`DELETE /cis/{ci_id}/claims/{attr}`).
- `cmdb` calls one more function of `recon` by its name. If `recon` moves
  to its own service, this check moves with the claims.
