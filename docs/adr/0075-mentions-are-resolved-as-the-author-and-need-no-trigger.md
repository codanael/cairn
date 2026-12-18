# ADR 0075: Mentions are resolved as the author and need no trigger

- Status: accepted
- Date: 2026-12-17

## Context

Roadmap item 7.3 (third part): in a note on an item (ADR 0067), a person
writes `@jdoe` and jdoe must learn it in Cairn (ADR 0073) and by email
(ADR 0074). Three things make it hard to undo later:

- With read isolation on, a person may not see the people of other
  organizations (policy `party_scoped`). A mention must not tell the
  author that a hidden person exists.
- Events are made only when an enabled trigger listens to their type and
  origin (the volume guard of ADR 0072). A mention must work with no
  trigger at all.
- The module `collab` must not know the module `notify` (ADR 0003).

## Decision

- **The names are resolved once, as the author, when the note is added**,
  in the same statement (`collab.add_note`). A name is `@` followed by
  letters, digits, `.`, `_` and `-` (the rule of `collab.mention_names`
  and of `MENTION` in `ui/src/app/mentions.ts`; an email address is not a
  mention). It is matched, without case, with the user name of the active
  people of the published view `party.grantee_info` (now with the column
  `username`), which runs with the rights of the caller. A person the
  author cannot see is not found: the name stays text, exactly as an
  unknown one, and the answer of the API is the same. At most 50 different
  names in a note (counted on the text, so this says nothing either).
  Notes are append only, so there is no re-mention on an edit.
- **`collab.note_mention`** holds (note, person). The note of the API has
  `mentions`: the people of its mentions the *reader* may see now. The UI
  links `@username` only for them.
- **The event `note.added` carries the ids of the mentioned people**
  (`data.mentions`), and nothing else about them. `collab` publishes them
  through `collab.events_of`; `notify` reads them only from the event.
  `GET /events` leaves them out; webhook bodies never had `data`.
- **Mentions do not need a trigger.** A pass of the collector reads, from
  every change set it takes, the notes that have mentions, whatever the
  triggers and the origin. The volume guard stays for everything else: a
  note with a mention is one person who wrote to another, never a bulk
  load. The event is kept once; a trigger on `note.added` still matches it
  by its own rules.
- **One line of kind `mention` per note and person** (unique index), made
  in the pass (`notify.tell_mentions`), only for a person who may read the
  organization of the item (`notify.person_reads`), never for the author
  (the subject of the change set), and none for a note removed before the
  pass. The line holds the note id, the author and the item, so the UI and
  the mail link to the note: `/ui/cis/<item>?tab=activity#note-<id>`. The
  mail follows `email_mentions` (ADR 0074).
- The picker of the note editor uses the people search the caller may use
  (`GET /people?with_username=true`), so it suggests only people the
  caller sees, the same rule as the resolution.

## Consequences

- A person learns that they are mentioned within about a minute, in Cairn
  and by email, with no setting of an administrator.
- A mention of a hidden person is lost on purpose: the author sees it as
  plain text, as a typo. Readers who see more people than the author do not
  see a link either, because the name was not resolved for the author.
- A user name that changes later no longer matches the text: the note shows
  the old `@name` as text; the line of the mention stays.
- Mentions inside code, bold, italic or a link are resolved by the
  database too, but the UI shows them as code or text, without a link. The
  UI reads the character before `@` in the text as written (before the
  inline Markdown is cut), as the database does: `_x_@ana` is no mention
  in both.
- The pass calls `collab.events_of` on every run, so its plan must stay
  cheap with many notes: it reads the notes of its change sets by the index
  `note_change_set`, then only their mentions, with a plan made for each
  call (`plan_cache_mode = force_custom_plan`) and `jit = off`
  (tests/test_collab_mentions_scale.py).
- A link to a note (`#note-<id>`) reads older pages of notes until the note
  is shown (at most 1,000 notes), then moves the focus to it.
- Undo: migration 0087 says how; the notes keep their text.
