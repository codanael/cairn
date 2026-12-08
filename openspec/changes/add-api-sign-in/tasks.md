# Tasks

- [x] RS256 check with the standard library and token rules (AC2, `tests/test_auth.py`)
- [x] Keys from the discovery document, cached, refreshed with a rate limit (AC3, `tests/test_auth.py`)
- [x] One authentication dependency on every data router; roles; 401 and 403 (AC1, AC4, `tests/test_auth.py`)
- [x] `GET /me` and `GET /config` (AC1, AC5, `tests/test_auth.py`)
- [x] Auth modes, `from_env` rules, server entry point, Helm values (AC6, `tests/test_auth.py`)
- [x] Migration 0010: `origin` and `actor_subject` on change sets; actor from the token, jobs too (AC7,
  `tests/test_auth.py`)
- [x] `openapi.json`, UI client, `X-Cairn-Origin: ui` in the UI (AC8, `tests/test_api_skeleton.py`,
  `ui/src/app/origin.spec.ts`)
- [x] ADR 0011
