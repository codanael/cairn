# The CVE page ranked by business impact

## Why

Roadmap phase 5, item 5.3 (part 2, step 5 of the phase 5 design). Cairn
knows which items have which vulnerability (step 4), but the driving use
case is still open: when a new CVE drops, rank what it touches by business
impact, within minutes, without telling a unit about another unit.
Decisions in
[ADR 0043](../../../docs/adr/0043-ranking-by-business-impact-under-tenancy.md).

## What changes

- Migration 0047, in the schema `vuln`:
  - `vuln.ci_reach` (what the failure of each exposed item reaches, per
    organization), with a policy that needs both organizations;
  - `vuln.refresh_reach`, run by the worker after each match and by the
    nightly job `vuln.reach`;
  - `vuln.vulnerabilities_json`, `vuln.vulnerability_detail_json`,
    `vuln.vulnerability_exposed_json`;
  - `vuln.run_match` also takes the items with a software list whose row
    changed since its last run (`vuln.match_mark`): an item that comes back
    is matched at the next run;
  - the view `party.ci_contact_info`, published by the party module.
- Job `vuln.reach` (nightly); the job `vuln.match` computes the reach of
  the new exposed items.
- API: `GET /vulnerabilities` (ranked, with filters),
  `GET /vulnerabilities/detail?id=`, `GET /vulnerabilities/exposed?id=`.
- UI: a "Vulnerabilities" page (ranked list with filters and the
  organization filter) and the page of one vulnerability.

## Out of scope

- Decisions on a vulnerability (VEX) and the trend (step 7).
- Telling a unit about items of other organizations under its services
  (owner question 7).
