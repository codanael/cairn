# Delta for web-ui

## ADDED Requirements

### Requirement: The person picker of the note editor

Typing `@` in the text of a new note SHALL suggest, under the field, the
people of the people search the caller may use who have a user name.
Down and Up SHALL move in the list while the focus stays in the field
(`aria-activedescendant`), Enter or Tab SHALL insert `@username`, and
Escape SHALL close the list only. A polite live region SHALL say how many
people were found. A mention the server resolved SHALL be a router link to
the person; any other `@name` SHALL stay text. The picker SHALL load with
the notes, not in the first download.

#### Scenario: AC7 the picker inserts a mention

- **WHEN** a reader types "@mn-j" in a note and presses Enter
- **THEN** the text holds "@mn-joe ", and once the note is added "@mn-joe"
  is a link to the page of Joe, while "@mn-ghost" is text

### Requirement: A mention in the bell and the page Notifications

A line of kind `mention` SHALL say "ana mentioned you in a note on
alpha-app", where the name of the item is a link to the note: the item
page, tab Activity, with the fragment `note-<id>`.

#### Scenario: AC8 the line opens the note

- **WHEN** the person mentioned opens the line from the panel of the bell
- **THEN** the item page opens on the tab Activity, reads older notes
  until the note is shown (at most 1,000 notes, else a short message), the
  note has the focus, and the line is read
