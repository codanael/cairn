# Delta for web-ui

## ADDED Requirements

### Requirement: Dashboards in the web UI

The page "Dashboards" SHALL list the dashboards of the user and those
shared with them, with the owner, who sees it, the number of widgets and
"Needs a fix". The page of a dashboard SHALL show its widgets in a grid of
two columns: a count as a number; groups as horizontal bars in one colour
with the number at the end of each bar (or a line for counts per month),
with the same numbers in a table; the first rows as a table; the data
quality errors per rule as bars; a link "See the items" to the search or
the saved search; and "Needs a fix" with the message for a widget that does
not run. Charts SHALL be plain SVG, with no new dependency. The pages SHALL
load on first use and the first download SHALL stay under about 450 kB.

#### Scenario: AC7 open the Overview

- **WHEN** a person opens "Dashboards" from the menu, then the Overview
- **THEN** the number of items, the bars by class with their numbers and
  their table match the estate, and "See the items" opens the search with
  the same total

#### Scenario: AC8 a widget to fix

- **WHEN** a dashboard has a widget whose attribute is gone
- **THEN** the list says "Needs a fix", the widget says what is wrong, and
  the other widgets show their numbers
