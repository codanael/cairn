# Background jobs: a queue, a worker and schedules in PostgreSQL

## Why

Roadmap item 0.2 (phase 0, enablers). Syncs, feed imports, CVE matching and clean-up must run outside HTTP requests,
often on a timetable. The API is stateless on OpenShift, so it cannot keep timers. People must see the schedules,
turn them off and start them by hand. The choice of a PostgreSQL queue over OpenShift CronJobs is in ADR 0010.

## What changes

- Migration 0009: schema `jobs` with `job` (the queue) and `job_schedule` (cron or interval, UTC), and a built-in
  `cleanup_old_jobs` schedule (every day at 03:00 UTC, deletes done jobs older than 30 days).
- Module `cairn.jobs`: a registry of job kinds, a cron parser of our own (no new dependency), and a worker,
  `python -m cairn.jobs.worker`. Workers claim jobs with `for update skip locked`, send heartbeats, take back stale
  jobs, retry with a growing delay, and fire schedules under an advisory lock with a unique (schedule, slot) key.
  Each job gets a span, a duration metric and structured logs.
- API: `GET /jobs`, `GET /jobs/schedules`, `POST /jobs/schedules/{name}/run`, `PATCH /jobs/schedules/{name}`.
  Writes take `X-Actor` as the other writes do. `openapi.json` and the UI client are regenerated.
- UI: a Jobs page and a main navigation.
- Helm: a worker Deployment, on by default with 1 replica.

## Out of scope

Creating or editing schedules through the API or the UI (modules add them by migration), cancelling a running job,
job priorities, time zones other than UTC, waking workers with `LISTEN/NOTIFY`, sign-in and rights (phase 1).
