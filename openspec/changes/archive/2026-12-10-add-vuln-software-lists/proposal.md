# Software lists and SBOM upload

## Why

Roadmap phase 5, item 5.1 (part 2, step 2 of the phase 5 design). To say
which items a CVE affects, Cairn must know what software each item has.
People upload SBOM files; pipelines push them. Decisions in
[ADR 0038](../../../docs/adr/0038-software-lists-an-sbom-is-a-run-not-claims.md).

## What changes

- Migration 0043, in the schema `vuln`:
  - `vuln.software_list`, `vuln.software_item` and `vuln.list_ci`, with row
    level security on the organization;
  - the built-in source `sbom-upload`, and the record types `sbom` and
    `packages` on the reconciliation engine (loaded by the worker after the
    parties, never mapped, never an item);
  - identifier kinds `purl`, `cpe` and `file_sha256`;
  - `cairn_scoped` may read and add package rows; what it learns is limited
    to the lists it reads.
- API: `POST /cis/{ci_id}/sbom`, `GET /cis/{ci_id}/software`,
  `GET /software`, `GET /software/versions`, `GET /software/installs`.
- UI: a "Software" section on the item page with "Upload an SBOM"; a
  "Software" page (packages, versions, where they are, "below version"),
  loaded on first use.
- `docs/connectors.md`: how a source sends `sbom` and `packages` records.

## Out of scope

- SPDX and CycloneDX XML.
- Feeds, matching and exposures (steps 3 and 4); items that hold a `purl` or
  `cpe` identifier are counted as software there.
- `via = record_link` (phase 8.2).
