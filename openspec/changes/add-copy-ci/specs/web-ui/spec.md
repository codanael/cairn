# Delta for web-ui

## ADDED Requirements

### Requirement: The action "Copy"

The item page SHALL show "Copy" to a user who may create items of its
class, unless the item is deleted. It SHALL open the page "Copy"
(`/cis/{id}/copy`), loaded on first use, with: what is copied and what is
not, the name (the name of the item with " (copy)"), the organization, a
field for each required attribute of the item that a uniqueness rule
covers (empty, required), "Also copy" with the contacts (only for a user
who may change items of the class) and each relationship type the copy
can take (with their numbers, not checked), and the reason
(`Copy of <name>`). The
button "Copy" SHALL make the copy and open the edit form of the copy. A
refusal SHALL be shown in words, and the page SHALL stay.

#### Scenario: AC4 copy a virtual machine with its host

- **WHEN** a user opens a virtual machine that runs on a server, chooses
  "Copy", gives a new name, checks "runs on" and confirms
- **THEN** the edit form of the copy opens; the copy is planned, has the
  attributes of the virtual machine, runs on the same server, has no
  identifier, and its history says `Copy of <name>`
