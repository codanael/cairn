# Delta for web-ui

## MODIFIED Requirements

### Requirement: The item page uses the page header, two columns and a section navigation

The item page SHALL show a page header with the name of the item alone in
the `h1`, a meta line with the class, the organization and the
criticality, and the actions the person may use. Below it, the tabs of the
page. In the tab "All sections", a section navigation named "Sections"
SHALL link to each section of the page that shows a heading, and every
section SHALL be in the main column, in the same order as before, with the
same headings, and the history last. In the tabs Overview and All sections
the key facts (organization, location, criticality, effective criticality,
end of support, lifecycle, created, last update) SHALL be in a side column
named "Key facts".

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

- **WHEN** the item page is printed with its Print action
- **THEN** the page shows the tab "All sections", waits until every section
  has its data, and every section prints, in one column with the side
  facts first, under the line "Printed from Cairn on (date and time) by
  (name)"
- **WHEN** a person prints another tab with the browser (Ctrl+P)
- **THEN** the paper says "This is the tab (name). To print the whole item,
  use More > Print."
- **AND** the side navigation, the top bar, the tabs, the section
  navigation, the back link and the buttons do not print

#### Scenario: AC4 the item at a date

- **WHEN** a person opens an item at a date
- **THEN** the page has the same header, columns and section navigation,
  and a banner says the date of the version shown

## ADDED Requirements

### Requirement: The item page opens on a summary, with tabs

The item page SHALL have the tabs Overview, Relations, Security, Sources,
Activity and All sections, as links named "Views of this item". Each
section of the page SHALL be in one tab, and "All sections" SHALL hold
them all. The tab SHALL be in the address (`?tab=relations`), so a link, a
reload and the back and forward buttons open it. The page SHALL open on
the Overview, and on "All sections" when sign-in is off (open mode). A
link to a section of before (`#contacts`, `#history`, `?view=impact`)
SHALL open the tab that holds the section and bring the section into view,
once the sections above it have their data. A link to an item from a CVE
page SHALL open its Security tab, and from a sync run its Sources tab.
Security SHALL show when the class can hold software or the item has an
open exposure; Sources SHALL show always for a person who may change the
item, and for a reader when the item has identifiers. Relations and
Security SHALL show their count only when it is more than 0.

#### Scenario: AC1 each tab is an address

- **WHEN** a person signed in opens an item and clicks Relations, then
  Activity
- **THEN** the address has `tab=relations`, then `tab=activity`, and the
  tab shows only its sections
- **WHEN** the person presses the back button
- **THEN** the Relations tab shows again

#### Scenario: AC2 the Overview

- **WHEN** a person signed in opens an item
- **THEN** the Overview shows the key facts, the first attributes, the
  contacts, the first relationships and the last changes, with links to
  the tabs that have them all

#### Scenario: AC3 old section links

- **WHEN** a person signed in opens `/cis/<id>#history`
- **THEN** the tab Activity shows, with the history in view

#### Scenario: AC4 open mode

- **WHEN** sign-in is off and a person opens an item
- **THEN** the tab "All sections" shows, with every section and the section
  navigation, as before the tabs

#### Scenario: AC5 the tab fits where the person comes from

- **WHEN** a person opens an exposed item from the page of a CVE
- **THEN** the item opens on its Security tab
- **WHEN** a person opens an item from the page of a sync run
- **THEN** the item opens on its Sources tab

### Requirement: The item page has one primary action, a More menu and action pills

The header of the item page SHALL have "Edit" as its one primary action,
for a person who may change the item, and SHALL put the other actions in a
menu "More": Copy, Save as template, See at a date, Print, then Delete
after a line, each only for a person who may use it. Under the header,
pills SHALL show only what needs action, each a link to its place: the
open exposures to a known exploited vulnerability that no decision answers
yet ("1 exploited CVE"; a decision other than "Confirmed: affected", such as
risk accepted, answers it), and an item with no owner ("No owner").

#### Scenario: AC1 the More menu

- **WHEN** a person who may change and delete the item opens "More"
- **THEN** it lists Copy, Save as template, See at a date, Print and
  Delete, Delete last; each action works as before
- **WHEN** a reader opens the item
- **THEN** there is no Edit, and "More" has only See at a date and Print

#### Scenario: AC2 a pill opens its place

- **WHEN** an item has an open exposure to a CVE of the CISA list of known
  exploited vulnerabilities and a person clicks the pill "1 exploited CVE"
- **THEN** the Security tab shows, at the vulnerabilities of the item, once
  the sections above them have their data
- **WHEN** the person scrolls away and clicks the pill again
- **THEN** the vulnerabilities come into view again
