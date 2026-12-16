# Delta for web-ui

## ADDED Requirements

### Requirement: The page To do

The page `/todo` SHALL show one row per kind of work that waits (runs that
need the person, records to review, records to link, possible duplicates,
data quality errors) with its count from `GET /home/todo`, each a link to
the page of today that lists the same things, filtered when that page has
the filter. Nothing SHALL be decided on the page. "To do" SHALL be the first
link of the navigation of Data care and of an administrator, and the pages
it stands for SHALL keep their address.

#### Scenario: AC4 a row opens the page

- **WHEN** a person of Data care opens "To do" and follows "Records to link"
- **THEN** the page "Records to link" opens with as many records as the
  count of the row

### Requirement: Home of Data care and of an administrator

The Home of Data care SHALL start with the "To do" counts as a row of
number links, then "Runs that need you" and "Sources with no recent
successful run", each its own request with its own error. Each number link
SHALL be named by what it counts and its number ("Records to review 5"), not
by the number alone. A count of records above the bound of `GET /home/todo`
SHALL show as "1,000+", on Home and on To do. The Home of an administrator
SHALL show the same blocks, then "Platform" with the jobs that failed in the
last 24 hours and the feeds late or in error.

#### Scenario: AC5 the numbers of Home

- **WHEN** a person of Data care signs in
- **THEN** Home shows the counts first, and each number opens the page of
  today with the same number of rows

### Requirement: Sync runs opens on the runs that need action

The Sync runs page SHALL open on the filter "Needs action" for Data care and
an administrator, SHALL keep the filter in the address, and SHALL offer every
run in one click. A link that means every run (the runs of a source on its
page, the way back from the page of a run) SHALL name `state=all`. The page
of a run SHALL start with one sentence that says
its records, what its plan or its result does, and why it waits.

#### Scenario: AC6 all runs in one click

- **WHEN** a person of Data care opens Sync runs and follows "Show all runs"
- **THEN** the address has `state=all` and every run is listed

#### Scenario: AC10 the runs of a source are all its runs

- **WHEN** a person of Data care opens a source and follows "All runs of
  this source, with their records"
- **THEN** the address has `source=<code>&state=all` and every run of the
  source is listed, done ones too

#### Scenario: AC7 the sentence of a held run

- **WHEN** a run is held by the safety stop
- **THEN** its page starts with "1,204 records: 12 to create, 40 to change,
  3 missing. Held:" and the reason
