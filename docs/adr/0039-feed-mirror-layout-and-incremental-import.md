# ADR 0039: Feed mirror layout and incremental import

- Status: proposed
- Date: 2026-12-10

## Context

Phase 5, step 3 (roadmap 5.2, part 1). ADR 0006 chose the feeds (OSV, NVD,
Red Hat, CISA KEV, FIRST EPSS) and said that one job with outbound access
fills an internal mirror, and that Cairn imports from the mirror only. It did
not say what the mirror holds, how an import knows what is new, or how a
feed that changes its format is kept from breaking the import. The owner's
answer to question 1 of the phase 5 design: the mirror is a generic
Artifactory repository, read with plain HTTPS GET. OSV for npm has hundreds
of thousands of documents; NVD has 300,000 CVEs; EPSS changes 300,000 scores
a day. No new dependency, extension or SECURITY DEFINER function.

## Decision

- **Cairn defines the layout of the mirror.** One folder per feed
  (`osv-maven/`, `kev/`, `epss/`), each with a `manifest.json`
  (`cairn_feed_mirror: 1`, the date of the data, and the files with their
  sha256 and size, in the order to apply). Files are at most 128 MiB.
  OSV files are one OSV document (`.json`) or a zip of OSV documents
  (`.zip`); the KEV file and the EPSS file are the files of CISA and FIRST
  as they are (`.csv` or `.csv.gz`). A folder filled by hand gets its
  manifest with `python -m cairn.vuln.mirror index`.
- **The mirror job** is `python -m cairn.vuln.mirror`, standard library
  only, from the same image, as its own CronJob: the only part of Cairn with
  outbound access. It cuts the `all.zip` of each OSV ecosystem into at most
  256 zips by the hash of the document name, written with fixed times in a
  fixed order: a zip whose documents did not change keeps its bytes and its
  name (`osv-<bucket>-<sha256 prefix>.zip`), so it is not written or read
  again. Malware entries (`MAL-`) are left out unless asked. It writes the
  files first and the manifest last, and deletes a file one run after it
  left the manifest, so an import that read the previous manifest still
  finds its files. It calls only the hosts of the configured addresses of
  the feeds and of the mirror; the token of the mirror goes only to the
  mirror.
- **The import is incremental per file and per document.** `vuln.feed_file`
  keeps the files applied (feed, path, sha256): an import reads the manifest
  and applies only the files it has not applied, in order, each checked
  against its size and sha256. A file is noted as applied after its last
  batch, so a stopped import goes on from the next file; the same job taken
  back by another worker closes the stopped import and goes on. Inside a
  file, `vuln.feed_doc` keeps, per document, its modified time and the
  sha256 of its JSON value (no payload: the mirror keeps the files): a
  document with the same hash is skipped and writes nothing. At most one
  import of a feed runs at a time.
- **Python cuts, SQL reads.** Python reads the files with the standard
  library and sends batches (2,000 documents or 16 MiB; 10,000 EPSS rows),
  each one transaction. One SQL function per kind reads the documents:
  `vuln.load_osv`, `vuln.load_kev`, `vuln.load_epss`. Package identity uses
  `vuln.parse_purl`, the same normal form as the SBOM loader (ADR 0037), and
  range bounds get their keys from `vuln.version_key` in a trigger.
- **Input is never trusted.** Files, documents, JSON depth, texts and zip
  members have limits; NaN, NUL and lone surrogates are refused; fields of
  the wrong type and unknown fields are ignored. A document that cannot be
  read is counted as failed and kept with its reason (the first 50 per
  import), and the import goes on. A batch the database refuses is sent
  again document by document. Only the mirror's own failures (cannot be
  reached, a file is not the one its manifest names) fail the import of
  that feed, and the file is read again by the next import.
- **One vulnerability per CVE.** An OSV advisory speaks for the CVE ids
  among its id and aliases (at most 10), else for its own id; its other ids
  become aliases (`vuln.vuln_alias`). Each feed keeps its own statements
  (`vuln.affected`, per document), replaced when the document changes. A
  withdrawn advisory loses its statements; a vulnerability that only
  withdrawn documents name is marked withdrawn. The record fields (summary,
  severity, CVSS vector, links) are written by OSV unless another kind of
  feed wrote them (NVD in step 6).
- **KEV and EPSS.** KEV is a full file: each CVE gets its dates and the
  ransomware flag; a CVE that leaves the list loses them. EPSS scores are
  keyed by the CVE id, not by a vulnerability row (most of the 300,000 CVEs
  are not known to Cairn before NVD, and a score must be there when the CVE
  arrives), and a row is written only when its score changed. The design
  said `COPY` into a work table; three arrays per batch do the same merge
  with one statement and no temporary table.
- **Freshness.** Each feed has the date of the data of its last successful
  import. The daily job `vuln.check_feeds` notes the feeds that are on and
  had no successful import for 48 hours; the Feeds page shows it. Imports
  run every 2 hours (`vuln_feed_import`).
- **Who reads.** Feed tables are global public data: every role reads them
  (row level security with an open read policy), only the worker writes, and
  an administrator turns a feed on or off (`PATCH /feeds/{code}`).

## Consequences

- A feed that changes its format gives failed documents on the Feeds page,
  not a stopped import. A fix of a reader needs the files again: forget the
  applied files of the feed (`delete from vuln.feed_file where feed = ...`)
  and import; unchanged documents are skipped by hash, so only the
  documents the fix reads differently would change, and those only if the
  stored hash differs (a fix of the SQL reader needs the documents' hashes
  cleared too).
- NVD (step 6) and Red Hat (step 8) add a kind of feed, a loader and a
  mirror part; the layout and the incremental import stay.
- Matching (step 4) reads `vuln.affected` and `vuln.affected_range`; a range
  whose bound has no key is `readable = false`, which matching treats as "to
  check".
- Deployment: the worker needs `CAIRN_VULN_MIRROR` (and
  `CAIRN_VULN_MIRROR_SECRET` for a token); the mirror job needs the proxy
  and write access to the repository. Without `CAIRN_VULN_MIRROR` the import
  job does nothing and says so in its result.
- Undo: drop the tables and functions of migration 0044 and its two
  schedules; nothing else refers to them yet.
