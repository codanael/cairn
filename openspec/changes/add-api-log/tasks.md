# Tasks

- [x] Migration 0012: schema `audit`, table `api_call`, schedule `cleanup_api_log` (AC1, AC5, `tests/test_api_log.py`)
- [x] Middleware and background writer; request id in the change set (AC1, AC2, AC3, AC4, `tests/test_api_log.py`)
- [x] Retention job `audit.cleanup_api_log` (AC5, `tests/test_api_log.py`)
- [x] `GET /audit/calls`, admin and RSSI only (AC6, `tests/test_api_log.py`)
- [x] "API log" page and link (AC7, `ui/src/app/api-log.spec.ts`, `tests/test_e2e_api_log.py`)
- [x] `openapi.json` and the UI client regenerated; ADR 0014; README and docs/data-access.md
