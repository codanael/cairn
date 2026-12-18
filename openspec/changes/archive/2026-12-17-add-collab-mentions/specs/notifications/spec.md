# Delta for notifications

## ADDED Requirements

### Requirement: Notifications of mentions

The event `note.added` SHALL carry the ids of the people the note
mentions; `GET /events` SHALL NOT show them. A pass of the collector SHALL
read the notes with mentions of every change set it takes, also when no
trigger listens to `note.added` or to the origin of the change, and SHALL
write one line of kind `mention` per note and mentioned person who may
read the organization of the item, but none to the author of the note and
none for a note removed before the pass. The line SHALL name the note
(`note_id`), the author and the item. The mail of the line SHALL follow
the setting `email_mentions`, and SHALL link to the note.

#### Scenario: AC4 one line with a link to the note, no trigger needed

- **WHEN** no trigger is on and a note mentions `@jdoe` twice
- **THEN** one pass writes one line of kind `mention` for jdoe, with the
  id of the note; a second pass over the same change writes none

#### Scenario: AC5 who is not told

- **WHEN** a note mentions a person with no grant on the organization of
  the item (read isolation on), and its author
- **THEN** neither gets a line

#### Scenario: AC6 the mail follows email_mentions

- **WHEN** jdoe is mentioned with the email channel on, then again after
  he turns `email_mentions` off
- **THEN** the first pass queues one mail for him and the second none
