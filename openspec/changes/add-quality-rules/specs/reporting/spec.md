# Delta for reporting

## ADDED Requirements

### Requirement: Data quality rules

A data quality rule SHALL have a code, a name, a description (how to fix
the item), a category, a scope (a query of the filter engine without
columns and sort), a test (a filter of the engine), `test_finds`
(`errors`: the items of the scope that match the test are wrong; `valid`:
those that do not match it are wrong), a severity (`low`, `medium`,
`high`), `enabled` and a state (`ok`, or `broken` with a message). A rule
SHALL be stored as JSON and turned into SQL only by the functions
`cmdb.filter_*` (ADR 0052): no value of a rule enters the SQL text. Every
role SHALL read the rules. Only an administrator (or a caller without
roles, with sign-in off) SHALL create, change, delete or run them now: the
database refuses everyone else with SQLSTATE `CMD03` (403). Every write
SHALL be a version in `reporting.history` with its change set. Six example
rules SHALL be seeded, turned on, at severity medium.

#### Scenario: AC1 who may write rules

- **WHEN** a writer that is not an administrator, or a read-only role,
  creates, changes, deletes or runs the rules (through the API, or by SQL
  as the database user with the roles of that person)
- **THEN** each is refused with 403 (`CMD03` by SQL), and each can still
  read the rules, the summary and the runs; an administrator's writes are
  versions with the change set

#### Scenario: AC2 a rule the engine refuses

- **WHEN** an administrator saves a rule whose test names an attribute
  that does not exist, or a scope with columns
- **THEN** the answer is 422 with the message of the engine

### Requirement: The run of the rules

The job `reporting.quality_run` SHALL run every rule that is on, every
night and on demand, in the worker as the owner of the tables, so a
finding is true for the whole CMDB. For each rule it SHALL run one
set-based statement (never one per item) that adds a finding for each new
item in error, deletes the findings of items that are right again, keeps
`since` for the findings that stay, and writes the counts of the day per
organization (items checked, items in error). A finding and a count SHALL
carry the organization of its item. A rule that fails SHALL be marked
broken with a plain message, keep its findings, and not stop the run.

#### Scenario: AC3 add, remove, keep since

- **WHEN** a rule runs, an item is fixed, a new item is wrong, an item
  moves to another organization, and the rule runs again
- **THEN** the fixed item has no finding, the new item has one with a new
  `since`, the others keep their `since`, and the moved item's finding
  carries its new organization

#### Scenario: AC4 a second run with no change

- **WHEN** the rules run twice with no change between
- **THEN** the second run writes no finding, no rule and no version; it
  writes only the counts of the day (and its own run row)

#### Scenario: AC5 a broken rule

- **WHEN** a rule names an attribute that was deleted, or a stored rule is
  hostile (SQL in a field name or a class, a group that is not a list)
- **THEN** each is marked broken with a message that holds no SQL of the
  rule, the other rules run, and a hostile value only finds nothing

#### Scenario: AC6 one statement per rule on the large seed

- **WHEN** the job runs on the large seed
- **THEN** it runs one statement per rule (plus its time limit), a start
  and an end, and each rule takes less than 10 seconds

### Requirement: Data quality follows the read scope

`GET /quality-rules`, `GET /quality-rules/{code}` and `GET
/quality/summary` SHALL count only the items of the organizations the
caller reads (policies on `quality_finding` and `quality_daily` for
`cairn_scoped`). `GET /quality/runs` and the result of the job (`GET
/jobs`) SHALL hold no count of items. Only the run (the owner, with no
caller and no change set) SHALL write the state of a rule.

#### Scenario: AC7 unit A sees nothing of unit B

- **WHEN** the rules ran on items of two units and a person of unit A
  reads the rules, one rule, the summary per organization (also filtered on
  unit B) and the runs, and reads the tables by SQL as `cairn_scoped`
- **THEN** no name, id or count of unit B is in any answer, the counts of
  a rule are those of the same search as that person, and `cairn_scoped`
  without a scope sees no finding and no count
