# Vulnerability feeds: framework, mirror job, OSV, KEV and EPSS

## Why

Roadmap phase 5, item 5.2 (part 1, step 3 of the phase 5 design). To say
which items a CVE affects and how urgent it is, Cairn needs the public
vulnerability feeds, read from an internal mirror only (ADR 0006). Decisions
in [ADR 0039](../../../docs/adr/0039-feed-mirror-layout-and-incremental-import.md).

## What changes

- Migration 0044, in the schema `vuln`:
  - `vuln.feed`, `vuln.feed_import`, `vuln.feed_file`, `vuln.feed_doc`;
  - `vuln.vulnerability`, `vuln.vuln_alias`, `vuln.epss`, `vuln.affected`,
    `vuln.affected_range` (keys of `vuln.version_key`, by a trigger);
  - the loaders `vuln.load_osv`, `vuln.load_kev`, `vuln.load_epss`;
  - the schedules `vuln_feed_import` (every 2 hours) and
    `vuln_check_feeds` (daily, 48 hours without a successful import).
- Jobs `vuln.feed_import` and `vuln.check_feeds` (worker); the mirror is set
  by `CAIRN_VULN_MIRROR` (an https address or a folder).
- `python -m cairn.vuln.mirror`: the mirror job (OSV, KEV, EPSS), and
  `index` for a folder filled by hand.
- API: `GET /feeds`, `GET /feeds/imports`, `PATCH /feeds/{code}`
  (administrators).
- UI: a "Feeds" page (state, date of the data, last imports, documents that
  could not be read), loaded on first use.

## Out of scope

- NVD (step 6) and Red Hat CSAF VEX (step 8).
- Matching and exposures (step 4): nothing is matched yet.
- The Helm chart: the worker's `CAIRN_VULN_MIRROR` setting and the CronJob
  of the mirror job come with the deployment change.
