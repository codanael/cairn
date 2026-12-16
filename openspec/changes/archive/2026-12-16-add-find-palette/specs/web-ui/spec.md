# Delta for web-ui

## ADDED Requirements

### Requirement: Find an item suggests in groups

"Find an item" SHALL list its suggestions in groups: items, vulnerabilities,
people and teams, pages and actions, as a combobox with a grouped listbox
named "Suggestions" whose groups are labelled. The focus SHALL stay in the
field. A polite live region SHALL say the count of each kind found. The
code SHALL not be in the first download.

#### Scenario: AC1 the keyboard alone opens a team

- **WHEN** a person presses Ctrl+K, types "Demo Portal", presses Down
  until "Demo Portal team" of the group "People and teams" is chosen, then
  Enter
- **THEN** the page of that team opens, and the field is empty

#### Scenario: AC2 an exact match opens on Enter

- **WHEN** a person types the whole name of one page, item, team or CVE id,
  and no other suggestion has that name
- **THEN** the live region says "Enter opens" and the name, and Enter opens it
- **AND** with two exact matches, Enter opens the item list searched
  everywhere

### Requirement: Pages and actions follow the rights

The pages suggested SHALL be those the person may open (the check of the
route), the pages of the profile first. The actions SHALL be those the
person may do.

#### Scenario: AC3 a reader and a writer

- **WHEN** a product-owner types "new"
- **THEN** the group "Actions" has "New item", not "New team"
- **AND** for a risk-manager it has "New dashboard", not "New item", and
  "rights" offers the page "Rights", outside her profile
- **AND** "API log" is offered to an rssi, not to a product-owner

### Requirement: A CVE id opens the CVE page

A CVE id typed in "Find an item" SHALL open the page of that CVE on Enter,
in any case of letters, with or without waiting for the suggestions.

#### Scenario: AC4 a CVE id

- **WHEN** a person types "cve-2099-7101" in "Find an item" and presses
  Enter, with or without waiting for the suggestions
- **THEN** `/vulnerabilities/CVE-2099-7101` opens, with the id as heading

### Requirement: Ctrl+K goes to Find an item

Ctrl+K and Cmd+K SHALL put the focus on "Find an item" from anywhere on the
page, except Ctrl+K in a text field on a Mac, which stays with the field.

#### Scenario: AC5 Ctrl+K and Cmd+K

- **WHEN** the focus is on the page or in a field, and the person presses
  Ctrl+K or Cmd+K
- **THEN** the focus is on "Find an item" (`aria-keyshortcuts="Control+K
  Meta+K"`); "k" alone is typed
- **AND** on a Mac, Ctrl+K in a text field stays with the field (it
  deletes to the end of the line there); Cmd+K still goes to "Find an item"
