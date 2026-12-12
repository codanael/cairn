# Delta for web-ui

## ADDED Requirements

### Requirement: The item list uses the page header and the data table of the design system

The item list SHALL show a page header (`header` inside `main`, not a
banner) with the `h1` "Configuration items" and the actions the person may
use, then the filters, then a line with the count and the row height, then
the table in a scroll region named "Configuration items", then the
navigation "Pages". The labels, texts, links and names of the list SHALL
stay the same. The first page of a list of 60 items SHALL have exactly 51
rows (the header row and 50 items).

#### Scenario: AC1 the header row stays in view

- **WHEN** a person scrolls the rows of the list, with the keyboard in the
  scroll region or by scrolling the page to its end
- **THEN** the header row of the table stays in view, under the top bar
- **AND** the rows scroll with the page: the region has no scroll bar of
  its own, and a row link reached with the keyboard is not hidden under
  the header row

#### Scenario: AC7 a table wider than the window

- **WHEN** the table is wider than its region (a narrow window)
- **THEN** the region scrolls both ways and fits in the window, the page
  has no sideways scroll, and the header row stays at the top of the
  region

#### Scenario: AC2 the row height is remembered

- **WHEN** a person opens the list
- **THEN** the rows are compact (32 px) and the browser storage is empty
- **WHEN** the person chooses "Comfortable" and reloads the page
- **THEN** the rows are 40 px high and "Comfortable" is still chosen

#### Scenario: AC3 usable at 1024 px

- **WHEN** the window is 1024 px wide
- **THEN** the page has no sideways scroll, the title, the actions, the
  filters and the row height are in view, a table wider than the window
  scrolls sideways in its region, and Next opens the next page at its
  first row

#### Scenario: AC4 nothing matches

- **WHEN** no item matches the search and the filters
- **THEN** the count says "No configuration items match.", and a link
  "Clear the search and the filters" opens the whole list

### Requirement: Shared components of the design system for pages

`ui/src/app/ui/` SHALL have a page header, a breadcrumb, a data table
(with a scroll region and sort headers), a table toolbar with the row
height, a pagination, an inline message, an empty state, a loading state,
a fact list and the status marks (pill, criticality, end of support,
organization tag, hidden item). Each SHALL keep the native element of the
page (and its role), have a style of at most 4 kB, and use only colours of
the tokens.

#### Scenario: AC5 loading shows only when it lasts

- **WHEN** a page shows its loading state
- **THEN** it has `role="status"` and stays hidden for the first 300 ms

#### Scenario: AC6 the status marks say it in words

- **WHEN** a criticality, an end of support or a hidden item is shown
- **THEN** the words say it ("Critical", "Ended (2026-01-31)", "Hidden
  item"); bars, colours and icons only repeat them
