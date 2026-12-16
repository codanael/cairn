# Tasks

- [x] ADR 0039: feed mirror layout and incremental import
- [x] Migration 0044: feed tables, vulnerability tables, loaders, schedules
  (`tests/test_vuln_feeds.py`)
- [x] Jobs `vuln.feed_import` and `vuln.check_feeds`; the mirror job
  `python -m cairn.vuln.mirror`
- [x] API and OpenAPI: `GET /feeds`, `GET /feeds/imports`,
  `PATCH /feeds/{code}`
- [x] UI: Feeds page (`ui/src/app/feeds.spec.ts`,
  `tests/test_e2e_vuln_feeds.py`)
- [x] Sample feed files in `tests/data/vuln/`
