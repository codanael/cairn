# ADR 0033: Reconciliation: the mapped CSV import on the engine

- Status: proposed
- Date: 2026-12-10

## Context

Step 7 of phase 4 (roadmap 4.4, part 1). The CSV import of 2.7
(`cmdb.import_cis`) reads a file with fixed column names and writes items
directly. Files from other tools have other column names, and a file of
several thousand rows needs the same plan, rights and claims as a sync. The
design asks for files as runs of the engine (ADR 0028 to 0032), a mapping
step, and an "all or nothing" apply.

Facts that shape the choices:

- No new SECURITY DEFINER function may be added.
- The old endpoints, their SQL functions and `tests/test_csv_import.py` stay
  as they are: scripts use them.
- A person who imports a file corrects data by hand: the same meaning as an
  edit on the item page.
- A run of a source holds the latest record per key of the source, and only
  one run of a source works at a time.

## Decision

- **A file is a run of a source of the kind `file`.** `POST
  /sources/{code}/files` stages the rows as records of a new run (state
  `open`, mode `review`), keeps the header, and gives the run its own
  mapping (`recon.run_mapping`): the mapping saved on the source for the
  type `row`, else one proposed from the header (the column names of the old
  format map to their field). `PUT /sync-runs/mapping?run_id=` changes it;
  an administrator may also save it on the source. `POST
  /sync-runs/plan?run_id=` plans the run with the job `recon.run`; the run
  stops at `planned` and the person reads the plan (`GET
  /sync-runs/items`), then approves it.
- **The import by hand is a seeded source.** `manual-import` ("Import by
  hand") has no organization. Each file is its own run
  (`run.own_records`): the key of a record is `<run>:<line>`, so two people
  never wait for each other and a file never makes the records of another
  file "missing". When the run ends, its records are closed (`gone`): they
  never count as a source that still sees an item. The run writes as the
  person who sent it (their subject and roles), so the write scope and the
  class rights are theirs. Change sets have the origin `csv` and the person
  as the actor, and the claims are `manual` claims: a file is an edit by
  hand, with its lock. A row is matched as in the old import: after the
  identification rules, by class and name (`recon.match_file`). The
  `organization` column sets the owner, also of an item that exists.
- **Named file sources** are added by an administrator like any source
  (organization, priority, missing policy). An administrator, or an importer
  who may write the organization of the source, sends a file. A key column
  gives stable keys, so the next file updates the same items and a full
  file can say that a record is missing.
- **All or nothing.** `POST /sync-runs/approve?run_id=&atomic=true`, for a
  run of a file of at most 20,000 records: the job applies every batch in
  one transaction (`recon.apply_atomic`). When a record is refused, the
  whole run is rolled back, the run fails with "nothing was written", and
  each refused record says why. A plan with errors or records that wait for
  a person is never applied all or nothing. Without `atomic` the run is
  applied in batches as a sync: refused records are listed, the others are
  written.
- **The web UI shows one import.** A new page "Import a CSV file with a
  column mapping" (`/import/file`) sends the file, shows its columns with
  their first values and the proposed field of each, checks the file (the
  plan) and imports it, all or nothing by default. The old page (`/import`)
  stays for files of relationships and for the existing end-to-end tests;
  it links to the new page.
- **No new SECURITY DEFINER function.** Row level security lets the person
  who sent a file read its run and records (`recon.my_upload`).

## Consequences

- A file and a sync share the plan, the rights, the claims and the history.
- The engine does not read the columns `criticality`, `product_model` and
  `os` of the old format, nor files of relationships: the old page and
  endpoints do. Moving them is later work.
- A file sent by hand leaves its records in `recon.source_record` (closed),
  one per row. They are the trace of the import, like the change sets.
- A plan waits for the worker: the page reads the run until it is planned
  or done.
- Undo: see the head of migration 0038.
