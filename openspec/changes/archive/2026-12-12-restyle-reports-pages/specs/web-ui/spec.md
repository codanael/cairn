# Delta for web-ui

## ADDED Requirements

### Requirement: The Reports pages use the design system

The pages Search, Saved searches, a saved search, Data quality, a data
quality rule and its editor, Dashboards, a dashboard and its editor,
Delete items, Change items and Copy an item SHALL each have one `h1`, in
a page header inside the content (not a second banner). They SHALL use
the tables, messages, fields and charts of the design system, keep the
words of their labels, buttons and messages, and fit a window of 1280 px
and of 1024 px without scrolling sideways.

#### Scenario: AC1 one h1 in the page header

- **WHEN** a person opens one of these pages
- **THEN** the page has one `h1`, inside `header.c-page-header` in the
  content, and only one banner (the top bar)

#### Scenario: AC2 no sideways scroll

- **WHEN** a person opens one of these pages in a window 1280 px or
  1024 px wide
- **THEN** nothing goes past the right edge of the window: a wide table
  scrolls in its own named region

#### Scenario: AC3 a visible focus

- **WHEN** the keyboard reaches the first control of one of these pages
- **THEN** it shows the focus ring (2 px)

#### Scenario: AC4 a search at a past date

- **WHEN** a person runs a search as of a past date
- **THEN** a banner under the page header says "The CMDB as it was on …"
  and has the button "Back to today"

#### Scenario: AC5 the steps of a bulk change

- **WHEN** a person opens Delete items or Change items
- **THEN** the three steps show on one line, each with its number, and
  the current one is marked `aria-current="step"`

#### Scenario: AC6 charts in the data colours

- **WHEN** a person opens a dashboard
- **THEN** the bars are drawn in the colour of the token `--data-1`, a
  count keeps the class `number`, and each widget is a region named by its
  title
