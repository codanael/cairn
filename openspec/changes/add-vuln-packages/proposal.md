# Packages, purl and version keys

## Why

Roadmap phase 5, item 5.1 (part 1, step 1 of the phase 5 design). To say
which items a CVE affects, Cairn needs to name each package the way the
feeds name it, and to compare a version with the ranges of a feed.
Decisions in
[ADR 0037](../../../docs/adr/0037-software-inventory-purl-identity-and-version-keys.md).

## What changes

- A new module `vuln` and migration 0042, in a new schema `vuln`:
  - `vuln.package` (one row per package, keyed by its purl without
    version) and `vuln.package_version` (one row per version, with its sort
    key, computed by a trigger);
  - `vuln.parse_purl` (one normal form per purl type) and `vuln.parse_cpe`;
  - `vuln.version_key(scheme, version)` for `semver`, `maven`, `pep440`,
    `rpm` and `generic`: a `bytea` whose byte order is the version order,
    null for a version the scheme cannot read;
  - `vuln.add_packages(purls)` and `vuln.refresh_version_keys()`.
- `docs/data-model.md`: installed software is not a CI.

## Out of scope

- Software lists, the SBOM upload and the "Software" page (step 2).
- Feeds, matching and exposures (steps 3 and 4).
- Any API or screen; who may read packages (step 2).
- `deb` and `apk` version schemes.
