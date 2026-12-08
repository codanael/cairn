-- Background jobs (module `jobs`, ADR 0010): a job queue and schedules, both stored as data in their own schema.
-- Workers (`python -m cairn.jobs.worker`) take queued jobs with `for update skip locked`, so two workers never run
-- the same job. A running job sends a heartbeat; a job whose heartbeat stops is put back in the queue (or failed
-- after its last attempt). Schedules are rows: any worker fires the slots that are due, and the unique key
-- (schedule_name, slot) makes sure a slot gives at most one job, even when two workers fire it at the same time.
-- All times are UTC. Cron expressions are checked and computed in Python (cairn.jobs.cron); here only their shape.
-- Undo: `drop schema jobs cascade;` (only job data is lost, nothing in other schemas refers to it).
create schema jobs;
set local search_path = jobs, public;

create table job_schedule (
    name        text primary key check (name ~ '^[a-z][a-z0-9_]*$'),
    kind        text not null check (kind ~ '^[a-z][a-z0-9_.]*$'),
    description text not null default '',
    payload     jsonb not null default '{}' check (jsonb_typeof(payload) = 'object'),
    -- Exactly one of: a 5-field cron expression (minute hour day-of-month month day-of-week, UTC), or a number of
    -- seconds between two runs.
    cron        text check (cron ~ '^\s*\S+(\s+\S+){4}\s*$'),
    interval_s  integer check (interval_s between 10 and 31536000),
    enabled     boolean not null default true,
    -- The next slot to fire. Null: the next tick computes it from now (a new or re-enabled schedule never fires a
    -- slot from the past).
    next_run_at timestamptz,
    last_run_at timestamptz,
    updated_by  text,
    updated_at  timestamptz not null default now(),
    check ((cron is null) <> (interval_s is null))
);

create table job (
    id            bigint generated always as identity primary key,
    kind          text not null check (kind ~ '^[a-z][a-z0-9_.]*$'),
    payload       jsonb not null default '{}' check (jsonb_typeof(payload) = 'object'),
    state         text not null default 'queued' check (state in ('queued', 'running', 'done', 'failed')),
    attempts      integer not null default 0 check (attempts >= 0),
    max_attempts  integer not null default 3 check (max_attempts between 1 and 100),
    run_after     timestamptz not null default now(),
    locked_by     text,
    started_at    timestamptz,
    heartbeat_at  timestamptz,
    finished_at   timestamptz,
    result        jsonb,
    error         text,
    -- The schedule that made this job, and for a scheduled run the slot it fired. A run started by hand has no slot.
    -- When the schedule is deleted, its jobs stay: the name becomes null, the slot stays as history.
    schedule_name text references job_schedule (name) on delete set null,
    slot          timestamptz,
    created_by    text not null,
    created_at    timestamptz not null default now(),
    constraint job_schedule_slot_key unique (schedule_name, slot),
    check ((state = 'running') = (locked_by is not null))
);
-- The queue: what a worker may take next.
create index job_queued_idx on job (run_after, id) where state = 'queued';
-- Running jobs, to find the ones whose heartbeat stopped.
create index job_running_idx on job (heartbeat_at) where state = 'running';
-- The list of recent jobs, and the last job of each schedule.
create index job_created_idx on job (created_at desc, id desc);
create index job_schedule_created_idx on job (schedule_name, created_at desc, id desc);
-- Clean-up of old finished jobs.
create index job_finished_idx on job (finished_at) where state = 'done';

-- History of the changes people make to schedules (turn on, turn off, run now), written by the same statement as
-- the change. Append-only: the code only inserts. It has no link to job_schedule, so it stays when a schedule is
-- deleted. ADR 0010: jobs data uses this history instead of CMDB change sets.
create table schedule_event (
    id            bigint generated always as identity primary key,
    schedule_name text not null,
    action        text not null check (action in ('enabled', 'disabled', 'run_now')),
    actor         text not null,
    at            timestamptz not null default now(),
    -- The job a `run_now` added; null for other actions, or once the clean-up deleted that job.
    job_id        bigint references job (id) on delete set null,
    check (action = 'run_now' or job_id is null)
);
create index schedule_event_schedule_idx on schedule_event (schedule_name, at desc, id desc);
-- For the foreign key: deleting old jobs looks up their events.
create index schedule_event_job_idx on schedule_event (job_id) where job_id is not null;

-- Built-in schedule: delete finished jobs older than 30 days, every day at 03:00 UTC.
insert into job_schedule (name, kind, description, payload, cron, updated_by)
values ('cleanup_old_jobs', 'cleanup_old_jobs', 'Delete finished jobs older than 30 days', '{"days": 30}',
        '0 3 * * *', 'migration 0009');
