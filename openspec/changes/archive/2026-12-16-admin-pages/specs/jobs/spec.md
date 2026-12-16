# Delta for jobs

## ADDED Requirements

### Requirement: Failed or late jobs

`GET /jobs?attention=true` SHALL give, newest first, only the jobs that
failed or are late, optionally of one kind. A job SHALL be late when it waits
10 minutes past its `run_after`, or when it runs with no heartbeat for 2
minutes; every job of the API SHALL say so in `late`. The statement SHALL not
read the done jobs (index `job_attention_idx` of migration 0076).

#### Scenario: AC1 only the failed and late jobs

- **WHEN** there are a done job, a failed job, a job waiting 30 minutes past
  its start time, a job waiting for a later time, a running job with no
  heartbeat for 10 minutes and a running job with a fresh heartbeat
- **THEN** `GET /jobs?attention=true` gives the stuck running job, the late
  waiting job and the failed job, newest first
- **AND** only the stuck and the waiting job have `late` true

#### Scenario: AC2 the done jobs are not read

- **WHEN** the plan of the statement is read
- **THEN** it uses the index `job_attention_idx`
