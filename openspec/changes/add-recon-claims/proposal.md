# Claims, winner rules and the manual lock

## Why

Roadmap item 4.2, part 1 [Each source keeps its own claims; Which source
wins; Lock a field edited by hand]. Several sources will give values for the
same field of an item. Cairn must keep what each one says, decide which
value wins, explain why, and keep what a person typed unless a rule says
otherwise. Decisions in
[ADR 0030](../../../docs/adr/0030-reconciliation-claims-winner-rules-and-the-manual-lock.md).

## What changes

- Migration 0034, schema `recon`:
  - `recon.ci_attr_claim`, `recon.rel_claim`, `recon.recon_rule`, the view
    `recon.claim_ranked` (the winner is computed)
  - two statement triggers on `cmdb.ci`: an edit by a person (origin `ui`,
    `api`, `csv`) is a claim of the source `manual` for each changed field;
    a field a source manages is refused to an edit by hand (422)
  - `recon.unlock_claim`, `recon.ci_sources_json`, the rules functions
  - the backfill of manual claims from the history (owner question 3)
  - row level security, policies and grants on every new table
- API: `GET /cis/{ci_id}/sources`, `DELETE /cis/{ci_id}/claims/{attr}`,
  `GET /recon-rules`, `PUT /recon-rules`.
- Web UI: the page "Which source wins", loaded on first use.

## Out of scope

- Claims of sources written by a run (step 4, apply).
- The "Sources" section of the item page and the Unlock button (step 5).
