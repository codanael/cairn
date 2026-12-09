# Delta for web-ui

## ADDED Requirements

### Requirement: Impact and dependencies on the item page

The item page SHALL offer two views, Impact and Depends on, kept in the
address. Each view SHALL show a list sortable by depth and by name, the count
of hidden items of other organizations, and a graph: one column per depth,
drag to move, zoom, a click on an item opens it, "+" shows more around an
item. Items of other organizations SHALL be drawn without a name and SHALL
not open.

#### Scenario: AC7 open an item from the impact graph

- **WHEN** a user opens a server, chooses Impact, and clicks a VM in the graph
- **THEN** the page of the VM opens

#### Scenario: AC8 dependencies list

- **WHEN** a user opens a business service and chooses Depends on
- **THEN** the list shows its application first (depth 1) and the
  datacenters last when sorted by depth, descending

### Requirement: Print a CI page

The item page SHALL have a Print button that opens the browser's print
dialog. On paper the page SHALL show the facts, attributes, relationships,
contacts, the open view (list and the whole graph as SVG) and the history,
without the navigation, buttons and forms. A PDF file is the browser's
"Save as PDF".

#### Scenario: AC9 print layout

- **WHEN** the page of an application with the Impact view is printed
- **THEN** the headings, the impact list and the graph are shown and the
  header, buttons and forms are not
