# Tasks

- [x] ADR 0044: the NVD feed, matching by CPE, and NVD over OSV
- [x] Migration 0048: the feed, `load_nvd`, `cvss_feed`, matching by CPE,
  `ci_package` and its sync, the status `exact`
  (`tests/test_vuln_nvd.py`)
- [x] Mirror job: NVD API 2.0 pages, windows, pauses, API key
  (`tests/test_vuln_nvd_mirror.py`)
- [x] Import job: the kind `nvd`
- [x] API and OpenAPI: feed kind `nvd`, `status=exact`, reasons of an
  identifier
- [x] UI: "less exact" on reasons, the filter
  (`ui/src/app/vuln-nvd.spec.ts`, `tests/test_e2e_vuln_nvd.py`)
- [x] Scale test: first import of 300,000 records (20,000 by default, extrapolated)
  (`tests/test_vuln_nvd_scale.py`)
