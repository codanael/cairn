# Delta for web-ui

## ADDED Requirements

### Requirement: The page "Item at a date"

The page "Item at a date" (`/cis/{id}/at?at=...`) SHALL be loaded on first
use. It SHALL show, read only, the item as it was at that date: a line
such as "The item as it was on 1 June 2026 at
08:00:00 (GMT+02:00)", the fields, the version
(when, by whom, until when), the attributes, the identifiers and the
relationships (each related item opens at the same date), a field "Date and
time" with "Show", a link "See this item today", and what is not shown at a
date (contacts, software, vulnerabilities, impact, location, last seen; the
names of today). A date before the item, or a period when the user could
not see it, SHALL say "This item did not exist at that date, or you could
not see it then." The history section of the item page SHALL link each
line to the item at its date ("See the item at this date").

#### Scenario: AC6 from the history to the past and back

- **WHEN** a user opens the oldest line of the history of a renamed item,
  then the newest, then "See this item today"
- **THEN** the page shows the old name, then the new name with its
  identifiers and attributes, then the item page; a date before the item
  shows the message
