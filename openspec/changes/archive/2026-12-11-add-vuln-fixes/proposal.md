# Fixed versions and patches

## Why

Roadmap phase 5, item 5.4 (part 1, step 9 of the phase 5 design). When an
item has vulnerabilities, its owner asks which version to upgrade to, and
the operations team asks which vendor advisories (RHSA) a host misses. The
matcher already keeps the first fixed version of each match, and the Red
Hat feed keeps the advisories that deliver fixes. Decisions in
[ADR 0047](../../../docs/adr/0047-fixed-versions-and-missing-patches-read-from-the-matches.md).

## What changes

- Migration 0051, in the schema `vuln` (nothing stored, read as the
  caller):
  - the views `ci_version` (the package versions an item holds) and
    `missing_patch` (the advisories an item misses), both security invoker;
  - `ci_fixes_json`: per package version with open vulnerabilities, the
    upgrade that fixes the most of them, and the advisories the item
    misses;
  - `patches_json` and `patch_items_json`: the advisories that items miss,
    with how many items miss each, and the items that miss one.
- API: `GET /cis/{ci_id}/fixes`, `GET /patches`, `GET /patches/items`
  (OpenAPI and the UI client regenerated).
- Screens: a "Fixes" section on the item page (upgrades and missing
  patches), a "Patches" section on the CVE page, a "Patches" page and the
  page of one advisory (loaded on first use).

## Out of scope

- Windows updates (KB): they come with the Microsoft feed.
- Licences (step 10).
- A stored table of missing patches per organization (only if the estate
  grows past the measured times).
