# Tasks

- [x] ADR 0042: matching per version, exposures per item
- [x] Migration 0046: CVSS 3.x score, policy split, match and exposure
  tables, triggers, schedules (`tests/test_vuln_cvss.py`,
  `tests/test_vuln_match.py`)
- [x] Jobs `vuln.match` and `vuln.snapshot`
- [x] API and OpenAPI: `GET /cis/{ci_id}/vulnerabilities`
- [x] UI: "Vulnerabilities" section on the item page
  (`ui/src/app/ci-vulnerabilities.spec.ts`, `tests/test_e2e_vuln_match.py`)
- [x] Scale test: 100,000 installs, more than 2 million ranges
  (`tests/test_vuln_match_scale.py`)
