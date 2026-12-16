# Vulnerability matching and exposures

## Why

Roadmap phase 5, item 5.3 (part 1, step 4 of the phase 5 design). The
feeds (step 3) and the software lists (step 2) are in Cairn, but nothing
says yet which items a CVE affects. Decisions in
[ADR 0042](../../../docs/adr/0042-matching-per-version-exposures-per-item.md).

## What changes

- Migration 0046, in the schema `vuln`:
  - `vuln.cvss3_base_score`: the CVSS 3.0 and 3.1 base score from the
    vector, as in the FIRST specification; `vuln.load_osv` now stores
    `cvss_score` (CVSS 4.0: the vector only);
  - the policies of `vuln.software_list`, `vuln.software_item` and
    `vuln.list_ci` are split into read and write policies: only the list's
    own organization (or an administrator) can change a list;
  - `vuln.version_match` (one result per distinct version and
    vulnerability), `vuln.exposure` (periods per item and CVE),
    `vuln.exposure_daily` (daily counts), `vuln.dirty` and
    `vuln.match_queue`;
  - triggers that mark what changed and queue one `vuln.match` job;
  - `vuln.run_match`, `vuln.snapshot`, `vuln.ci_vulnerabilities_json`;
  - schedules: hourly sweep, weekly full check, daily snapshot.
- Jobs `vuln.match` and `vuln.snapshot` (worker).
- API: `GET /cis/{ci_id}/vulnerabilities` (`include=dependencies`,
  `state`, `limit`, `offset`).
- UI: a "Vulnerabilities" section on the item page.

## Out of scope

- NVD and other feeds that disagree (step 6), VEX (step 8).
- Exceptions and risk acceptance, the vulnerability pages and reports
  (later steps).
