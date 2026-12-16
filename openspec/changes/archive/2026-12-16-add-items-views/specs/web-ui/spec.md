# Delta for web-ui

## ADDED Requirements

### Requirement: Views of the item list

The item list SHALL have a view picker: "All items", "My items" (with
sign-in on), "Changed this week", then the saved searches the person
starred and those shared with them, then "All saved searches…". The view
SHALL be in the address (`view`). The filters of the list SHALL narrow the
view. The code of the picker and of the views SHALL not be in the first
download.

#### Scenario: AC1 views change the address

- **WHEN** a person chooses "All items", then "Changed this week", then a
  saved search shared with everyone in the picker
- **THEN** the address has `view=all`, `view=changed`, then
  `view=saved:<code>`, and the list shows the items of each view
- **AND** words typed in "Name" narrow the view, and the view stays in the
  address

#### Scenario: AC2 old addresses still work

- **WHEN** a person opens an address with a key of the list, such as
  `?class=server` or `?q=postgresql&in=everywhere`
- **THEN** the list opens as before: no view is added, the picker says
  "All items", and "Search in" says "Everywhere"

### Requirement: A default view per profile

A bare address of the item list SHALL open the default view of the
person's profile, written into the address: "My items" for Editor,
"Changed this week" for Data care, "All items" for the others and with
sign-in off.

#### Scenario: AC3 each profile has its default view

- **WHEN** a product-owner opens the item list
- **THEN** the address is `?view=mine` and only the items where she or her
  teams are a contact show
- **AND** an importer gets `?view=changed`, and a risk-manager the bare
  address with "All items"

### Requirement: "More" on the item list

The item list SHALL show "New configuration item" as its primary action and
put "Import from a CSV file", "Import with a column mapping" and "Deleted
items" in a menu "More", with the same names, for the person who may use
them. "Search in" SHALL be folded under "Search options", open when
"Everywhere" is chosen.

#### Scenario: AC4 More by keyboard

- **WHEN** a person puts the focus on "More" and presses Enter
- **THEN** the menu opens on "Import from a CSV file"; Down goes to the
  next action; Escape closes it and the focus goes back to "More"; Enter
  on an action opens its page
- **AND** a risk-manager gets no "More"
