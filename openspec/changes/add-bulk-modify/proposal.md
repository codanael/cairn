# Bulk modify

## Why

Roadmap phase 6, item 6.7, part 2, step 14 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.6 and 6).
After a migration or a reorganization, people change the same fields of
tens or hundreds of items: a lifecycle, an owner, a criticality, an
attribute. One by one is slow; a change by mistake is costly, and a change
by hand locks the fields against the sources. The choices are in
[ADR 0060](../../../docs/adr/0060-bulk-delete-after-a-preview-all-or-nothing.md),
section "Step 14".

## What changes

- Migration 0069, module `cmdb`: `cmdb.update_preview` (STABLE, as the
  caller) and `cmdb.bulk_update` (one statement, all or nothing, with the
  check of the set of migration 0068), with their helpers.
- Migration 0069, module `recon`: `recon.source_claims(items, fields)`,
  the claims of the sources on the fields that change, and whether each
  manages the field.
- API: `POST /bulk/cis/update?apply=` (a list of ids or a query, and
  `changes`; without `apply` a preview; with it, `expected_count`,
  optional `expected_token`, and a required reason).
- UI: the lazy page "Change items" (`/bulk/update`) in three steps (the
  items and the fields, the preview, the change with a reason); the
  actions "Change the ticked items" and "Change all N results" on the
  search page.
- No new SECURITY DEFINER function, no new table, no new dependency.

## Out of scope

- Changing the name or the identifiers in bulk (they are unique to each
  item).
- Adding a contact or a relationship to many items (design question 13;
  the CSV import does relationships in bulk).
- Unlocking fields in bulk.
