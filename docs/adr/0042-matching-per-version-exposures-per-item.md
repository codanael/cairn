# ADR 0042: Matching per version, exposures per item, and feeds that disagree

- Status: proposed
- Date: 2026-12-10

## Context

Phase 5, step 4 (roadmap 5.3, part 1). The estate has software lists (ADR
0038) and the feeds have statements with version ranges (ADR 0039). Cairn
must now say which items have which vulnerability, keep the history of it,
and do it at the size of the design: 100,000 installs of 20,000 to 50,000
distinct versions, 2 million ranges. A version or a range that cannot be
compared must never count as "safe". No new dependency, extension or
SECURITY DEFINER function.

## Decision

- **Match versions, not installs.** `vuln.version_match` holds, per package
  version, vulnerability and feed, the answer of the feed: `affected` (a
  range holds the version), `to_check` (the version has no key in the
  scheme of the range, a range cannot be read, or the statement has no
  range: never "safe"), or `not_affected` (a vendor statement). It keeps the
  statement that decided and the first fixed version. It is global: it
  names no item and no organization, like the package versions.
- **Feeds that disagree.** Each feed keeps its own row. A library is
  affected when any feed says `affected` (or `to_check`). The rule "only the
  vendor feed counts for its packages" (Red Hat) comes with step 8. A match
  in the scheme `generic` is kept and marked less exact.
- **Exposures per item and vulnerability, as periods.** `vuln.exposure` has
  one row per period: opened when an item gets a vulnerability, closed with
  a reason (`fixed`, `removed`, `item_gone`, `feed`, `list_gone`). A partial
  unique index allows one open period per pair; going back to a bad version
  opens a new period. The reasons (package, version, list, feed) are not
  stored again: they are read with a join of `list_ci`, `software_item` and
  `version_match`. An item that is retired, disposed or deleted has no open
  exposure. A package with no version on a list is `to_check` for every
  vulnerability that names the package.
- **What changed drives the work.** Triggers write `vuln.dirty`: new
  versions and refreshed keys (their package), statements of feeds added or
  removed (the packages of the estate they name), list items changed (the
  list), lists that reach or leave an item (the item). They run as the
  writer, so an upload or a sync run marks its own changes. A statement that
  adds to `dirty` queues the job `vuln.match`, at most one at a time: the one
  row of `vuln.match_queue` is turned on in the same statement as the job is
  added, and the job turns it off when it starts. A writer that finds a
  job waiting holds a share lock on that row until it commits, so the job
  cannot start before the writer's rows of `dirty` are visible to it. A
  scoped caller may add
  only this job, with an empty payload (a policy on `jobs.job`).
- **The matcher** (`vuln.run_match`, as the owner, one at a time) takes the
  rows of `dirty`, matches the versions of the dirty packages, then
  computes the wanted pairs of the items touched and opens, closes and
  updates their exposures, all set-based. It also takes the items with an
  open exposure that are gone or moved to another organization. An hourly
  sweep catches a change whose job failed and closes the exposures of items
  retired since; the weekly full run (`full`) rebuilds everything and is the
  check: on right tables its counts of changes are 0, and the job logs a
  warning otherwise.
- **Close reasons.** `item_gone` when the item is retired, disposed or
  deleted; `feed` when the software of the item did not change in this run;
  `fixed` when the item still has a package the vulnerability names (in
  another version); `list_gone` when no list reaches the item any more;
  else `removed`.
- **Daily counts.** `vuln.exposure_daily` (day, organization, severity, KEV
  flag: open pairs and items at the end of the day, opened and closed that
  day), written by the daily job `vuln.snapshot`. The trend survives if old
  closed exposures are removed one day.
- **CVSS.** `vulnerability.cvss_score` is the CVSS 3.0 or 3.1 base score of
  the vector, computed in SQL (`vuln.cvss3_base_score`, immutable) with the
  weights, the order of operations and the Roundup functions of the FIRST
  specifications. The loader of OSV stores it, and the severity from it when
  the advisory gives no word. A CVSS 4.0 vector is kept with no score: its
  score needs the lookup table of the specification.
- **Who reads and writes.** `exposure` and `exposure_daily` have row level
  security on the organization of the item; every reader also joins
  `cmdb.ci` as the caller. Only the worker writes them. The item page reads
  the exposures of what the item depends on with the reviewed walk
  `cmdb.depends_on_set_full`, joined to `cmdb.ci` as the caller: an item of
  another organization is counted, never named, and its exposures are not
  read (owner question 7). The software list policies of migration 0043 are
  split into read and write policies: a scoped caller writes a list only in
  its write scope (or the list of an item it may write now), never a list
  it only reads through an image it holds.

## Consequences

- On PostgreSQL 16, a full match of 50,000 versions, 100,000 installs and
  2 million ranges opens 200,000 exposures in about 9 seconds; the full
  check takes about 5; one new SBOM is matched in 0.1 second
  (`tests/test_vuln_match_scale.py`).
- The exposure of an item that moves to another organization keeps the old
  organization until the next match (the hourly sweep at the latest); every
  reader joins `cmdb.ci`, so the old unit no longer sees it at once.
- Exposures from scanners (phase 8) are one more reason in the matcher; the
  table does not change.
- Undo: see the header of migration 0046 (drop its tables, functions,
  schedules and policies; restore `load_osv` and the list policies).
