# jobs Specification

## Purpose

Background jobs: a queue and schedules in PostgreSQL, run by the worker, with their state visible to administrators.

## Requirements

### Requirement: Job queue in PostgreSQL

Jobs SHALL be rows of `jobs.job` with a kind, a JSON payload, a state (`queued`, `running`, `done`, `failed`), a
number of attempts, a time before which they do not run, the worker that runs them, a heartbeat, and a result or an
error. Schedules SHALL be rows of `jobs.job_schedule` with a name, a kind, a payload, either a 5-field cron
expression (UTC) or an interval in seconds, an on/off flag and the next time to run.

#### Scenario: AC1 schema

- **WHEN** the migrations run
- **THEN** schema `jobs` has `job` and `job_schedule`, the database refuses a schedule without exactly one of cron
  and interval, and the `cleanup_old_jobs` schedule exists

### Requirement: One job, one worker

A worker SHALL take only due, queued jobs of kinds it knows, with `for update skip locked`, so that two workers never
run the same job at the same time.

#### Scenario: AC2 claim with two connections

- **WHEN** two connections claim jobs at the same time
- **THEN** they get different jobs, a third gets nothing while both are locked, and a job whose claim was rolled back
  can be claimed again

### Requirement: Retries

A job that raises an error SHALL be queued again after a delay that doubles at each attempt (30 s first by default,
at most one hour), and SHALL be `failed` with its error after its last attempt.

#### Scenario: AC3 retry then fail

- **WHEN** a job fails three times with `max_attempts` 3
- **THEN** it waits about 30 s, then 60 s, then is `failed` with the error text

### Requirement: Stale jobs are taken back

A running job SHALL send a heartbeat. A running job without a heartbeat for longer than the stale time SHALL be
queued again, or `failed` after its last attempt. The old worker's result SHALL then be dropped.

#### Scenario: AC4 reclaim

- **WHEN** a running job's heartbeat is 10 minutes old
- **THEN** a worker queues it again (or fails it after its last attempt), a job with a fresh heartbeat stays running,
  and a late result of the old worker changes nothing

### Requirement: Results and built-in kinds

A job that ends well SHALL be `done` with its result. The built-in kinds SHALL be `noop` and `cleanup_old_jobs`,
which deletes `done` jobs older than `days` (payload, default 30) and keeps failed ones.

#### Scenario: AC5 run and clean up

- **WHEN** a worker runs a queued job, and later `cleanup_old_jobs`
- **THEN** the job is `done` with its result, and only old done jobs are deleted

### Requirement: A bad job never stops the worker

A handler result that is not a JSON object (for example a date, a list, or NaN) SHALL fail the job like an error of
the handler: it is retried, then `failed`. Any unexpected error in the worker loop SHALL be logged with its type only,
and the loop SHALL wait a little and go on.

#### Scenario: AC12 bad result

- **WHEN** a handler returns `{"at": <a datetime>}`, and the loop meets an unexpected error once
- **THEN** that job waits to retry with a clear error, and the worker keeps running and runs the next jobs

### Requirement: Cron expressions

The cron parser SHALL accept the standard 5 fields with `*`, numbers, ranges, lists, steps, and month and day names,
SHALL treat 0 and 7 as Sunday, and SHALL refuse invalid expressions and expressions that never match.

#### Scenario: AC6 parser

- **WHEN** the next time of `0 9 * * mon-fri`, `*/15 * * * *` or `30 2 29 2 *` is asked
- **THEN** it is the next matching minute in UTC, and `60 * * * *` or `0 0 30 2 *` is refused

### Requirement: A schedule slot runs once

Any worker SHALL fire due schedules under a PostgreSQL advisory lock. Each fired slot SHALL give one job, enforced by
a unique key on (schedule, slot). A new or re-enabled schedule SHALL start from now and not run missed slots.

#### Scenario: AC7 slot uniqueness

- **WHEN** several workers fire the same due slot at the same time, or fire it again from an old read
- **THEN** exactly one job exists for that slot, and the schedule's next time is in the future

#### Scenario: AC13 schedule deleted

- **WHEN** a schedule that already has jobs is deleted
- **THEN** the delete works, its jobs stay (without the schedule name, with their slot) and so does its history

### Requirement: Jobs API

`GET /jobs` SHALL list recent jobs, newest first, filtered by `state` and `kind`. `GET /jobs/schedules` SHALL list the
schedules with their last job. `POST /jobs/schedules/{name}/run` SHALL queue a job of the schedule now, made by the
`X-Actor` of the request. `PATCH /jobs/schedules/{name}` SHALL turn a schedule on or off. An unknown schedule is 404.
Database errors SHALL map to HTTP as in the CMDB module (duplicate 409, unknown reference 422, no database 503).

Every turn on, turn off and run now SHALL add a row to the append-only history `jobs.schedule_event` (schedule,
action, actor, time, job), in the same statement as the change. `GET /jobs/schedules/{name}/events` SHALL list it,
newest first; the history stays after the schedule or the job is deleted.

#### Scenario: AC8 API

- **WHEN** a client runs a schedule now, turns it off and lists the jobs by state
- **THEN** a queued job made by that actor is returned (201), the schedule is off with no next time, and only jobs in
  that state are listed

#### Scenario: AC14 schedule history

- **WHEN** a client turns a schedule off, on, and runs it now
- **THEN** its events list `run_now` (with the job), `enabled` and `disabled`, newest first, each with its actor

### Requirement: Observable jobs

Each job run SHALL emit a span named `job <kind>`, a `cairn.job.duration` metric and structured log lines with the job
id, kind and attempt, carrying the trace id. Error texts are stored with the job, never logged.

#### Scenario: AC9 telemetry

- **WHEN** a worker runs a job
- **THEN** the span, the metric and a `job done` log line with the same trace id are produced

### Requirement: Worker deployment

The Helm chart SHALL run `python -m cairn.jobs.worker` as its own Deployment, on by default with 1 replica, outside
the API Service.

#### Scenario: AC11 Helm

- **WHEN** the chart is installed with default values
- **THEN** one worker pod runs the worker command, with the service name `cairn-worker`

### Requirement: Only an administrator runs or turns schedules on and off

With sign-in on, `POST /jobs/schedules/{name}/run` and `PATCH /jobs/schedules/{name}` SHALL answer 403 to a caller
without the `admin` role, before any change (ADR 0010). With sign-in off, everyone may.

#### Scenario: AC7 a product owner presses "Run now"

- **WHEN** a product owner or an importer runs a schedule or turns it off
- **THEN** the answer is 403, and no job and no event of the schedule is added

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
