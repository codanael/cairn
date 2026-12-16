# Delta for web-ui

## ADDED Requirements

### Requirement: The navigation follows the profile of the person

The UI SHALL derive profiles from the roles of the person who signed in
(`product-owner`: Editor; `rssi`, `risk-manager`: Security; `it-manager`:
Reader; `importer`: Data care; `admin`: Administrator) and show in the side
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

#### Scenario: AC4 open mode

- **WHEN** sign-in is off
- **THEN** the navigation has every link and no switch, and the browser
  storage stays empty

#### Scenario: AC5 keyboard and narrow window

- **WHEN** a person moves with Tab past the last link of the navigation
- **THEN** the switch "All pages" gets the focus, Space and Enter turn it
  on and off with the focus kept on it, and the next Tab goes to the top
  bar; in the overlay of a narrow window, Tab after the switch closes the
  overlay; the switch is at least 24 by 24 px
