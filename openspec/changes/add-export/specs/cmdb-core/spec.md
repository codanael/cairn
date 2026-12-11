# Delta for cmdb-core

## ADDED Requirements

### Requirement: Export the items of a query

`POST /exports/cis` SHALL write the items of a query, with its columns and
its sort order, as a CSV file (`format=csv`, the default) or an Excel file
(`format=xlsx`). It SHALL run the statement of the search without paging,
as the caller, and SHALL write the file as the rows come, without holding
it whole in memory. An export SHALL hold at most 100,000 items: a query
that finds more SHALL be refused (422) before the file starts.

#### Scenario: AC1 a CSV file imports again with no change

- **WHEN** a client exports the demo estate, class by class, as CSV with
  code headers (comma or semicolon) and the columns the CSV import knows,
  and sends the file to `POST /imports/cis`
- **THEN** every row is "unchanged"

#### Scenario: AC2 the Excel file

- **WHEN** a client exports items with every data type and hostile texts
  as `xlsx`
- **THEN** the file holds the six parts of the minimal set (content types,
  relationships, workbook, its relationships, styles, one sheet), every part
  is valid XML, texts are inline strings and never formulas, characters XML
  forbids are removed, numbers, true and false, dates and dates with a time
  (in UTC) are typed cells, and the header is bold, frozen and filtered

#### Scenario: AC3 100,000 rows

- **WHEN** a client exports 100,000 items as CSV and as Excel
- **THEN** each export ends within the time limit (60 seconds), the file is
  sent in many chunks, and the memory of the process does not grow with
  the number of rows; one more item gives 422

### Requirement: Safe files

A CSV cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage return
SHALL get a leading `'`, unless it is a number written with digits, spaces,
`.` and `,` only, or the client asks `raw=true`. The file name of
`Content-Disposition` SHALL hold only `cairn-`, a class code of plain
letters, digits and `_` (else `items`), the date and the extension.

#### Scenario: AC4 CSV injection and header injection

- **WHEN** items hold formulas, DDE calls, tabs, markup and control
  characters, and a query names a class with a line break, a quote or a
  path
- **THEN** the formula cells start with `'` (and come back as stored with
  `raw=true`), phone numbers and negative numbers stay as they are, the
  hostile class is refused with 422 and no header of the answer holds it

### Requirement: Export under tenancy, rights and the log of API calls

An export SHALL hold only what the caller may read: items, organizations,
contacts and linked items. Every role that reads SHALL be allowed to
export. The log of API calls SHALL keep each export (who and when, not the
content). At most 2 exports SHALL run at once in one API process; a third
SHALL get 429.

#### Scenario: AC5 another unit

- **WHEN** a caller of unit A exports every item with its contacts and
  linked items, a search for names of unit B and a search on the group, as
  CSV and as Excel
- **THEN** nothing of unit B shows, a shared server names only its links
  to unit A, and an administrator gets the items of unit B with the same
  query

#### Scenario: AC6 rights, log and limits

- **WHEN** a reader, a token with no role and a third export at once call
  the export
- **THEN** the reader gets the file, the token with no role gets 403, the
  third export gets 429 with `Retry-After`, the log of API calls holds
  each of them, and a reader that goes away gives the slot back
