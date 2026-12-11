# Links from a record to an item, by hand

## Why

Roadmap phase 8, item 8.2 (design
`docs/design/application-sources-and-api-map.md`, sections 3.3 to 3.6, 4.1
and 7). A Git repository, a Sonar project or a package stay raw records of
their source, linked to an item, usually a component (8.1). Names differ
between the tools, so a person must be able to link them by hand. One
repository may build several components, so a record needs several links,
which the sticky item of phase 4 cannot hold. Decisions in
[ADR 0050](../../../docs/adr/0050-record-links-by-hand.md).

## What changes

- Migration 0054 (schema `recon`): the tables `record_link`,
  `link_refusal` and `record_link_history`; the lookup list
  `record_link_role`; triggers for the rights and the history; row level
  security on the item; read and write functions, none SECURITY DEFINER.
- API: `GET`, `POST /cis/{ci_id}/record-links`,
  `DELETE /cis/{ci_id}/record-links/{record_id}` (with `wrong`),
  `DELETE /cis/{ci_id}/record-refusals/{record_id}` and
  `GET /source-records` (OpenAPI and the UI client regenerated).
- Screens: a "Linked records" section on the pages of applications,
  components, instances and workloads (loaded on first use), with the
  "Link a source" form; a page "Records to link" (loaded on first use),
  linked from the Sources page.

## Out of scope

- Chains of exact keys (design 4.2), suggestions and rules (4.3, roadmap
  8.9), connectors (8.3 to 8.8), the API map (8.10).
- Link changes in the History list of the item page (ADR 0050, point 3).
