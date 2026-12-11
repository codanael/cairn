# The NVD feed and matching by CPE

## Why

Roadmap phase 5, item 5.2 (part 2, step 6 of the phase 5 design). OSV
covers libraries with exact package ranges. Products that are not packages
(servers, appliances, commercial software) are only known to NVD, by a CPE
name, and NVD is the reference for the record and the CVSS score of a CVE.
Decisions in
[ADR 0044](../../../docs/adr/0044-nvd-feed-cpe-matching-and-feeds-that-disagree.md).

## What changes

- Migration 0048, in the schema `vuln`:
  - the feed `nvd` (kind `nvd`, off until an administrator turns it on);
  - `vuln.load_nvd` and its helpers (`vuln.nvd_head`, `vuln.nvd_cvss`,
    `vuln.nvd_matches`, ...): records, CVSS, one statement per CPE product;
  - `vulnerability.cvss_feed`: NVD writes the record and its CVSS data;
    OSV gives the CVSS data while NVD has none;
  - matching by CPE (less exact), packages `pkg:cpe/...` for SBOM
    components with a CPE and no purl, the CPE of a package from an SBOM;
  - `vuln.ci_package`: items with a `purl` or `cpe` identifier as lists of
    one, kept in step by the matcher;
  - the status `exact` of the CVE pages.
- Mirror job: the NVD API 2.0 (full set, then windows of last modified
  CVEs), with the pauses of NVD and an optional API key read by its secret
  name (`CAIRN_VULN_NVD_SECRET`).
- API: the feed kind `nvd`; `status=exact` on `GET /vulnerabilities` and
  `GET /vulnerabilities/exposed`; the reasons of an exposure may name an
  identifier of the item (`list_id` null, `source` `identifier`).
- UI: reasons say "less exact: matched by CPE name"; the Vulnerabilities
  page offers "Without less exact matches (CPE)".

## Out of scope

- The rule "only the vendor feed counts for its packages" (Red Hat, step 8).
- A screen to set the CPE product of a package by hand.
- The platform part of NVD configurations (AND nodes): left out, so CPE
  matches are less exact.
