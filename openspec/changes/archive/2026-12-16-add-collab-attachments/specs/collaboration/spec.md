# Delta for collaboration

## ADDED Requirements

### Requirement: Files on an item

An item SHALL have files of 1 byte to 10 MiB (`CAIRN_ATTACHMENT_MAX_BYTES`
may only lower it), at most 50 that are not removed. The API SHALL read at
most the limit plus one byte and answer 413 above it. The type SHALL come
from the first bytes of the file, never from the client: PDF, PNG, JPEG,
GIF, ZIP, UTF-8 text, else `application/octet-stream`. A program or a
script (MZ, ELF, Mach-O, `#!`) SHALL be refused (422). The database SHALL
check the limits, the name, the size and the SHA-256 against the bytes,
and refuse a program too. Only who may change the item SHALL add or remove
a file; a read-only role SHALL get 403, also with a read grant.

#### Scenario: AC1 a 10 MiB file comes back the same

- **WHEN** a writer uploads a file of exactly 10 MiB, then downloads it
- **THEN** the upload answers 201 with its SHA-256, the download gives the
  same bytes, and a file one byte larger answers 413 and stores nothing

#### Scenario: AC2 programs and the 51st file are refused

- **WHEN** a writer uploads an ELF file, or a 51st file on an item
- **THEN** the API answers 422 and the list does not change

#### Scenario: AC3 a reader may not upload

- **WHEN** a person with the role `rssi` and a read grant on the item uploads
  or removes a file
- **THEN** the API answers 403; the same person lists and downloads the files

### Requirement: A download is always a file

A download SHALL answer `Content-Disposition: attachment;
filename*=UTF-8''<name>`, `X-Content-Type-Options: nosniff`,
`Content-Security-Policy: default-src 'none'; sandbox`,
`Cross-Origin-Resource-Policy: same-origin` and `Cache-Control: private,
no-store`, with the stored type. The log of API calls SHALL keep each upload
and download, with the id of the file and of its item for a download, never
the content.

#### Scenario: AC4 an HTML file cannot run

- **WHEN** a writer uploads an HTML page with a script, sent as `text/html`,
  and downloads it
- **THEN** it is stored as `text/plain` and comes back as an attachment with
  `nosniff` and the sandbox policy

### Requirement: The virus scan of a file

With `CAIRN_CLAMD_ADDRESS` set, the API SHALL send the file to the ClamAV
daemon (`INSTREAM`) before it stores it. A virus found SHALL answer 422
and store nothing; a daemon down or slower than the time limit (30 s by
default) SHALL answer 503 and store nothing. Without the setting, the file
SHALL be stored as `not_scanned`.

#### Scenario: AC5 the scanner finds a virus or is down

- **WHEN** a fake daemon answers `FOUND`, or no daemon listens
- **THEN** the upload answers 422, or 503, and no row of `collab.attachment`
  nor `collab.attachment_blob` is written

### Requirement: Removed files and their purge

A removed file SHALL no longer be listed nor downloaded (404); who removed
it and when SHALL stay, and each add and removal SHALL be a version in
`collab.history`. The daily job `collab.purge` SHALL delete the bytes of
files removed more than 30 days ago and keep their rows. The delete
preview SHALL count the files that are not removed (`files`).

#### Scenario: AC6 the purge keeps the row

- **WHEN** a file removed 31 days ago and one removed today are purged
- **THEN** only the bytes of the first are deleted, and both rows stay

### Requirement: Files follow the tenancy of the item

The tables of files SHALL have row level security that asks that the
item (or the file) is visible to the caller, and no SECURITY DEFINER
function. An item or a file the caller may not read SHALL answer 404.

#### Scenario: AC7 unit B cannot download a file of unit A

- **WHEN** a writer of unit B lists, downloads or removes a file of an item of
  unit A, with read isolation on
- **THEN** every call answers 404 and no answer holds a byte of the file
