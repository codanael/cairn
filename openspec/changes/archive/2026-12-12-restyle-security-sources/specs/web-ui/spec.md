# Delta for web-ui

## ADDED Requirements

### Requirement: The Security and Sources pages use the design system

The pages Vulnerabilities, the page of a vulnerability, Patches, the page
of an advisory, Feeds, Sources, the page and form of a source, the mapping
of a source, Identification rules, Which source wins, Sync runs, the page
of a run, Records to review, Records to link and the two imports SHALL each
have one `h1`, in a page header inside the content (not a second banner).
They SHALL use the tables, messages and fields of the design system, keep
the words of their labels, buttons and messages, and fit a window of
1280 px and of 1024 px without scrolling sideways.

#### Scenario: AC1 one h1 in the page header

- **WHEN** a person opens one of these pages
- **THEN** the page has one `h1`, inside `header.c-page-header` in the
  content, and only one banner (the top bar)

#### Scenario: AC2 no sideways scroll

- **WHEN** a person opens one of these pages in a window 1280 px or
  1024 px wide
- **THEN** nothing goes past the right edge of the window: a wider table
  scrolls in its own named region

#### Scenario: AC3 a visible focus

- **WHEN** the keyboard reaches the first control of one of these pages
- **THEN** it shows the focus ring (2 px)

#### Scenario: AC4 the page of a vulnerability answers on one screen

- **WHEN** a person opens the page of a vulnerability that items match
- **THEN** the page header shows the pill "N items affected"
- **AND** the first screen shows why it ranks, the business services at
  risk with their criticality (word and meter), and the owners of the
  exposed items

#### Scenario: AC5 the page of a vulnerability on paper

- **WHEN** a person prints the page of a vulnerability
- **THEN** the paper shows the line "Printed from Cairn on …", the
  services at risk and the exposed items with their owner
- **AND** no button, check box, choice, back link or navigation
- **AND** the tables fit the width of the paper

#### Scenario: AC6 pills only where action is needed

- **WHEN** a sync run failed, a run waits after the safety stop, the last
  import of a feed failed or its data is out of date, or a vulnerability
  matches items
- **THEN** a pill says so ("Failed", "Safety stop", "Import failed",
  "Data out of date", "N items affected")
- **AND** no other state of these pages has a pill

#### Scenario: AC7 the steps of an import

- **WHEN** a person imports a CSV file, with or without a column mapping
- **THEN** a numbered line shows the steps, the current one marked with
  `aria-current="step"`
- **AND** the buttons keep their words: "Check the file", "Send the file",
  "Import N rows"
