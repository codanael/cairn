# Delta for web-ui

## ADDED Requirements

### Requirement: The dashboard editor

The page "Edit" of a dashboard (also "New dashboard" and "Save a copy")
SHALL let the user give a name, a description and who sees it, and add,
change, move up or down and remove widgets (12 at most). A widget SHALL
have a title and a kind (a count, items per value of a field, the first
items, the data quality errors per rule); its items SHALL be those of a
saved search or of conditions built with the condition builder of the
search screen; groups SHALL take a field that groups, the number of groups,
and a line for a date. "Show the numbers" SHALL show the numbers of the
widgets before a save. A save that the server refuses SHALL show its words.
The list and a dashboard SHALL offer a star; the starred dashboards SHALL
show under "My dashboards" on the item list. The editor SHALL load on first
use and the first download SHALL stay under about 450 kB.

#### Scenario: AC6 make, change and delete a dashboard

- **WHEN** a person makes a dashboard with a count and the groups per
  organization, moves a widget up, shows the numbers, saves, stars it,
  removes a widget and deletes it
- **THEN** the numbers before and after the save match the estate, the
  order is kept, the dashboard shows under "My dashboards", and it is gone
  after the delete

#### Scenario: AC7 save a copy

- **WHEN** a person opens "Save a copy" on the Overview and saves
- **THEN** a private dashboard "Copy of Overview" with the same widgets
  opens
