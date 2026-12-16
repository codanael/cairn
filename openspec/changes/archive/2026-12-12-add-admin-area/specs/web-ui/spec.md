# Delta for web-ui

## ADDED Requirements

### Requirement: Set-up pages are in an Administration area

The UI SHALL give the set-up pages a second navigation, the Administration
area, opened from a link "Administration" at the bottom of the work
navigation, and an index page `/administration` that lists the set-up
pages in groups (Data model, Sources, Quality, Access, System), each with
one line on what it is for. The link SHALL show for the profiles
Administrator, Data care and "Everything", and with "All pages". The area
navigation SHALL have a link "Back to Cairn" to the item list. Every page
SHALL keep its address and title. In the area, the links SHALL be named
"Rights by role" and "Access by organization". The short work navigation
of an administrator SHALL have no set-up page. With sign-in off, the work
navigation SHALL be the full one of today, plus the link.

#### Scenario: AC1 an administrator opens the area

- **WHEN** an administrator follows the link "Administration"
- **THEN** the index page shows the groups and each link with its line,
  the area navigation has "Back to Cairn", the index and the pages, and
  the work navigation of the administrator has no set-up page

#### Scenario: AC2 each page opens from the area

- **WHEN** a person follows a link of the index page or of the area
  navigation
- **THEN** the page opens at its address with its title, the area
  navigation stays and marks its link current; "Back to Cairn" opens the
  item list with the work navigation

#### Scenario: AC3 who sees the area

- **WHEN** a person with the role `product-owner`, `rssi`, `risk-manager`
  or `it-manager` signs in
- **THEN** there is no link "Administration", and a set-up page opened by
  its address keeps the work navigation with its link; a person with the
  role `importer` sees the area without the Access group

#### Scenario: AC4 open mode

- **WHEN** sign-in is off
- **THEN** the work navigation has every link of today and the link
  "Administration"; a set-up page opened from it keeps the work
  navigation; the area works as for an administrator

#### Scenario: AC5 keyboard

- **WHEN** a person moves with Tab past the last link of the work
  navigation
- **THEN** the link "Administration" gets the focus before the switch "All
  pages"; Enter on it, or on "Back to Cairn", puts the focus on the current
  link of the other navigation; in the area Tab goes from "Back to Cairn" to
  the index and the pages, and Enter follows them
