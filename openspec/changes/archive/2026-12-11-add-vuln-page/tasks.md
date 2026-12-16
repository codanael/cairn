# Tasks

- [x] ADR 0043: ranking by business impact under tenancy
- [x] Migration 0047: `ci_reach` and its policy, `refresh_reach`, the read
  functions, `run_match` takes the items whose row changed, the view
  `party.ci_contact_info`, the schedule `vuln_reach`
  (`tests/test_vuln_page.py`)
- [x] Jobs `vuln.reach` and the reach after `vuln.match`
- [x] API and OpenAPI: `GET /vulnerabilities`, `GET /vulnerabilities/detail`,
  `GET /vulnerabilities/exposed`
- [x] UI: "Vulnerabilities" page and the CVE page, loaded on first use
  (`ui/src/app/vulnerabilities.spec.ts`, `tests/test_e2e_vuln_page.py`)
- [x] Scale test on the data of step 4 (`tests/test_vuln_page_scale.py`)
