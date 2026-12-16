# Delta for web-ui

## ADDED Requirements

### Requirement: The People and Inventory pages use the design system

Each page of organizations, teams, people, locations, software, product
models, end of support, possible duplicates, deleted items and templates
SHALL have one `h1`, inside its page header. At 1280 px, the page SHALL not
scroll sideways. The first control of the page SHALL show the focus ring
when the keyboard reaches it. The pages SHALL keep their names, roles and
texts.

#### Scenario: AC1 one h1 in the page header

- **WHEN** a person opens one of these pages
- **THEN** the page has one `h1`, inside `header.c-page-header` in `main`

#### Scenario: AC2 no sideways scroll

- **WHEN** the window is 1280 px wide
- **THEN** the page is not wider than the window

#### Scenario: AC3 the focus is visible

- **WHEN** a person presses Tab from the start of the content
- **THEN** the focus is on a control of the page, with a ring of at least
  2 px

#### Scenario: AC4 trees keep their keyboard and names

- **WHEN** a person opens Organizations or Locations
- **THEN** the tree is named "Organizations" or "Locations", one item is
  in the tab order, and the arrow keys move and open or close a branch
- **AND** a branch shows a chevron that turns when it is open

#### Scenario: AC5 an organization shows where it sits

- **WHEN** a person opens an organization under another one
- **THEN** the navigation "Belongs to" lists the organizations above it,
  as links, then this one
- **AND** the key facts are beside the sections Sub-organizations, Teams
  and History
