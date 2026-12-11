# Tasks

- [x] Migration 0059: `cmdb.search_rows`, mode `rows` of `cmdb.filter_sql`,
  the columns `contact:<role>` and `rel:<type>:<direction>`
  (`tests/test_export.py`, AC1, AC5)
- [x] `Session.stream`, the CSV and the Excel writers, `POST /exports/cis`,
  OpenAPI and UI client (`tests/test_export.py`, AC1 to AC6)
- [x] Search screen: the Export panel (`ui/src/app/search-export.spec.ts`,
  `tests/test_e2e_export.py`, AC7)
- [x] 100,000 rows: time and memory measured; data access page, roadmap and
  ADR 0054 written
