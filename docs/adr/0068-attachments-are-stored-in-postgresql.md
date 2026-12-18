# ADR 0068: Attachments are stored in PostgreSQL

- Status: accepted
- Date: 2026-12-16

## Context

Roadmap item 7.1 adds files to an item (a contract, a wiring plan, a
report). The roadmap default 4 says "files in PostgreSQL". Cairn runs
on-premises, as several pods of the API and the worker, with one
PostgreSQL database and its backups. A few thousand items, a few files
each.

Options (section 2.2 of the phase 7 design):

| Option | For | Against |
|---|---|---|
| `bytea` in a table of its own (chosen) | No new service. Same backup, transaction and row level security as the item | The database and its backups grow. A file sits in memory during a request |
| Large objects | A streaming API | No row level security, rights per object, awkward in dumps |
| A shared volume | Cheap storage | Needs a shared (RWX) volume for all pods, a second backup, files and rows drift apart |
| An S3-compatible store | Scales | A new service on-premises, a client library or our own signing |

Uploaded files are also a way to attack the people who open them: an
HTML or SVG file that runs as a page of Cairn's origin, a program, a
virus.

## Decision

- **Two tables of the module `collab`** (migration 0080):
  `collab.attachment` (name, size, SHA-256, type, scan state, who and
  when, removal) and `collab.attachment_blob` (the bytes, `storage
  external`: no compression attempt, most files are compressed already).
  A list never reads the bytes. The rights and the tenancy are those of
  ADR 0067: who may change the item adds and removes files; whoever reads
  the item reads them; the policy of each table asks that the item, or
  the file, is visible to the caller. No SECURITY DEFINER.
- **Limits, in the API and again in the database**: 10 MiB per file
  (`CAIRN_ATTACHMENT_MAX_BYTES` may only lower it), 50 files that are not
  removed per item. The API reads at most the limit plus one byte, then
  answers 413. The database checks the size and the SHA-256 against the
  bytes it gets.
- **Our own type.** The `Content-Type` of the client is ignored.
  `src/cairn/collab/sniff.py` reads the first bytes: PDF, PNG, JPEG, GIF,
  ZIP, valid UTF-8 text; else `application/octet-stream`. Programs and
  scripts (MZ, ELF, Mach-O, `#!`) are refused (422), by the API and by
  the database.
- **A download is always a file**: `Content-Disposition: attachment` with
  `filename*`, `X-Content-Type-Options: nosniff`,
  `Content-Security-Policy: default-src 'none'; sandbox`,
  `Cross-Origin-Resource-Policy: same-origin`,
  `Cache-Control: private, no-store`. Never shown in the page, also an
  image or a PDF. The UI downloads with its bearer token and saves the
  file.
- **An optional virus scan before the insert**: with
  `CAIRN_CLAMD_ADDRESS` (host:port of a ClamAV daemon), the API sends the
  bytes with `INSTREAM` (`src/cairn/collab/scan.py`, standard library).
  A virus: 422, nothing stored. The daemon down or slower than
  `CAIRN_CLAMD_TIMEOUT_MS` (30 s): 503, nothing stored. No address: the
  file is stored as `not_scanned`, and the screen says "Not scanned".
- **Removal is a soft delete**; the daily job `collab.purge` (schedule
  `collab_purge`) deletes the bytes 30 days later. The row stays, and
  each add and removal is a version in `collab.history`.
- The log of API calls keeps each upload and each download (who, when,
  which item, and which file for a download); never the content nor the
  file name.

## Consequences

- Every backup and every replica holds the files. 10 MiB times 50 files
  times a few thousand items is the worst case; the metric
  `cairn.attachments.bytes` and the purge keep it in view.
- An upload holds the file in memory once (about 2 times its size at the
  peak, measured by `tests/test_collab_attachments.py`); a download holds
  it once too. The limit bounds both.
- The id of a downloaded file is in the query string, which the log
  never keeps (ADR 0014). So the handler adds the id of the file
  (`attachment_id`) and of its item (`ci_id`) to the path parameters of
  the logged call (`refer_in_api_log`, ids only). A download is then
  found in the log of its item, like an upload.
- The way out, if files grow: another store behind the same two SQL
  functions (`collab.add_attachment`, `collab.attachment_content`); the
  API and the UI do not change.
- Rolling back: drop the two tables and the functions of migration 0080
  and the schedule `collab_purge`; every file is lost, nothing else
  refers to them.
