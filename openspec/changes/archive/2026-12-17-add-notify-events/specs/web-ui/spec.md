# Delta for web-ui

## ADDED Requirements

### Requirement: The page Events

The page "Events" (`/events`, Administration area, group System, and the
Administration group of the work navigation for an administrator) SHALL
list the events the person reads, newest first: the time, the type in
words, the item as a link (an item that moved out: its old name, no link),
a line of details, the organization, who and from where, and the change
set. It SHALL have a filter by type and the pages "Newer" and "Older" in
the address, and `?ci=` for the events of one item. The page SHALL load on
first use.

#### Scenario: AC6 an administrator reads and filters the events

- **WHEN** an item is added and gets a note, a pass of the collector runs,
  and an administrator opens "Events" and keeps the type "Note added"
- **THEN** the note comes first with its item as a link, and the filter
  shows only notes, with `?type=note.added` in the address
