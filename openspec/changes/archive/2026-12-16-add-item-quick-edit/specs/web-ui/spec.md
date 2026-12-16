# Delta for web-ui

## MODIFIED Requirements

### Requirement: Where a value comes from opens in a side panel

On the page of an item, each attribute that a source feeds (it has a claim
of a source that is not "by hand", also when it is set by hand over that
source) SHALL have a button named by the attribute: "Where does the value
of CPU count come from". An attribute that no source feeds SHALL have no
such button. The button SHALL open a side panel from the right, named by
the attribute, with the value on the item, every claim of the sources (the
shown one first) and what to do to change the value. Escape and the close
button SHALL close it, and the focus SHALL go back to the button.

#### Scenario: AC4 the side panel of an attribute

- **WHEN** a person presses "Where does the value of CPU count come from"
  on the page of an item whose CPU count a source gives
- **THEN** a panel named "CPU count" opens on the right edge of the window,
  says "On the item: 4" and names the source
- **AND** Escape closes it and the focus is back on the button

#### Scenario: AC4b no button where no source feeds the value

- **WHEN** an attribute of an item was only ever set by hand
- **THEN** it has no button "Where does the value of … come from"

## ADDED Requirements

### Requirement: Quick edit of owner, support team, criticality and lifecycle

The key facts of the item page SHALL show the owner and the support team.
For a person who may change the item, the owner, the support team, the
criticality and the lifecycle SHALL each have a button "Change the …" that
opens a side panel with that one field and the fields of the reason of the
full form. Criticality and lifecycle SHALL be saved as an update of the
item with the version read; the lifecycle SHALL offer only the states the
rules of the class allow. For a role, the person or team chosen SHALL take
the place of the ones who have it, with the same reason; Save SHALL stay off
until the panel has read who has the role. A contact removed meanwhile
counts as removed. When an old one cannot be removed, the panel SHALL say
who has the role now and who is left, show the holders again, and the page
SHALL show the change. When the item changed meanwhile (an older version),
the panel SHALL read it again, keep the choice and ask to save again. A
refusal of the server SHALL show its message in the panel, which stays open. After a save
the panel SHALL close, the page and its history SHALL show the change, and
the focus SHALL go back to the button. For a person who may change the
item, the pill "No owner" SHALL open the quick edit of the owner. A person
who may not change the item SHALL see no quick edit.

#### Scenario: AC1 the criticality with a reason

- **WHEN** a product owner changes the criticality of an application to
  High in the panel, with a reason
- **THEN** the panel closes, the key facts say High, the focus is on
  "Change the criticality", and the history has the change with the reason

#### Scenario: AC2 the owner from the pill

- **WHEN** a product owner clicks "No owner" and chooses a person
- **THEN** the person is the owner, the pill is gone, the focus is on
  "Change the owner", and the history says "Contact added" with the reason

#### Scenario: AC3 a refusal

- **WHEN** the server refuses the change (the right was taken away)
- **THEN** the panel says "The criticality could not be saved: your roles
  do not allow changing items of class Application"

#### Scenario: AC3b an old owner that cannot be removed

- **WHEN** Pat is chosen as the owner in the place of Marie, and the server
  refuses to remove Marie
- **THEN** the panel says "Pat Sample is now the owner, but Marie Laurent
  could not be removed: …" with the message of the server, it shows both
  owners, and a second Save removes Marie without adding Pat again

#### Scenario: AC3c the item changed meanwhile

- **WHEN** the criticality is saved with a version of the item that is no
  longer the latest
- **THEN** the panel says "The item changed meanwhile. It now shows the new
  version: check your choice and save again.", keeps the choice, and the
  next Save sends the new version

#### Scenario: AC4 a reader

- **WHEN** a person who only reads opens the item
- **THEN** the key facts show the owner, and there is no button "Change
  the …" and no button "Add a …"

### Requirement: The forms that add stay closed until asked

On the item page, the forms "Add a contact", "Add a relationship" and the
other forms that add a relationship SHALL be buttons with the words of
their title until a person clicks one. The form SHALL then open in place
with the focus on its first field. Save and Cancel SHALL close it and the
focus SHALL go back to the button.

#### Scenario: AC5 open, cancel and save

- **WHEN** a product owner clicks "Add a contact", then Cancel
- **THEN** the form is gone and the focus is on "Add a contact"
- **WHEN** they open it again and add a support team
- **THEN** the contact is listed, the form is gone and the focus is on
  "Add a contact"
- **WHEN** they click "Add a relationship" on the tab Relations
- **THEN** the focus is on the field Relationship, and Cancel gives it back
  to the button
