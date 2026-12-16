# Tasks

- [x] ADR 0047: fixed versions and missing patches, read from the matches
- [x] Migration 0051: `ci_version`, `missing_patch`, `ci_fixes_json`,
  `patches_json`, `patch_items_json` (`tests/test_vuln_fixes.py`,
  `tests/test_vuln_fixes_scale.py`)
- [x] API and OpenAPI: `GET /cis/{ci_id}/fixes`, `GET /patches`,
  `GET /patches/items`
- [x] UI: "Fixes" on the item page, "Patches" on the CVE page, the Patches
  pages (`ui/src/app/patches.spec.ts`, `tests/test_e2e_vuln_fixes.py`)
