# Export to CSV and Excel

## Why

Roadmap phase 6, item 6.2, step 5 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.1, 4 and 6).
People need the result of a search in a spreadsheet, and a file they can
edit and import again. The filter engine of steps 1 to 4 gives pages of
200 items at most. This step writes all the items of a search (up to
100,000) to a CSV or an Excel file, under the safety rules of
[ADR 0052](../../../docs/adr/0052-one-filter-engine-compiled-in-the-database.md).
The choices are in
[ADR 0054](../../../docs/adr/0054-export-streamed-from-one-statement.md).

## What changes

- Migration 0059: `cmdb.search_rows(query, max)` gives the rows of a query
  for an export (a header, then one list of texts per item), with the same
  statement as the search and without paging (`cmdb.filter_sql`, new mode
  `rows`). A query that finds more than `max` items is refused before the
  first row. Two new columns, for a page and for an export:
  `contact:<role>` and `rel:<type>:<direction>`. `cmdb.filter_columns` and
  `cmdb.filter_sql` of migration 0056 are replaced in full. No table, no
  SECURITY DEFINER function.
- API: `POST /exports/cis?format=csv|xlsx&separator=comma|semicolon&headers=codes|labels&raw=false`.
  Body: `{"query": ...}`. Every role that reads may call it; it is in the log
  of API calls (a new mark, `x-cairn-logged-read`). At most 100,000 items,
  60 seconds (`CAIRN_EXPORT_TIMEOUT_MS`) and 2 exports at a time per API
  process (a third gets 429). `Session.stream` reads the rows from a
  server-side cursor in blocks of 1,000.
- CSV: UTF-8 with a byte order mark, CRLF, comma or semicolon (then a
  decimal comma). Code headers are the columns of the CSV import. A cell
  that a spreadsheet would run as a formula gets a leading `'`, unless
  `raw=true`.
- Excel: our own minimal writer on `zipfile` (no new dependency): one sheet,
  inline strings, number, date and true/false cells, a bold frozen header
  with a filter. The sheet is a zip entry written as a stream.
- UI: an "Export" panel on the search screen (format, separator, column
  names, Download). It stays in the lazy chunk of the search page. The
  download is a call of the generated client itself, with the bearer token
  of the interceptors, not a new generated function in the first download.
  OpenAPI and the UI client regenerated.

## Out of scope

- Export of a saved search by URL (step 6, with saved searches).
- Export jobs, stored files and exports sent by mail (phase 7).
- The columns `contact:<role>` and `rel:<type>:<direction>` in the column
  picker of the search screen (they work through the API and the address).
