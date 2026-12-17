# Phase 7, step 9: mentions in notes

## Why

Roadmap item 7.3 (third part): in a note on an item, a person must be able
to call another person (`@jdoe`), and that person must learn it in Cairn
and by email, without a trigger, and without telling the author that a
person they cannot see exists.

## What changes

- Migration 0087: `collab.note_mention`; `collab.mention_names`; the
  names of a new note are resolved in `collab.add_note`, as the caller;
  `mentions` in the note of the API and in the data of `note.added`;
  `party.grantee_info` gets `username`; `notify.tell_mentions` (lines of
  kind `mention`); `notify.collect` reads the notes with mentions of every
  change set taken, also when no trigger listens.
- `GET /people?with_username=true` for the picker; `PersonSummary` has
  `username`. `GET /events` leaves the ids of the mentioned people out.
- The mail of a mention ("ana mentioned you in a note on alpha-app") links
  to the note; it follows the setting `email_mentions`.
- UI: the person picker of the note editor (type `@`), a resolved mention
  is a link to the person, the sentence and the link to the note in the
  panel of the bell and the page "Notifications".
- ADR 0075.

## Out of scope

- Mentions of teams, and mentions in other texts than notes.
- French texts of the web UI (step 11 of the phase).
