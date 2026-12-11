# Delta for web-ui

## ADDED Requirements

### Requirement: The field "As of" of the search page

The search page SHALL have a field "As of" (date and time, empty means
now), kept in the address with the query. When the search has a date, a
line above the results SHALL say "The CMDB as it was on 1 June 2026 at
08:00:00 (GMT+02:00)" with a button "Back to today", the sentence that
reads the query back SHALL end with "as they were on ...", each item of
the results SHALL open the page "Item at a date" at that date, and "Last
seen" SHALL not be offered as a column. An error of the engine on `at`
SHALL show under the field.

#### Scenario: AC8 a search as of a date and back

- **WHEN** a user sets "As of" to a date when an item had its old name,
  searches, reloads the page, opens the item, comes back and presses
  "Back to today"
- **THEN** the list shows the old name with the line "The CMDB as it was
  on", the reload keeps it, the item opens at that date, and "Back to
  today" shows the new name with an empty field

#### Scenario: AC9 export as of a date

- **WHEN** the user exports such a search
- **THEN** the file holds the items of that date and carries the date in
  its name
