# ADR 0047: Fixed versions and missing patches, read from the matches

- Status: proposed
- Date: 2026-12-11

## Context

Phase 5, step 9 (roadmap 5.4, part 1). The matcher (ADR 0042) keeps, for
each affected version, the first fixed version of the feeds
(`vuln.version_match.fixed_version`). The Red Hat feed (ADR 0046) keeps the
advisories that deliver fixes (`vuln.patch`, `vuln.patch_fix`). People ask
two questions: "which version do I upgrade this package to?" and "which
patches (RHSA) does this host miss?". The design proposed a column
`patch_id` in `version_match`. No new dependency, extension or SECURITY
DEFINER function.

## Decision

- **Nothing is stored.** The fixes of an item and the advisories it misses
  are read from `version_match`, the statements and ranges of the feeds and
  `patch_fix`, with the exposures and lists read as the caller. There is no
  `patch_id` column and no new table: nothing to keep in step, no change of
  the matcher, and every answer follows the read scope through the
  policies that exist.
- **Only what counts.** The open exposures of the item count, without those
  decided `not_affected` or `false_positive` (as in the lists of ADR 0045).
  Accepted risks and mitigations still count: the fix is still wanted.
- **The recommended upgrade** of a package version on an item is chosen
  among the fixed versions of the ranges of the statements of the package
  (in the scheme of the package, at or above the lowest first fixed
  version of its open vulnerabilities):
  the one that fixes the most of them, the lowest first. A fixed version
  fixes a vulnerability when no range of an `affected` statement of a feed
  that counts for the package holds it. A statement with no range (no fix
  yet), a range that cannot be read, or a range in another scheme where
  the version has no key holds it: the safe side. So a fix that a later
  range breaks again is not recommended. A version that a readable range
  of another vulnerability holds (one the feeds do not name on the
  installed version) is never recommended: the upgrade would bring it.
  When no feed gives a fixed version, the answer says so (`upgrade_to`
  null, `no_fix`).
- **A missing patch** is an advisory that delivers the first fixed version
  above the installed one, for the statement that decided the match
  (`patch_fix.affected_id = version_match.affected_id` and the same fixed
  version). A host at the fixed version has no match, so it misses nothing.
  The view `vuln.missing_patch` (security invoker) holds this rule once; the
  item page, `GET /patches` and `GET /patches/items` read it.
- **API.** `GET /cis/{ci_id}/fixes`, `GET /patches` (filters: organization,
  vulnerability, a part of the advisory id) and `GET /patches/items?id=`
  (the advisory id is a query parameter, as the CVE id is: the leak suite
  knows only the path parameters `ci_id`, `code` and `name`).

## Consequences

- On PostgreSQL 16, with 2,000 hosts, 200,000 open exposures and 5,000
  advisories (`tests/test_vuln_fixes_scale.py`): the fixes of one host take
  about 40 ms, `GET /patches` for the whole estate about 1 second as the
  owner and as a scoped caller, the items of one advisory about 0.1
  second. If the estate grows past this, a table per advisory and
  organization written by the matcher can replace the group-by without a
  change of the API.
- A Red Hat package with no distro and a release that names no stream is
  matched with every stream (ADR 0046); its advisory is the one of the
  statement that decided the match, which may be of another stream than its
  first fixed version: then no advisory is listed for it, but the exposure
  and the fixed version still are.
- The fixed versions of a vulnerability on the CVE page are those of its
  exposed items; the CVE page lists the advisories that fix it and that
  items miss.
- Windows updates (KB) come with the Microsoft feed, after this phase.
- Undo: see the header of migration 0051 (drop the functions and the two
  views; no data changes).
