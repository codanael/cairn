# An item at a past date

## Why

Roadmap phase 6, item 6.5, step 9 (design
`docs/design/phase6-search-quality-reporting.md`, sections 5 and 6).
People want to see an item as it was at a past date, for an audit or after
an incident: its fields, attributes, relationships and identifiers. The
history already keeps every version with its period, so no new data is
needed. The choices are in
[ADR 0057](../../../docs/adr/0057-past-state-is-read-from-history.md)
(the design called it ADR 0055).

## What changes

- Migration 0064: two GiST indexes on the period of `cmdb.ci_history` and
  `cmdb.ci_rel_history`; the two ends of a relationship version as
  generated columns with btree indexes (they replace the indexes on the
  JSON expressions, so a scoped caller uses them too); the function
  `cmdb.ci_state_at(item, time)`, SECURITY INVOKER.
- API: `GET /cis/{ci_id}/state?at=...`, one statement. `at` is ISO 8601
  with an offset; without an offset it is UTC; a date alone is the end of
  that day in UTC; left out it is now. 404 when the item did not exist then
  or the caller could not read it then.
- The history of an item (`GET /cis/{ci_id}/history`) finds the
  relationship versions through the new columns.
- UI: the lazy page "Item at a date" (`/cis/{id}/at?at=...`), read only,
  with a date and time field and a link "See this item today"; the history
  section of the item page links each line to the item at its date.

## Out of scope

- Search and export as of a date, the `at` key of the engine (step 10).
- Contacts, software, vulnerabilities, impact, the location path and
  `last_seen_at` as of a date (design section 5.4): the page says so.
