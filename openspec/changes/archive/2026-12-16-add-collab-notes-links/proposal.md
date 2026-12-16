# Phase 7, step 1: notes and web links on an item

## Why

Roadmap item 7.1: people want to write what happened to an item (a case
log) and keep the links that go with it (a runbook, a wiki page, a
monitoring board), next to the item. The owner decided (answers of
2026-12-12) that read-only roles may also add notes, that files and links
stay with the people who may change the item, and that the phase 7
screens go in the new item page, tab Activity.

## What changes

- New module `collab` (package `cairn.collab`, schema `collab`, migration
  0079): `note`, `link`, `history`, with row level security that follows
  the item, rights checked by triggers, and no SECURITY DEFINER function.
- New published function `cmdb.check_ci_addition(uuid, boolean)`.
- Six endpoints (and `PATCH /links/{link_id}`): `GET`, `POST
  /cis/{ci_id}/notes`, `DELETE /notes/{note_id}`, `GET`, `POST
  /cis/{ci_id}/links`, `PATCH`, `DELETE /links/{link_id}`. The two note
  writes carry the new mark `x-cairn-notes`, so read-only roles may call
  them.
- `collab.ci_delete_effects(uuid[])`: the delete preview counts notes and
  web links.
- The sections "Notes" and "Files and links" (links only for now) in the
  tab Activity of the item page and in "All sections", each loaded on
  first view.
- ADR 0067.

## Out of scope

- Files (step 2), ticket links (step 3), mentions (step 9), events.
