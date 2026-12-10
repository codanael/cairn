# JSON bundle loader

## Why

Roadmap item 4.4, part 2 [XML data loader, as JSON]. Demo and test data, a
move between two Cairn instances and a first load from another CMDB need
one file of items and their links in Cairn's own field names. Decisions in
[ADR 0034](../../../docs/adr/0034-reconciliation-json-bundle-loader.md).

## What changes

- `cairn.recon.bundle`: checks a bundle and turns it into push records
  (standard library only).
- Migration 0039: `recon.load_bundle`, one statement that opens, fills and
  completes a run with the push API's functions; no new table, not
  `SECURITY DEFINER`.
- API: `POST /imports/bundle` (up to 10 MiB).
- Command line: `python -m cairn.recon.load bundle.json`, in batches through
  the push API.

## Out of scope

- Relationship attributes in the bundle.
- A web UI for bundles.
- The connector SDK (step 9).
