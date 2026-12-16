# Tasks

- [x] Migration 0009: schema `jobs`, tables, indexes, built-in schedule (AC1, `tests/test_jobs.py`)
- [x] Cron parser and next run of a schedule (AC6, `tests/test_jobs.py`)
- [x] Worker: claim, run, heartbeat, retry, reclaim, telemetry (AC2-AC5, AC9, `tests/test_jobs.py`)
- [x] Scheduler tick with an advisory lock and a unique slot key (AC7, `tests/test_jobs.py`)
- [x] API endpoints, `openapi.json`, UI client (AC8, `tests/test_jobs.py`)
- [x] Jobs page and main navigation (AC10, `ui/src/app/jobs.spec.ts`, `tests/test_e2e_jobs.py`)
- [x] Helm worker Deployment (AC11, `tests/test_jobs.py`)
- [x] A bad result or an unexpected error never stops the worker (AC12, `tests/test_jobs.py`)
- [x] Deleting a schedule keeps its jobs (AC13, `tests/test_jobs.py`)
- [x] History of schedule changes, `GET /jobs/schedules/{name}/events` (AC14, `tests/test_jobs.py`)
- [x] ADR 0010
