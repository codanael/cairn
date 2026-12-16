# Search inside attributes

## Why

Roadmap phase 6, item 6.1, step 3 (design
`docs/design/phase6-search-quality-reporting.md`, sections 2.1, 2.6 and 6).
People search for a part of a host name, an IP address or a serial number,
and do not know in which field it is. The filter engine of steps 1 and 2
refused the key `text` of a query ("later"). This step fills it, under the
safety rules of
[ADR 0052](../../../docs/adr/0052-one-filter-engine-compiled-in-the-database.md).

## What changes

- Migration 0058: the immutable function `cmdb.ci_search_text(name, attrs)`
  (the lower case text of the name and of the text and number values of the
  attributes), a GIN trigram index on it for live items, a GIN trigram index
  on the lower case value of `cmdb.ci_identifier`, and the key `text` of a
  query: at most 5 words and 200 characters; an item matches when every word
  is a part of its search text or of one of its identifiers. `%`, `_` and
  `\` are plain characters. `cmdb.filter_top` and `cmdb.filter_where` of
  migration 0056 are replaced in full. No new column, no SECURITY DEFINER
  function, no new extension (`pg_trgm` is there since migration 0006).
- API: the query model of `POST /search/cis`, `POST /search/check` and
  `GET /search/sql` takes `text`. `GET /cis` takes `everywhere=true`: `q` is
  then searched the same way. OpenAPI and the UI client regenerated.
- UI: the search box of the item list gets "Search in: Name / Everywhere".
  The choice stays in the address (`in=everywhere`). The list stays on
  `GET /cis`.

## Out of scope

- The search screen (step 4).
- Labels of lookup values, names of contacts, attached files (design
  section 2.6).
