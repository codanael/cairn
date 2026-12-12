# Delta for web-ui

## ADDED Requirements

### Requirement: The item page uses the page header, two columns and a section navigation

The item page SHALL show a page header with the name of the item alone in
the `h1`, a meta line with the class, the organization and the
criticality, and the actions the person may use. Below it, a section
navigation named "Sections" SHALL link to each section of the page that
shows a heading. The key facts (organization, location, criticality,
effective criticality, end of support, lifecycle, created, last update)
SHALL be in a side column named "Key facts"; every section SHALL be in
the main column, in the same order as before, with the same headings,
and the history last. All sections SHALL be visible at once (no tabs).
The page SHALL be loaded on first use.

#### Scenario: AC1 the side facts beside the main column, or above it

- **WHEN** the window is 1280 px wide
- **THEN** the side column (at most 320 px) is on the right of the main
  column, both start at the same height, and the page has no sideways
  scroll
- **WHEN** the window is 1000 px wide
- **THEN** the side column is above the main column

#### Scenario: AC2 a section link moves the focus to its heading

- **WHEN** a person clicks a link of the section navigation, or presses
  Enter on it
- **THEN** the heading of that section has the focus, it is not hidden
  under the top bar or the section navigation, and the section
  navigation stays in view under the top bar
- **AND** the links follow the order of the sections; a panel that shows
  its heading later gets its link then

#### Scenario: AC3 the printed page

- **WHEN** the item page is printed
- **THEN** every section prints, in one column with the side facts first,
  under the line "Printed from Cairn on (date and time) by (name)"
- **AND** the side navigation, the top bar, the section navigation, the
  back link and the buttons do not print

#### Scenario: AC4 the item at a date

- **WHEN** a person opens an item at a date
- **THEN** the page has the same header, columns and section navigation,
  and a banner says the date of the version shown
