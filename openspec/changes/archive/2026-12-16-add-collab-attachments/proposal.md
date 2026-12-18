# Phase 7, step 2: files on an item

## Why

Roadmap item 7.1, second part: people keep files with an item (a
contract, a wiring plan, a report of an audit). The roadmap default 4
says files live in PostgreSQL. The owner decided (answers of 2026-12-12)
that files stay with the people who may change the item: readers may add
notes, not files.

## What changes

- Migration 0080: `collab.attachment` and `collab.attachment_blob`
  (`storage external`), `collab.add_attachment`, the limits (10 MiB per
  file, 50 per item) checked in the database too, soft delete, the daily
  job `collab.purge` (bytes deleted 30 days after a removal), the files in
  the delete preview and in `collab.history`.
- `src/cairn/collab/sniff.py` (the type from the first bytes; programs
  refused) and `src/cairn/collab/scan.py` (ClamAV `INSTREAM` when
  `CAIRN_CLAMD_ADDRESS` is set).
- Settings `CAIRN_ATTACHMENT_MAX_BYTES`, `CAIRN_CLAMD_ADDRESS`,
  `CAIRN_CLAMD_TIMEOUT_MS`.
- Four endpoints: `POST /cis/{ci_id}/attachments?name=` (the raw file),
  `GET /cis/{ci_id}/attachments`, `GET /attachments/content?id=`,
  `DELETE /attachments/{attachment_id}`. A download always comes as a
  file, with headers that stop it from running as a page.
- The file part of "Files and links" in the tab Activity
  (`ui/src/app/ci-attachments.ts`), in the chunk of that section.
- ADR 0068.

## Out of scope

- Files on people, vulnerabilities or sync runs; a preview in the page.
- Ticket links (step 3), events (step 4).
