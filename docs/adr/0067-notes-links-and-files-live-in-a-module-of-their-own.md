# ADR 0067: Notes, links and files live in a module of their own, rights follow the item

- Status: accepted
- Date: 2026-12-16

## Context

Phase 7 of the roadmap (item 7.1) adds notes, web links and files to an
item, then ticket links (7.4). These rows belong to an item, but they are
not the item: they are not in the data model of the CMDB, no source
claims them, and the item history does not need them. The module `cmdb`
is already large (`cmdb/api.py` has about 4,000 lines).

Question 7 of the phase 7 design asked who may add a note, a file or a
link. The owner answered (2026-12-12): read-only roles may also add
notes; files and links stay with the people who may change the item.
Notes are then a tool for the security people too (RSSI, risk manager).

## Decision

- **A new module `collab`** (package `cairn.collab`, schema `collab`).
  It reads the module `cmdb` only through what `cmdb` publishes: the view
  `cmdb.ci_info`, `cmdb.change_set_info`, `cmdb.current_change_set()` and
  a new function `cmdb.check_ci_addition(item, write)` (the item exists
  for the caller, is live, is locked until the end of the transaction,
  and with `write` the caller may change it). `cmdb` does not know
  `collab`; the delete preview finds `collab.ci_delete_effects(uuid[])`
  as it finds the functions of the other modules (ADR 0060).
- **A row belongs to its item; no copy of the organization.** Each table
  has row level security with one rule: the item is visible to the caller
  (`exists (select 1 from cmdb.ci_info ...)`, as the caller), so the
  policy of `cmdb.ci` decides, also after the item moves to another
  organization. An item the caller may not read answers 404, as one that
  does not exist. No SECURITY DEFINER function.
- **Notes.** Markdown, 1 to 20,000 characters, append only: a note is
  never changed. Who may add one: whoever may read the item and has it
  in their scope, that is a grant of any level (read, write, overseer)
  that covers the organization of the item, or write access to it, or no
  scope check at all (an administrator, sign-in off, or the check of
  writes off). A shared organization that a person reads only because
  it is shared is not enough: a note there is read by every unit, so it
  would be a way to talk across units. The API lets every role call the
  two note writes (mark `x-cairn-notes`, pinned by a test, as the marks of
  ADR 0055 and ADR 0059). The database checks the rule.
- **Removing a note.** Its author (the same Keycloak subject) or an
  administrator removes it, also on a deleted item. The text is erased;
  the line stays with who removed it and when ("Note removed by X on
  date"), so personal data written by mistake can go while the case log
  keeps its shape. A note is never deleted.
- **Links (and later files).** Who may change the item adds, changes and
  removes them: the class right `update` and write access to the
  organization of the item, as for its contacts. The address is http or
  https, without a user name, a space, a control character or an
  invisible format character (Unicode spaces, zero-width and bidi
  characters, listed as code points so the locale does not matter), at most
  2,000 characters; the database checks it (`collab.url_ok`, CMD01) and
  the UI shows only such addresses as links. Every write of a link writes
  a version in `collab.history`, as the caller, through an insert policy
  (the pattern of `reporting.history`). Notes need no history: a removal
  is on the row.
- Every write needs a change set; its actor is the author. Notes and links
  stay when an item is soft-deleted, and show again after a restore.
- **Screens.** The sections "Notes" and "Files and links" are in the tab
  Activity of the item page and in "All sections" (UX plan, "How phase 7
  fits"), each a `@defer` chunk, so the first download grows by less
  than 1 kB.

## Consequences

- A later step adds files (step 2) and ticket links (step 3) to the same
  module and the same rules; mentions in notes (step 9) resolve user
  names in `collab.add_note`.
- Moving `collab` to its own service later needs the published `cmdb`
  view and function over the network; nothing else crosses.
- A person with only a read grant can write text that every reader of
  the item sees. That is the owner's choice; removal by the author or an
  administrator is the remedy.
- Rolling back: `drop schema collab cascade` and
  `drop function cmdb.check_ci_addition(uuid, boolean)`; every note and
  link is lost, nothing else refers to them.
