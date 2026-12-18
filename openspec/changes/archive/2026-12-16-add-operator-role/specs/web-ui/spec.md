# Delta for web-ui

## MODIFIED Requirements

### Requirement: Writes by role

With sign-in on, the change forms SHALL NOT ask for a name (the API takes it from the token). Users without
`admin`, `importer`, `product-owner` or `operator` SHALL NOT see the write actions (new item, CSV import, edit, delete, add or
remove a relationship, run or turn a schedule on or off), and the write pages SHALL send them to the list. With
sign-in off, everything SHALL stay as before.

#### Scenario: AC7 reader and writer

- **WHEN** a user with only `risk-manager` opens the list, a CI and the Jobs page, and a product owner creates a CI
- **THEN** the reader sees no write action, and the product owner's CI shows their username in the history, with
  origin `ui` and their subject in the change set

### Requirement: The navigation follows the profile of the person

The UI SHALL derive profiles from the roles of the person who signed in
(`product-owner`, `operator`: Editor; `rssi`, `risk-manager`: Security;
`it-manager`: Reader; `importer`: Data care; `admin`: Administrator) and show in the side
navigation only the links of these profiles, in the groups and order of
the full navigation, among the links the person may see. With sign-in off,
or with no known role, the profile SHALL be "Everything": every link, as
before. A profile SHALL give no right and remove none. A switch "All
pages" at the bottom of the navigation SHALL show every link the person
may see; the browser storage SHALL keep it only once the person uses it.
The link of the page shown SHALL always be in the navigation.

#### Scenario: AC1 each role sees the links of its profile

- **WHEN** a person with one role signs in
- **THEN** the navigation has the links of the profile of that role and no
  other; the set-up pages are only in the navigation of an administrator;
  a person with two roles sees the links of both profiles

#### Scenario: AC2 "All pages"

- **WHEN** a person turns "All pages" on and reloads the page
- **THEN** the navigation has every link they may see and the switch is
  still on; before they used it, the browser storage is empty; off, the
  short navigation is back

#### Scenario: AC3 the page shown keeps its link

- **WHEN** a person opens a page outside their profile by its address
- **THEN** its link is in the navigation and marked current; every page
  still opens by its address

#### Scenario: AC4 open mode (The navigation follows the profile of the person)

- **WHEN** sign-in is off
- **THEN** the navigation has every link and no switch, and the browser
  storage stays empty

#### Scenario: AC5 keyboard and narrow window

- **WHEN** a person moves with Tab past the last link of the navigation
- **THEN** the switch "All pages" gets the focus, Space and Enter turn it
  on and off with the focus kept on it, and the next Tab goes to the top
  bar; in the overlay of a narrow window, Tab after the switch closes the
  overlay; the switch is at least 24 by 24 px

## ADDED Requirements

### Requirement: An operator signs in as an Editor

A person with the role `operator` SHALL get the Editor profile: Home with the Editor blocks first and the links of
the Editor navigation. The item page SHALL offer "Edit" and "Delete" on an infrastructure item, and SHALL NOT offer
them on an application.

#### Scenario: AC1 an operator edits a server, not an application

- **WHEN** a person with only the role `operator` signs in, opens a server and an application
- **THEN** they land on Home with "Needs your action", the navigation is the one of a product owner, they rename
  the server, and the application has no "Edit" link and no "Delete"
