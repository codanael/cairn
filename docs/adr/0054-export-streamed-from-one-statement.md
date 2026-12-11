# ADR 0054: Export streamed from one statement, with our own Excel writer

- Status: proposed
- Date: 2026-12-11

Number: the design of phase 6 planned ADR 0054 for the findings of data
quality rules (section 3.3). Steps take the next free number when they
merge, so this ADR takes 0054, and the data quality ADR takes the next one.

## Context

Roadmap item 6.2, step 5 of phase 6 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.1, 4 and 6).
People want the items of a search in a spreadsheet, and a file they can
edit and import again. A search of the filter engine
([ADR 0052](0052-one-filter-engine-compiled-in-the-database.md)) gives
pages of 200 items at most. An export of the whole estate is tens of
megabytes. Several choices are hard to change once scripts and people use
the files: the format of the cells, the rule for formulas, the way the
rows reach the file, and whether we write Excel ourselves.

## Decision

### One statement, read in blocks

`POST /exports/cis` runs one statement: `cmdb.search_rows(query, max)`
(migration 0059). It runs the statement of the search (`cmdb.filter_sql`,
mode `rows`: the same filter, columns and sort, no paging) as the caller.
The first row is the header (`{"columns": [{field, label, kind}]}`); every
other row is a JSON array with one text (or null) per column. Python reads
the rows through a server-side cursor, 1,000 at a time
(`Session.stream`: the same span, metric and log as `fetch`), and writes
each block to the response at once. This is the one stated exception to
rule 4 of `docs/data-access.md` ("one JSON result"): one statement, many
rows. The header is checked by a Pydantic model, each row by its shape.

A set-returning PL/pgSQL function gives its rows when it has them all
(PostgreSQL keeps them in memory up to `work_mem`, then in a temporary
file). So the whole query runs before the first row leaves the database:

- a query that finds more than 100,000 items is refused (422) before the
  file starts, never cut without a word;
- the time limit (60 seconds, `CAIRN_EXPORT_TIMEOUT_MS`, a local
  `statement_timeout` of the transaction) answers 503 before the file
  starts;
- the transaction stays open while the file is sent, and ends with the
  last row or when the reader goes away;
- the file must reach the reader within 15 minutes: past that the
  download stops and the export ends, so a reader that stops reading
  cannot hold a slot, a connection and a transaction for ever.

At most 2 exports run at once in one API process; a third gets 429 with
`Retry-After`. No export job, no stored file (design, question 6).

### Cells as text, in the form of the CSV import

Every cell is the text a file shows: the path of the organization from the
first organization the caller sees (`Group/Retail`), the product model as
`manufacturer/model[/version]`, the stored value of an attribute
(`attrs ->> code`: texts as they are, numbers, `true` and `false`, JSON),
the identifiers of a kind joined by a semicolon and a space, the codes of class, lifecycle and
criticality, item dates and times in ISO 8601 and UTC. With code headers
(`headers=codes`, the default) the columns have the names of the CSV
import (`os` for `os_model`, the attribute code without `attr:`). So a file
with the columns the import knows imports again with no change. An item
with two identifiers of one kind is the one known gap: a cell with two values is
one new value for the import.

Two columns that are not fields of a filter come with this step, for a page
and for an export: `contact:<role>` (the names of the people and teams with
that role, joined by a semicolon and a space) and `rel:<type>:<direction>` (the names of the
linked live items, by name, at most 20, then `and N more`).

### Formula protection in CSV, on by default

A CSV cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage return
gets a leading `'`, so a spreadsheet does not run it. A number written with
digits, spaces, `.` and `,` only (`-5`, `+33 1 23 45 67 89`) cannot call
anything and stays as it is, so phone numbers and negative numbers import
again unchanged. `raw=true` turns the protection off for scripts (design,
question 7).

### Our own Excel writer

No new dependency (ADR 0004; design section 4). `cairn/cmdb/export.py`
writes the minimal OOXML set with the standard library `zipfile`:
`[Content_Types].xml`, `_rels/.rels`, `xl/workbook.xml`,
`xl/_rels/workbook.xml.rels`, `xl/styles.xml` and one sheet. The sheet is
a zip entry written as a stream (a data descriptor gives its size after the
data); the workbook comes after it, so it can name the range of the filter.

- Texts are inline strings: no shared strings table, and a text cell is
  never a formula. Characters XML 1.0 forbids are removed, `_xHHHH_` is
  kept literal, a cell is cut at 32,767 characters.
- Numbers, `true` and `false`, dates and dates with a time are typed cells;
  times are in UTC and the header says so. A value that does not fit its
  type stays a text.
- The header is bold, frozen and has a filter.
- No ZIP64: the sheet stops with an error past 2 GiB (far more than 100,000
  rows of 30 columns need in practice).

### Rights and the log

Every role that reads may export what it reads. A POST is a write for the
roles check and the log of API calls; a search by POST is marked as a read
and left out of the log (ADR 0052). An export is marked with a second mark,
`x-cairn-logged-read`: every role that reads may call it, and the log of
API calls keeps it (who and when, not the content). A bearer token only, no
links with a secret (design, question 5).

### The download in the web UI

The "Export" panel is part of the search page, loaded on first use. The
download calls the generated client itself (`client.post`, with the bearer
token of its interceptors) and saves the answer as a file. A generated
function of the client would land in the first download, which is at its
limit (ADR 0023).

## Consequences

- An export of 100,000 items takes about 2 seconds for CSV and 3 for Excel
  on PostgreSQL 16 (8 columns), and the memory of Python stays at a few
  megabytes whatever the number of rows (`tests/test_export.py`).
- While the database builds the rows, they wait in its memory or in a
  temporary file. 100,000 rows of 30 columns can be a few hundred
  megabytes of temporary file at most.
- The format of the cells is a contract for scripts. A change of it needs a
  new option, not a change of the default.
- If people need formats, several sheets or charts in the file, switch to
  XlsxWriter (BSD-2-Clause) with an entry in `docs/dependencies.md`.
- No automatic test opens the file in Excel. LibreOffice 24.2 opened a file of
  the writer with dates, numbers, true and false, and a formula kept as
  text (manual check, this step).
