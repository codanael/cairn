# Decisions on a vulnerability and exposure over time

## Why

Roadmap phase 5, item 5.3 (part 3, step 7 of the phase 5 design). Cairn
ranks the vulnerabilities of the estate (step 5), but a person cannot yet
say "this item is not affected" or "we accept this risk until March". The
lists then stay full of exposures that were already checked, and nobody can
see how the exposure of the estate changes over time.
Decisions in
[ADR 0045](../../../docs/adr/0045-decisions-on-a-vulnerability-vex.md).

The review of step 6 found a risk: the CPE product of a package was set by
the first SBOM that gave one, for every organization, so one unit could
change the CPE matches of the others. This change fixes it.

## What changes

- Migration 0049, in the schema `vuln`:
  - `vuln.decision` (status, justification, note, end date, who and when,
    revocation), never changed or deleted, only revoked;
  - the view `vuln.current_decision`: the decision in force per item and
    vulnerability, read as the caller;
  - `vuln.decide`, `vuln.revoke_decisions`, `vuln.decisions_json`,
    `vuln.trend_json`;
  - the lists, counts and ranking leave out the exposures decided "not
    affected" or "false positive" (a filter shows them); accepted risks and
    mitigations stay, lower;
  - `vuln.snapshot` counts the decided pairs apart
    (`exposure_daily.dismissed`);
  - matching by CPE uses the CPE name of each list (and the items' own
    `cpe` identifiers), not the CPE product of the global package.
- API: `POST /vulnerabilities/decisions`,
  `POST /vulnerabilities/decisions/revoke`,
  `GET /vulnerabilities/decisions`, `GET /vulnerabilities/trend`; the
  filter `decision` on `GET /vulnerabilities`,
  `GET /vulnerabilities/exposed` and `GET /cis/{ci_id}/vulnerabilities`.
- UI: "Decide" on the CVE page (one or many items) and in the
  Vulnerabilities section of the item page, the history of decisions with
  "Revoke", and the trend of open exposures on the Vulnerabilities page.

## Out of scope

- A decision for one package only on an item (the design's optional
  `package_id`): a decision covers the item and the vulnerability.
- Decisions from a VEX file of a tool (a source; `decision.source_id` is
  ready).
- A two-step approval by the RSSI (owner question 3, follow-up).
