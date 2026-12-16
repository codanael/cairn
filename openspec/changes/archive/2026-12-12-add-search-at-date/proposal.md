# Search and export at a past date

## Why

Roadmap phase 6, item 6.5, step 10 (design
`docs/design/phase6-search-quality-reporting.md`, sections 2.1, 5 and 6).
Step 9 shows one item at a past date. People also want a list as of a
date: "how many servers did we have on 1 June", "which servers ran this
application last month", and the export of that list for an audit. The
history already holds the versions with their periods. The choices are in
[ADR 0057](../../../docs/adr/0057-past-state-is-read-from-history.md),
section "Step 10".

## What changes

- Migration 0065: the key `at` of a query of the filter engine (it was
  refused with "this key comes in a later version"). With `at`, the whole
  query (class, fields, attributes, link tests, identifiers, text, columns,
  sort, total) runs on the versions valid at that time, read from
  `cmdb.ci_history`, `cmdb.ci_rel_history` and
  `cmdb.ci_identifier_history`, as the caller. Contact tests,
  `contact:<role>` columns and `last_seen_at` are refused at a date with a
  plain message. A quality rule refuses a scope with `at`.
- API: `at` in the query of `POST /search/cis`, `POST /search/check`,
  `POST /exports/cis` and the saved searches. The file of an export at a
  past date carries that date in its name.
- UI: the field "As of" of the search page, kept in the address; the line
  "The CMDB as it was on ..." with "Back to today"; the items of such a
  list open on the page "Item at a date".

## Out of scope

- Contacts, software, exposures, claims and impact as of a date (design
  section 5.4).
- A list of what changed between two dates (design question 15).
- Bulk changes (not built yet; they will be hidden at a date).
