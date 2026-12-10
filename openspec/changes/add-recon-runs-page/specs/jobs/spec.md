# Delta for jobs

## ADDED Requirements

### Requirement: Only an administrator runs or turns schedules on and off

With sign-in on, `POST /jobs/schedules/{name}/run` and `PATCH /jobs/schedules/{name}` SHALL answer 403 to a caller
without the `admin` role, before any change (ADR 0010). With sign-in off, everyone may.

#### Scenario: AC7 a product owner presses "Run now"

- **WHEN** a product owner or an importer runs a schedule or turns it off
- **THEN** the answer is 403, and no job and no event of the schedule is added
