# ADR 0010: Background jobs in a PostgreSQL queue

- Status: proposed
- Date: 2026-12-08

## Context

Later roadmap items need work that runs outside an HTTP request, often on a
timetable: connector syncs, feed imports, CVE matching, audit rules,
notifications, clean-up. The API is stateless and runs on OpenShift, maybe
with several replicas, so it cannot keep timers in memory. We need a queue,
a way to run jobs, and schedules. People must see the schedules, turn them on
and off, and start one by hand, from the UI.

Options:

| Option | For | Against |
|---|---|---|
| A queue and schedules as tables in PostgreSQL, a worker process (chosen) | No new service. Jobs and schedules are data: the API and the UI read and change them. Same backups, same transactions as the rest. `for update skip locked` is made for this. | We write and maintain a small queue (about 400 lines). PostgreSQL carries the polling load (small at our scale). |
| OpenShift CronJobs | Built into the platform. | A schedule lives in the Helm chart, not in the data: the UI cannot show it or turn it off, and changing one needs a deploy. A pod per run is slow and heavy. No queue for jobs started by hand. |
| A broker (RabbitMQ, Redis) with Celery or similar | Mature, many features. | A new service to run, secure and back up on-prem, and new dependencies (ADR 0004). Schedules still need a place to live. Too much for our volume. |
| A library (procrastinate, pgqueuer) | Ready-made PostgreSQL queue. | New dependencies with their own tables and migrations, outside our migration rules (docs/data-access.md). |

## Decision

- **Module `jobs`, schema `jobs`.** Table `job` is the queue, `job_schedule`
  holds the schedules. A module adds its schedules with a migration and its
  job kinds with `@register("kind")` in Python.
- **Worker process.** `python -m cairn.jobs.worker` runs from the same image
  as the API, as its own Deployment (on by default, 1 replica). Workers take
  jobs with `for update skip locked`, so many can run side by side.
- **At least once.** A running job sends a heartbeat. A job whose heartbeat
  stops is queued again, so a handler must be safe to run twice. A failed job
  is retried after 30 s, then 60 s, ... (at most one hour), up to
  `max_attempts` (3 by default), then marked `failed` with its error.
- **Schedules as data.** A 5-field cron expression (UTC) or a number of
  seconds. Any worker fires due slots, under an advisory lock. The unique key
  `(schedule_name, slot)` makes sure one slot gives one job, even if two
  workers fire it. Missed slots are not run one by one: a schedule runs once,
  then waits for its next time.
- **History of schedule changes, not CMDB change sets.** Rule 11 of
  docs/data-access.md says every write has a change set, so that history says
  who and why. Jobs and schedules are not configuration items, so jobs data
  meets this rule with its own history, not with `cmdb.change_set`: every
  turn on, turn off and run now adds a row to the append-only table `jobs.schedule_event`
  (schedule, action, actor, time, job), in the same SQL statement as the
  change. `GET /jobs/schedules/{name}/events` shows it. Jobs carry their own
  history: who made them (`created_by`), their attempts, result and error.
- **No new dependency.** The cron parser is about 100 lines of our own code.

## Consequences

- Schedules and jobs show in the API (`/jobs`, `/jobs/schedules`) and on the
  Jobs page, and can be turned off or run by hand without a deploy.
- Job handlers must be idempotent.
- Times in cron expressions are UTC. Local time zones need `tzdata` in the
  image; we can add them later if users need them.
- Workers look at the queue every 2 seconds when idle. If that is too slow or
  too much load, `LISTEN/NOTIFY` can wake them instead, without a schema change.
- The worker has no HTTP port and no probes yet; its heartbeats in the
  `job` table show that it works.
