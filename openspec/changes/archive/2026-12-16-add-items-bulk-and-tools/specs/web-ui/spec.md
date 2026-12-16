# Delta for web-ui

## ADDED Requirements

### Requirement: Bulk actions on the item list

The item list SHALL show a tick box on each row, and a bulk bar once a
row is ticked, to a person who may change or delete items, and to nobody
else. The bulk bar SHALL open the 3-step pages "Change items" and "Delete
items" with the ticked items, as the search page does, and "Export" SHALL
download the ticked items only, with the columns of the list. The code of
the bar SHALL not be in the first download.

#### Scenario: AC1 a writer changes two ticked items

- **WHEN** a person who may change items ticks two rows of the list and
  chooses "Change…" in the bulk bar
- **THEN** the page "Change items" opens and says "The 2 items you ticked"
- **AND** its preview holds these two items and no other

#### Scenario: AC2 a reader sees no tick box

- **WHEN** a person who may not change or delete items opens the list
- **THEN** no row has a tick box, and there is no bulk bar and no "New
  configuration item"

#### Scenario: AC2b a writer exports the ticked items

- **WHEN** a person who may change items ticks two rows of the list and
  chooses "Export" then "Download" in the bulk bar
- **THEN** the file holds these two items and no other

### Requirement: The tools of the search page on the item list

The item list SHALL offer, folded on its toolbar, "More filters" (the
condition builder of the search page), "Columns", "As of" and "Export",
with the same parts as the search page. Their choices SHALL be in the
address (`query`), and the filters and the view of the list SHALL still
narrow the list.

#### Scenario: AC3 columns change the table

- **WHEN** a person opens "Columns", removes "Class" and adds "Created"
- **THEN** the table has no "Class" column and has a "Created" column
- **AND** the address holds the columns, and the words of the list still
  narrow it

#### Scenario: AC4 more filters narrow the list

- **WHEN** a person opens "More filters", adds the condition "Name is
  e2e-ib-a2" and applies it
- **THEN** the list shows that item only, the button says "More filters
  (1)", and a sentence above the list reads the condition back
- **AND** "Remove these filters" gives the whole list back

### Requirement: Peek at an item from the list

Each row of the item list SHALL have a quiet "Peek" that opens the summary
of the item in a Drawer. Closing the Drawer SHALL give the list back as it
was. A click on the name SHALL still open the item.

#### Scenario: AC5 peek opens and closes and the list is kept

- **WHEN** a person chooses "Peek" on a row
- **THEN** a Drawer named after the item shows its key facts and "Open the
  item"
- **AND** Escape or "Close" takes the Drawer away; the address and the
  list are as before
