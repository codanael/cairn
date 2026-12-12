# Delta for web-ui

## ADDED Requirements

### Requirement: The app shell has a side navigation in groups and a top bar

The UI SHALL show, to a person who may see its pages, a side navigation
named "Main" with the links of `ui/src/app/nav-items.ts` in the groups
Inventory, Security, People, Reports, Sources and Administration, and a
top bar (`header`) with the button "Navigation", "Find an item", the
person's name and roles, and "Sign out". Every route that has no
parameter SHALL have a navigation link that stands for it, except the
sign-in pages and "Page not found". The shell SHALL write nothing to the
browser storage until the person closes or opens a group.

#### Scenario: AC1 each link opens its page

- **WHEN** an administrator clicks a link of the navigation
- **THEN** its page opens and the link has `aria-current="page"`; on a page
  under it (an item, a rule) the same link is current

#### Scenario: AC2 groups open and close

- **WHEN** a person closes a group and reloads the page
- **THEN** the group is still closed, and the group of the current page is
  open whatever they chose; before that, the browser storage is empty

#### Scenario: AC3 links by role

- **WHEN** a reader signs in
- **THEN** the navigation has no "Import" and no "API log"; a writer sees
  "Import"

#### Scenario: AC4 find an item

- **WHEN** a person presses `/` outside a field, types words and presses
  Enter
- **THEN** the item list opens at `/?in=everywhere&q=<words>`

#### Scenario: AC5 keyboard order

- **WHEN** a person presses Tab from the top of the page
- **THEN** the focus goes to the skip link, the navigation, the top bar,
  then the page; the skip link moves the focus to the page

#### Scenario: AC6 narrow window

- **WHEN** the window is narrower than 1024 px
- **THEN** the navigation is hidden; the button "Navigation" opens it, and
  Escape closes it and puts the focus back on the button; Tab after its
  last link closes it too; a link closes it, opens its page and puts the
  focus on the page

#### Scenario: AC7 print

- **WHEN** a page is printed
- **THEN** the navigation and the top bar are not printed
