# Explain panel on the item page

## Why

Roadmap item 4.2, part 2 [Explain panel]. Steps 3 and 4 keep a claim of
each source for each field, compute the winner, and lock a field that a
person set by hand. The API explains this (`GET /cis/{ci_id}/sources`) and
unlocks a field (`DELETE /cis/{ci_id}/claims/{attr}`), but the item page
does not show it yet. People must see where a value comes from, why another
source lost, and unlock a field set by hand, without the API.

## What changes

- Web UI, item page: a "Sources" section. For each field: the value, the
  source that gives it (or "set by hand by ..."), since when and the run.
  The claims that lost, with why they lost, open on demand. Unlock, with a
  confirmation, for a field set by hand when the user may change the item.
  The records of the sources linked to the item, and their raw record on
  demand when the user may see it. The section is a chunk of its own
  (`@defer`): the first download does not grow.
- Web UI, edit form: a "set by hand" mark under each field set by hand
  that a source also claims,
  with the value the source would give, and Unlock for users who may change
  the item.
- Migration 0036: `recon.ci_sources_json` gives the raw payload of a record
  only to a caller who may see the records of its source (a role that may
  write, inside the organization of the source; design section 3.4). A role
  that only reads gets the record without payload. New function
  `recon.may_read_payload`; no `SECURITY DEFINER` function.
- API: `SourceRecordRef.payload` may be null. `openapi.json` and the UI
  client are generated again.

## Out of scope

- A page of all the claims of a source.
- The missing and stale steps (step 6).
