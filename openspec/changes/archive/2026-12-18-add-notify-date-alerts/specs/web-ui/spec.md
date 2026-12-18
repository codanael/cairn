# Delta for web-ui

## ADDED Requirements

### Requirement: The page Alerts before a date

The page "Alerts before a date" (`/date-alerts`) SHALL list the alerts with
their date, days, scope, who is told and state, and let an administrator
add, change, turn on or off, remove and count tonight's items of an alert.
It SHALL be in the Administration area and load on first use. A line of
an alert in the bell and the page "Notifications" SHALL say which date
comes and when, with the name of the alert as its source.

#### Scenario: AC5 an administrator turns an alert on

- **WHEN** an administrator opens the page, changes the seeded alert, turns
  it on and saves
- **THEN** the list says "On" after the save
