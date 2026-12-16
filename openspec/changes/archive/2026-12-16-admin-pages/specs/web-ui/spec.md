# Delta for web-ui

## ADDED Requirements

### Requirement: Access by organization opens on giving access

The page Access by organization SHALL open, for an administrator, on the
task "Give access" in three picks: who (a person, a team or a machine
client), the organization, and the level (read, write, overseer), each level
with one line on what it gives. The table of grants, the overseers and the
history SHALL follow. The two switches SHALL be in a part "Set-up", each
with its state.

#### Scenario: AC1 a grant in three picks

- **WHEN** an administrator picks a person, an organization and the level
  Read, gives a reason and presses "Give access"
- **THEN** the grant shows in the table with the level Read and in the
  history as "Given: Read", and it is stored

### Requirement: Rights by role folded to the top level

The matrix of Rights by role SHALL show the classes of the top level first;
a button SHALL open a class to show the classes under it, and "Open all
classes" SHALL show every class. A cell that keeps the right of the class
above SHALL be shown quietly. Saving SHALL save every right, also those of
folded classes.

#### Scenario: AC2 the matrix folds and still saves

- **WHEN** an administrator opens Host and sets the right of a role on Server
- **THEN** Server shows only once Host is open, and the save stores the
  right and adds it to the history

### Requirement: The data model in tabs

The data model page SHALL show its five parts as tabs with their own address
(`?tab=`): Classes, Attributes, Relationship types, Relationship rules and
Recent changes. Classes SHALL be the default, with the class tree left and
the chosen class right. Each "Add" button SHALL be in the tab it belongs to.
The old links SHALL keep working: `?class=` opens the class on Classes, and
an old fragment (`#rel-types`, `#changes`, `#attributes`, `#rules`) opens its
tab.

#### Scenario: AC3 tabs and old links

- **WHEN** an administrator opens `/data-model?class=server`, then the tab
  Attributes, then another class in the tree
- **THEN** the address holds the tab and the class, and the tab stays
- **AND** `/data-model#rel-types` opens Relationship types

### Requirement: Jobs open on failed or late

The Jobs page SHALL open on "Failed or late" for an administrator and Data
care, and on every job for the others; the filter SHALL be in the address
(`?state=attention`, `?state=all`), and "Show all jobs" SHALL be one click
away. A late job SHALL say "late".

#### Scenario: AC4 Jobs default and all

- **WHEN** an administrator opens Jobs
- **THEN** the failed and the late jobs show and the done jobs do not
- **AND** "Show all jobs" shows them all, with `state=all` in the address

### Requirement: API calls on an item

The Activity tab of an item page SHALL link to the API log of the item
("API calls on this item", `/api-log?ci=`) for those who may read the log,
and only for them. The API log SHALL then say that it shows the calls on one
item, with links back to the item and to the calls on every item.

#### Scenario: AC5 the API log of an item

- **WHEN** an administrator follows the link from the Activity tab
- **THEN** the API log shows the calls on that item only
- **AND** a product owner has no link

### Requirement: The switches of access on the Home of an administrator

The block "Platform" of the Home of an administrator SHALL name each switch
of access by organization that is off, with a link to the set-up.

#### Scenario: AC6 the switches that are off

- **WHEN** both switches are off
- **THEN** the Home of an administrator names both, and the link opens the
  part "Set-up" of Access by organization
