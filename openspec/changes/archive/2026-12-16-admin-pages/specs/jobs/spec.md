# Delta for jobs

## ADDED Requirements

### Requirement: Failed or late jobs

`GET /jobs?attention=true` SHALL give, newest first, only the jobs that
failed or are late, optionally of one kind. A job SHALL be late when it waits
10 minutes past its `run_after`, or when it runs with no heartbeat for 2
minutes; every job of the API SHALL say so in `late`. A failed job SHALL be
given only while it needs a look: it ended (`finished_at`) in the last 7 days,
and no later job of the same schedule ended `done` (that run fixed it). The
clean-up deletes only done jobs, so without this rule every old failure would
stay on top. The statement SHALL not scan the done jobs (index
`job_attention_idx` of migration 0076); for a failed job of a schedule it reads
only the newer jobs of that schedule.

#### Scenario: AC1 only the failed and late jobs

- **WHEN** there are a done job, a failed job, a job waiting 30 minutes past
  its start time, a job waiting for a later time, a running job with no
  heartbeat for 10 minutes and a running job with a fresh heartbeat
- **THEN** `GET /jobs?attention=true` gives the stuck running job, the late
  waiting job and the failed job, newest first
- **AND** only the stuck and the waiting job have `late` true

#### Scenario: AC1b old and fixed failures are left out

- **WHEN** a job failed 8 days ago, a job of a schedule failed and a later job
  of the same schedule is done, and a job failed an hour ago
- **THEN** `GET /jobs?attention=true` gives only the failure of an hour ago

#### Scenario: AC2 the done jobs are not read

- **WHEN** the plan of the statement is read
- **THEN** it uses the index `job_attention_idx`
