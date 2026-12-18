# Delta for web-ui

## MODIFIED Requirements

### Requirement: Saved searches in the web UI

The search screen SHALL offer "Save this search" (name, description, who
sees it: only me; the readers of an organization the user may write, for
writers; everyone, for administrators). The page "Saved searches" SHALL
list the searches of the user and those shared with them, with the class,
the owner, who sees it, a star and "Needs a fix". The page of a search
SHALL show its items, a download, the address of the export by URL, "Edit
the filter", a star, "Save a copy" for a search of someone else, and the
settings and delete for its owner. For its owner (or an administrator),
"Edit the filter" SHALL open the search screen with the search named in
the address, and the search screen SHALL offer to save the filter into
that search, so its code and the address of its export stay the same. Home SHALL show the starred
searches ("Starred searches"); the item list SHALL NOT show them under its
search box (its view picker lists the saved searches). The
new pages SHALL load on first use and the first download SHALL stay under
about 450 kB.

#### Scenario: AC8 save, star, find, export, rename and delete

- **WHEN** a person runs a search, saves it, opens it, downloads its file,
  stars it, opens Home, then renames and deletes the search
- **THEN** the file holds the items of the search in its order, "Starred
  searches" on Home links to it, the item list has no "My searches", the new name shows, and the search and its star
  are gone

#### Scenario: AC9 needs a fix

- **WHEN** a saved search names an attribute that is gone
- **THEN** the list says "Needs a fix" and its page says what is wrong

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
show under "Starred dashboards" on Home, and the item list SHALL NOT show
them. The editor SHALL load on first
use and the first download SHALL stay under about 450 kB.

#### Scenario: AC6 make, change and delete a dashboard

- **WHEN** a person makes a dashboard with a count and the groups per
  organization, moves a widget up, shows the numbers, saves, stars it,
  removes a widget and deletes it
- **THEN** the numbers before and after the save match the estate, the
  order is kept, the dashboard shows under "Starred dashboards" on Home, and it is gone
  after the delete

#### Scenario: AC7 save a copy

- **WHEN** a person opens "Save a copy" on the Overview and saves
- **THEN** a private dashboard "Copy of Overview" with the same widgets
  opens
