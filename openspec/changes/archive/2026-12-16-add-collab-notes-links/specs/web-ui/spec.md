# Delta for web-ui

## ADDED Requirements

### Requirement: Notes and links in the tab Activity

The item page SHALL show the sections "Notes" and "Files and links" in the
tab Activity and in "All sections", each loaded on first view, so the
first download SHALL NOT grow by more than 2 kB. "Add a note" SHALL show
only when the server says the person may add one; "Add a link", "Change"
and "Remove" of a link SHALL show only to who may change the item.

#### Scenario: AC7 a writer and a reader in the tab Activity

- **WHEN** a product owner opens the tab Activity of an item and adds a note
  and a link, then a risk manager opens it
- **THEN** both see the note and the link, the risk manager adds a note but
  sees no "Add a link", and the Overview shows neither section

### Requirement: Notes and links are drawn safely

A note SHALL be drawn as Markdown with no HTML, and a removed note SHALL
show "Note removed by X on date" without its text. Only http and https
addresses SHALL be drawn as links, and the form SHALL refuse another
address before it asks the server.

#### Scenario: AC8 a javascript address and a removed note

- **WHEN** a writer types the address `javascript:alert(1)`, and later
  removes a note
- **THEN** the form says the address must start with http:// or https://
  and adds nothing, and the removed note shows who removed it and when,
  without its text
