# Delta for api-service

## ADDED Requirements

### Requirement: The "To do" counts of Data care

`GET /home/todo` SHALL give, in one statement read as the caller, the runs
that need a person (waiting for approval, held by the safety stop, and
failed while the newest run of their source), the records to review, the
records to link, the pairs of possible duplicates and the errors of the last
data quality run with the number of rules in error and the rule with the
most errors. Each count SHALL equal the number the page of today gives for
the same caller: `GET /sync-runs?needs_action=true`, `GET /sync-review`,
`GET /source-records?filter=to_link`, `GET /reports/duplicates` and
`GET /quality/summary`. The records to review and to link SHALL stop at
`bound` + 1 (`bound` is 1,000 and is in the answer), so the counts stay
cheap for a scoped caller on a source with many thousands of records.

#### Scenario: AC1 the counts equal the old pages

- **WHEN** a person of a unit calls `GET /home/todo`
- **THEN** each count equals the number of rows or the total that the
  matching list operation gives to the same person

#### Scenario: AC2 a unit sees only its own

- **WHEN** two units each have runs and records of their own sources
- **THEN** each unit counts only the runs and records of its own sources
  and the items it may read
- **AND** with sign-in off the counts hold every unit

#### Scenario: AC9 the counts stop at the bound

- **WHEN** a source has 300,000 records, 6,000 of them with no item, and
  5,000 runs
- **THEN** `to_review` and `to_link` are 1,001 and `bound` is 1,000
- **AND** the estimated cost of the statement, for a scoped caller, stays
  under `jit_above_cost`
