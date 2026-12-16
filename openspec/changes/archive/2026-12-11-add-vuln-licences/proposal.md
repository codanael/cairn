# Licences

## Why

Roadmap phase 5, item 5.4 (part 2, step 10 of the phase 5 design). People
want to record the licence contracts of the estate (who sells them, how
many, until when, which items they cover), and to see the open-source
licences that SBOMs give for their components. The owner's answer to
question 8 of the design: a class for licence contracts, plus the licence
ids of SBOM components shown on packages; no licence policy and no keys.
Decisions in
[ADR 0048](../../../docs/adr/0048-licences-a-class-pack-and-the-licences-of-sbom-components.md).

## What changes

- Migration 0052:
  - a class pack (ADR 0026 pattern): the class `software_licence`
    (publisher, kind, metric, quantity, start, end, contract reference),
    the lookup lists `licence_kind` and `licence_metric`, the relationship
    type `licensed_for` ("covers" / "is covered by licence", no impact)
    from a licence to hosts, devices, applications, instances, databases,
    software, platforms, network and storage devices, and a product model
    rule (software or operating system); one check: the end is not before
    the start, the quantity is at least 1;
  - the column `vuln.software_item.licences`: what the SBOM says of the
    licences of each component (SPDX ids, expressions or names), filled by
    the loader, and for the SBOMs loaded before the migration;
  - reads: licences on the components of an item, on the packages and
    versions of the Software page, a filter by licence, and the list of
    the licences seen.
- API: `licences` in `GET /cis/{ci_id}/software`, `GET /software` (and
  `?licence=`) and `GET /software/versions`; new `GET /software/licences`
  (OpenAPI and the UI client regenerated).
- Screens: a "Licences" column on the components of an item and on the
  Software page (shown when one row has a licence), the licences of a
  package and of each version, and a licence filter with the known
  licences offered.
- Item page, "Fixes" section (follow-ups of the review of step 9): it says
  clearly when fixed versions are known but none is recommended, and it no
  longer says "no open vulnerability" when the only open ones come from
  packages listed without a version.
- Large seed: four licence contracts and the items they cover.

## Out of scope

- Compliance counts (items covered against the quantity), licence
  policies (allowed or forbidden licences), alerts before the end date
  (phase 7), licence keys (never stored).
