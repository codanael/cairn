# ADR 0034: Reconciliation: the JSON bundle loader

- Status: proposed
- Date: 2026-12-10

## Context

Step 8 of phase 4 (roadmap 4.4, part 2). People need to load demo and test
data, move data between two Cairn instances, and make a first load from
another CMDB. The design asks for one JSON file in Cairn's own field names,
loaded through the API and from the command line.

Facts that shape the choices:

- The push API (ADR 0028) already takes records in batches, and the
  identity mapping (ADR 0029) already reads Cairn's field names.
- A request runs one SQL statement (docs/data-access.md).
- No new SECURITY DEFINER function, and no new dependency (ADR 0004).

## Decision

- **The bundle format.** One JSON object: `source` (the code of a push
  source), `full` (optional), `cis` (items with `key`, `class`, `name`,
  `lifecycle`, `organization`, `attrs`, `identifiers` and `links`) and
  `relationships` (`from`, `rel_type`, `to`, by key). Unknown fields are
  refused. Each item becomes a record of the type `ci`; `relationships` are
  added to the links of their `from` item. A link names another item of the
  bundle by `key`, or any item by an identifier (`to_identifier`).
- **A link to a key that is not in the bundle stops the load.** Every
  problem of the bundle is listed, and nothing is sent. A half-linked load
  is harder to fix than a refused file.
- **One run of the source.** The bundle is a normal run of its source, with
  the source's rights, mapping, claims, safety stop and history. The source
  needs the mapping row `identity` with "may create". Loading the same
  bundle again plans no change and writes nothing.
- **Two ways in, one checker.** `cairn.recon.bundle` checks the bundle with
  the standard library only. `POST /imports/bundle` takes a bundle of up to
  10 MiB in one request: one statement, `recon.load_bundle` (migration
  0039), opens the run, stores the records and completes the run with the
  push API's own functions. `python -m cairn.recon.load bundle.json` takes
  any size and calls the push API over HTTP in batches (standard library
  `urllib`); it aborts its run when Cairn refuses a batch.
- **No SDK yet.** The loader calls the push API endpoints directly. The
  connector toolkit (step 9) may move this code into `cairn.recon.sdk`.

## Consequences

- A bundle is applied by the worker, like any run: the answer is the run in
  the state `loaded`, and the first run of a source waits for an
  administrator.
- Relationship attributes are not in the format: the engine's links have
  none yet.
- Each call of the push API opens a change set that no version points to
  when nothing changes; the items, versions and claims stay the same.
- Undo: drop `recon.load_bundle`; remove the endpoint and the two modules.
