# Tasks

- [x] Migration 0022: kinds, identifiers, history, rules, keys, triggers, CSV import, row level security
  (AC1-AC7, `tests/test_identifiers.py`)
- [x] API: identifiers on items, identifier endpoints, rules, history, duplicates report (AC1-AC8,
  `tests/test_identifiers.py`)
- [x] UI: identifiers on the item page and form, rules page, duplicates page (AC9, AC10,
  `ui/src/app/identifiers.spec.ts`, `tests/test_e2e_identifiers.py`)
- [x] Plan check of the duplicates report on the large seed (AC8)
- [x] `openapi.json` and the UI client regenerated; ADR 0024, roadmap, data model and data access updated
- [x] Review fixes: duplicates report near linear (prefix filter of trigrams), no lost update of identifiers, rules
  locked by writes, CSV dry run checks every rule, keys written by triggers only, typed attribute values, cut values
  in messages (AC11-AC14, `tests/test_identifiers.py`)
