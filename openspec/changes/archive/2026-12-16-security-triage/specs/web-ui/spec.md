# Delta for web-ui

## ADDED Requirements

### Requirement: The Vulnerabilities page is a triage list

The Vulnerabilities page SHALL show four quick filters as plain toggles,
"Known exploited", "Reaches a critical service", "No decision yet" and "New
this week", and the other filters behind "More filters", which SHALL be open
when it holds a choice. Every filter SHALL be in the address, so a shared
address opens the same list. A bare address SHALL open on "My items" for an
editor and on every item the person may read for Security.

#### Scenario: AC3 quick filters in the address

- **WHEN** a person ticks "Known exploited"
- **THEN** the address has `kev=yes` and only known exploited
  vulnerabilities are listed
- **AND** opening that address again shows the toggle ticked

#### Scenario: AC4 the default by profile

- **WHEN** an editor opens the Vulnerabilities page
- **THEN** the list is on their own items, and "Items" shows "My items"

### Requirement: The line of the feeds on the security pages

The Vulnerabilities page, the page of a CVE and the Patches page SHALL show
the date of the data of each feed that is on in their page header, and SHALL
turn it into a warning banner that names the feed when a feed is late or its
last import failed. The Feeds page SHALL stay out of the daily Security
navigation, in the group Sources, at the same address.

#### Scenario: AC5 a late feed

- **WHEN** the feed of the known exploited vulnerabilities is late
- **THEN** the Vulnerabilities page and the CVE page show a banner that names
  it, with a link to the Feeds page

### Requirement: The CVE page in the order of the question

The page of a CVE SHALL show, in this order: why it ranks and the business
services at risk, the exposed items with their owner and decision, the
decisions, "What to do" (the fixed versions, then the patches), then the
folded parts "What the feeds say" and "References". On paper the folded
parts SHALL be open.

#### Scenario: AC6 order, folds and print

- **WHEN** a person opens the page of a CVE and prints it
- **THEN** the parts come in the order of the question, the folded parts are
  closed on screen and open on paper

### Requirement: Exports and decisions on the CVE page

The header of the page of a CVE SHALL have "Print" and "More" with "Export
the exposed items" and "Export the owners", each a CSV file of every exposed
item the person may read. A writer SHALL tick several of their exposed items
and record one decision for all of them.

#### Scenario: AC7 exports

- **WHEN** a person chooses "More", then "Export the owners"
- **THEN** a CSV file with one line for each exposed item and its owner is
  saved

### Requirement: Software under Security for the Security profile

In the navigation of the Security profile, Software SHALL be in the group
Security, after Patches; the full navigation SHALL keep it under Inventory.
The field "Below version" SHALL have a worked example as its placeholder.

#### Scenario: AC8 Software in the Security group

- **WHEN** a person with the role rssi signs in
- **THEN** the group Security of the navigation has Vulnerabilities,
  Patches and Software
