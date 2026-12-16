# Delta for web-ui

## MODIFIED Requirements

### Requirement: Impact and dependencies on the item page

The impact part of the item page SHALL open on two questions, kept in the
address: "What breaks if this stops?" (`?view=impact`, also without a view)
and "What does this need?" (`?view=dependencies`). The answer SHALL be a
list by class, the business services first, each class with its count and a
table sortable by depth and by name, with criticality and owners. A sentence
SHALL give the numbers and the hidden items of other organizations. The
graph SHALL show only after "Show the graph".

#### Scenario: AC7 open an item from the impact graph

- **WHEN** a user opens a server, chooses "What breaks if this stops?",
  presses "Show the graph" and clicks a VM in the graph
- **THEN** the page of the VM opens

#### Scenario: AC8 dependencies list

- **WHEN** a user opens a business service and chooses "What does this
  need?"
- **THEN** the list shows its application first (depth 1) and the
  datacenter last

#### Scenario: AC8b the list first, the graph on demand

- **WHEN** a user opens the tab Relations of an item
- **THEN** the impact list shows, by class, the business services first,
  and no graph is drawn until the user presses "Show the graph"
- **AND** the numbers of the sentence and of the classes equal the items
  and the hidden count of the API

## ADDED Requirements

### Requirement: The graph of the impact

The graph SHALL have one column per depth, drag to move, zoom, a click on
an item opens it, and "+" shows more around an item. Items of other
organizations SHALL be drawn without a name and SHALL not open. "Hide the
graph" SHALL hide it again.

#### Scenario: AC7b hide the graph

- **WHEN** a user presses "Show the graph" and then "Hide the graph"
- **THEN** the graph is gone and the list stays

### Requirement: The impact in one sentence on the Overview

The Overview of an item that is not deleted SHALL say its impact in one
sentence with the numbers of the impact list: "If this item stops: 2
business services, 5 items in all." with the hidden items of other
organizations counted, never named. The sentence SHALL link to the tab
Relations, part Impact.

#### Scenario: AC13a the sentence and its link

- **WHEN** a user opens the Overview of a database that business services
  need
- **THEN** the sentence gives the numbers of the API
- **AND** "See the impact" opens the tab Relations on "What breaks if this
  stops?"

### Requirement: Export the owners of the impacted items

The impact part SHALL have a button "Export the owners of the impacted
items" when the list is not empty. It SHALL download a CSV file with one
line for each owner of each listed item (owner, owner kind, item, class,
criticality, depth), by owner, and a line with an empty owner for an item
with no owner. As in the export of the item list, the file SHALL start
with a UTF-8 byte order mark, and a value a spreadsheet would run as a
formula SHALL get a leading `'` (a number such as `-1` stays as it is). An
item of another organization SHALL have no line.

#### Scenario: AC13b the owners file

- **WHEN** a user presses "Export the owners of the impacted items" on a
  database
- **THEN** a CSV file downloads with the owner of the application that
  needs it

#### Scenario: AC13c a masked item stays masked

- **WHEN** a person of one unit, with reading by organization checked,
  opens the impact of an item that items of another unit need
- **THEN** those items are counted as hidden, and neither their names nor
  their owners show on the page or in the file
