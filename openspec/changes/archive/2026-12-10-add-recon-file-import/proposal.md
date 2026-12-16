# Mapped CSV import on the engine

## Why

Roadmap item 4.4, part 1 [CSV import with a column mapping]. The CSV import
of 2.7 needs fixed column names and writes items directly. Files from other
tools need a mapping step, and a large file needs the plan, rights and
claims of a sync, with an "all or nothing" choice. Decisions in
[ADR 0033](../../../docs/adr/0033-reconciliation-mapped-csv-import-on-the-engine.md).

## What changes

- Migration 0038, schema `recon`:
  - runs of files: `run.header`, `key_column`, `own_records`,
    `decimal_comma`; the mapping of a run (`recon.run_mapping`)
  - the seeded source `manual-import` ("Import by hand", kind `file`)
  - `recon.upload_file`, `recon.set_run_mapping`, `recon.plan_file_run`,
    `recon.file_run_json`, `recon.propose_mapping`, `recon.match_file`
  - all or nothing: `recon.approve_run(run, atomic)` and
    `recon.apply_atomic`
  - row level security: the person who sent a file reads its run and
    records; no new `SECURITY DEFINER` function
- API: `POST /sources/{code}/files`, `GET /sync-runs/file?run_id=`,
  `PUT /sync-runs/mapping?run_id=`, `POST /sync-runs/plan?run_id=`, and
  `atomic` on `POST /sync-runs/approve`. A run says `file` and `atomic`.
- Web UI: the page "Import a CSV file with a column mapping"
  (`/import/file`), linked from the item list and from the old import page.

## Out of scope

- The old CSV endpoints and page: not changed (scripts and files of
  relationships use them).
- The columns `criticality`, `product_model` and `os` of the old format on
  the engine.
- The JSON bundle loader (step 8).
