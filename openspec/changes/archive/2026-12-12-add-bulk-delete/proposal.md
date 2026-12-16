# Delete preview and bulk delete

## Why

Roadmap phase 6, item 6.7, part 1, step 13 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.6 and 6).
People clean up many items at once after a migration or a decommission,
and want to know what a delete takes with it before they confirm. The
choices are in
[ADR 0060](../../../docs/adr/0060-bulk-delete-after-a-preview-all-or-nothing.md).

## What changes

- Migration 0068, module `cmdb`: `cmdb.search_ids` (the items of a query,
  2,000 at most), `cmdb.delete_preview` (STABLE, as the caller),
  `cmdb.bulk_delete` (one statement, all or nothing, with a check of the
  set), and `cmdb.ci_delete_effects` (identifiers).
- Migration 0068, modules `party`, `recon` and `vuln`: each publishes
  `ci_delete_effects(uuid[])` (contacts; linked records; software lists and
  open vulnerabilities); the preview finds these functions by their name
  and owner.
- API: `GET /cis/{ci_id}/delete-preview` and
  `POST /bulk/cis/delete?apply=` (a list of ids or a query; without
  `apply` a preview; with it, `expected_count`, optional
  `expected_token`, and a required reason).
- UI: the lazy page "Delete items" (`/bulk/delete`) in three steps (the
  items, the preview, the delete with a reason); tick boxes and the actions
  "Delete the ticked items" and "Delete all N results" on the search page;
  the preview in the confirmation of a delete on the item page.
- No new SECURITY DEFINER function, no new dependency.

## Out of scope

- Bulk modify (step 14), copy (step 15), templates (step 16).
- A count of the relationships to items the caller may not read (it would
  need a new SECURITY DEFINER function).
- Tick boxes on the item list (it stays in the first download).
