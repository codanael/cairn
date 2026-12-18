# Delta for notifications

## ADDED Requirements

### Requirement: Alerts before a date

An administrator SHALL be able to set alerts that tell people, every
night, about the items whose date (the end of support, or an attribute of
type date) is within a number of days chosen from 0 to 3,650, at most ten
thresholds. An alert SHALL fire once for an item, a date and a threshold,
also after a retry or a restart; a changed date SHALL fire again; a past
date SHALL NOT fire. Only the smallest threshold reached SHALL fire. A
person SHALL get a line only for an organization they may read, and one
line for one night of an alert and an organization, with the count of
items. An alert whose scope no longer fits the model SHALL say "needs a
fix" and be skipped, and the others SHALL go on. The preview SHALL count
the items the caller may read and write nothing.

#### Scenario: AC1 the threshold fires once

- **WHEN** an item has 25 days left, with the thresholds 90, 30 and 7, and
  the alert runs twice
- **THEN** one alert for the 30 days exists

#### Scenario: AC2 a changed date

- **WHEN** the date of an item that fired changes to a later one that is
  within a threshold
- **THEN** the alert fires again

#### Scenario: AC3 tenancy

- **WHEN** a recipient may not read the organization of an item
- **THEN** that person gets no line for it

#### Scenario: AC4 one line a night

- **WHEN** 300 items of one organization fire in one night
- **THEN** each recipient gets one line with the count 300
