# The filter engine: fields, groups, sort and paging

## Why

Roadmap phase 6, item 6.1, step 1 (design
`docs/design/phase6-search-quality-reporting.md`, sections 2 and 6). People
need to find items with any condition on any field, and the later steps of
phase 6 (export, saved searches, data quality rules, dashboards, bulk
changes) all run the same filters. Decisions in
[ADR 0052](../../../docs/adr/0052-one-filter-engine-compiled-in-the-database.md).

## What changes

- Migration 0056: the functions `cmdb.filter_fields`, `filter_check`,
  `filter_where`, `filter_sql` and `search_json` (and their helpers), all
  SECURITY INVOKER. They check a JSON query against the metamodel and build
  one statement that reads every value from the query as its parameter.
- API: `POST /search/cis`, `POST /search/check`,
  `GET /classes/{code}/filter-fields` and `GET /search/sql`
  (administrators). The two POSTs are reads: every role may call them and
  the log of API calls leaves them out. A search has a time limit of 10
  seconds (`CAIRN_SEARCH_TIMEOUT_MS`). OpenAPI and the UI client
  regenerated.
- `GET /cis` does not change.

## Out of scope

- Link tests, contact tests and identifier fields (step 2), search inside
  attributes (step 3), the search screen (step 4), export (step 5) and the
  later steps. The engine refuses their keys with a plain message.
