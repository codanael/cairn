# Data quality screens

## Why

Roadmap phase 6, item 6.4, step 8 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.3 and 6).
Step 7 runs the data quality rules every night and keeps their findings
and daily counts, but nobody can see them yet. People want a page with the
rules and their counts, the list of the items that break one rule, a file
of that list, the rules an item breaks on its own page, and administrators
want to write rules with the same condition builder as the search screen.
The words are "Data quality", never "audit" (the owner's decision in step
7). The choices of the run stay those of
[ADR 0056](../../../docs/adr/0056-data-quality-rules-run-on-the-whole-cmdb.md).

## What changes

- Migration 0062: three read functions of the schema `reporting`, all
  SECURITY INVOKER: `quality_items_json` (a page of the findings of a
  rule), `quality_finding_rows` (the same list as the rows of an export
  file) and `ci_quality_json` (the rules an item breaks). They read as the
  caller: the policy of `quality_finding` and the join to `cmdb.ci`.
- API: `GET /quality-rules/{code}/items`, `GET
  /quality-rules/{code}/export` (CSV or Excel, through the export of step
  5: `Session.stream`, the limits, and the log of API calls) and `GET
  /cis/{ci_id}/quality`. Each request is one statement.
- Every file export is now kept in the log of API calls through the
  shared export helper (`keep_in_api_log`), also a GET with no mark: so
  this export is logged like the export of a saved search.
- UI: the condition builder of the search screen becomes a component of
  its own (`condition-builder.ts`, with its data in `filter-data.ts`),
  used by the search screen and by the rule editor. New lazy pages: "Data
  quality" (`/quality`), the page of a rule (`/quality/rules/{code}`) and
  the rule editor (`/quality/rules/new`, `/quality/rules/{code}/edit`,
  administrators). A section "Data quality" on the item page (`@defer`),
  shown only when the item breaks a rule.

## Out of scope

- Dashboards of data quality (step 11).
- A rule editor for a scope with text search (a scope with `text` keeps
  it, but the editor does not show a box for it).
