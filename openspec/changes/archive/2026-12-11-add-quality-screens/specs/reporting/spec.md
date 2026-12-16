# Delta for reporting

## ADDED Requirements

### Requirement: The error list of a data quality rule

`GET /quality-rules/{code}/items` SHALL give a page (`limit` 1 to 200,
`offset`) of the items that broke the rule at the last run, by name, with
the class, the lifecycle, the organization of the item and `since`, and
the total. With `organization` (and `include_sub_organizations`), only the
findings of these organizations. It SHALL run as the caller in one
statement: only the findings of the organizations the caller reads, and
only the items the caller may read now. An unknown code SHALL be 404.

#### Scenario: AC1 a unit sees only its findings

- **WHEN** a product owner of unit A reads the error list of a rule that
  found items of units A and B
- **THEN** the list holds only items of unit A, its total equals the
  errors of the rule that unit A reads on the other screens, and nothing
  of unit B (no name, no id) is in the answer; the same function called by
  SQL as `cairn_scoped` gives the same

#### Scenario: AC2 paging

- **WHEN** a caller reads the list one item at a time
- **THEN** each page has the same total, the pages differ, and the order
  is by name

### Requirement: The export of the error list of a rule

`GET /quality-rules/{code}/export` SHALL give the error list as a CSV or
an Excel file (`format`, `separator`, `headers`, `raw`, `organization`),
with the columns `name`, `class`, `organization`, `lifecycle`, `since`
(UTC) and `id`, through the export of step 5: the rows are read in blocks
from one statement, at most 100,000 items (more is 422), the time limit
and the number of exports at once of every export. It SHALL run as the
caller. Every export, this one included, SHALL be in the log of API calls
(who, when, which rule; never the content). The list itself is a read and
SHALL NOT be in the log.

#### Scenario: AC3 the export follows the caller and is logged

- **WHEN** units A and B export the error list of the same rule
- **THEN** each file holds only the items of its unit, and the log of API
  calls holds both exports with the actor, the status and the code of the
  rule; an unknown rule is 404 and is in the log too

### Requirement: The rules an item breaks

`GET /cis/{ci_id}/quality` SHALL give the rules the item broke at the last
run, the most severe first, with the description (how to fix) and
`since`. An item the caller may not read SHALL be 404, as an unknown one.

#### Scenario: AC4 the item page

- **WHEN** a caller opens the page of an item that breaks a rule
- **THEN** the section "Data quality" lists the rule with a link to its
  page; an item that breaks no rule shows no section; an item of another
  unit is 404

### Requirement: Data quality screens

The UI SHALL have a lazy page "Data quality" (every rule by category, with
the items checked, the errors, the percent in plain text, a trend of 30
days, the counts per organization, and a filter by organization), the page
of a rule (what it checks and when an item is wrong, in words, how to fix,
the error list with paging, the export and its address), and for
administrators the rule editor, built with the condition builder of the
search screen (the same component, not a copy), with a live count of the
items that would be errors among those the user reads. A broken rule SHALL
show why in plain words, without the places of the engine. The screens
follow `docs/ui-design.md`: no colour but for a broken rule, labels on
every control, the focus moves to a new condition.

#### Scenario: AC5 an administrator edits a rule and runs it now

- **WHEN** an administrator opens a rule, adds a condition to its items
  checked with the condition builder, changes "Wrong when", saves and runs
  the rules now
- **THEN** the editor shows the live count, the rule page shows the new
  words, and after the run the page lists the items that the run found

#### Scenario: AC6 a unit user on every screen

- **WHEN** a product owner of unit A opens "Data quality", the page of a
  rule and its export
- **THEN** the counts, the list and the file hold only the items of unit A
  (and shared ones), and there is no "New rule", "Edit" or "Run now"

#### Scenario: AC7 a broken rule

- **WHEN** a rule is broken ("the test: where.field: there is no field
  attr:gone")
- **THEN** the list and the page of the rule say "The test: there is no
  field attr:gone." and the page keeps the list of the earlier run
