# Delta for web-ui

## ADDED Requirements

### Requirement: The Administration pages use the design system

The pages Data model, Lists, Uniqueness rules, Rights, Access, Jobs and API
log SHALL each have one `h1`, in a page header inside the content (not a
second banner). They SHALL use the tables, messages and fields of the
design system, keep the words of their labels, buttons and messages, and
fit a window of 1280 px without scrolling sideways.

#### Scenario: AC1 one h1 in the page header

- **WHEN** a person opens one of these pages
- **THEN** the page has one `h1`, inside `header.c-page-header` in the
  content, and only one banner (the top bar)

#### Scenario: AC2 no sideways scroll at 1280 px

- **WHEN** a person opens one of these pages in a window 1280 px wide
- **THEN** nothing goes past the right edge of the window
- **AND** in a window 1024 px wide the page does not scroll sideways either:
  a wider table scrolls in its own named region
- **AND** the actions of a row (Run now, Delete the rule) are in view at
  1280 px

#### Scenario: AC3 a visible focus

- **WHEN** the keyboard reaches the first control of one of these pages
- **THEN** it shows the focus ring (2 px)

#### Scenario: AC4 the class tree beside the class

- **WHEN** a person opens the data model page at a class
- **THEN** the navigation "Classes" lists the classes, indented by level,
  with the current one marked (`aria-current="page"`), beside the class
- **AND** after adding a class the message "The class is added." shows

#### Scenario: AC5 the same words

- **WHEN** an administrator saves a value of a list, the rights, or gives
  access
- **THEN** the message says "The value is saved.", "The rights are
  saved." or "The access is given." as before

#### Scenario: AC6 the sticky Save bar never hides the focus

- **WHEN** an administrator moves through the rights with the keyboard
- **THEN** "Save the rights" stays in view at the bottom of the window
- **AND** the bar never covers the focused choice
