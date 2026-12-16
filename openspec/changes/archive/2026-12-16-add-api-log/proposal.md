# Log of API calls

## Why

Roadmap item 1.4 (phase 1, sign-in and roles), gap row "Log of API calls".
The CMDB history says what changed, but not who tried to change something and
was refused, nor the calls that changed nothing or that changed jobs or
rights. Administrators and the RSSI need to answer "who called what, when,
with which result".
[ADR 0014](../../../docs/adr/0014-log-of-api-calls.md) explains where and how
the log is written.

## What changes

- Migration 0012: schema `audit` with the table `api_call`, and the
  schedule `cleanup_api_log` (daily, 365 days).
- A middleware notes every write call (`POST`, `PUT`, `PATCH`, `DELETE`) and
  every refused call (401, 403) of a known route; a background writer stores
  them in batches after the response, in its own transactions. Losses are
  counted (`cairn.api_log.dropped`) and logged; they never fail a request.
  The request id is also stored in the change set.
- API: `GET /audit/calls` with filters (actor, statuses, route, from, to),
  newest first, paged, for `admin` and `rssi` only.
- Job kind `audit.cleanup_api_log`.
- Web UI: an "API log" page and its navigation link, for `admin` and `rssi`.
- Setting `CAIRN_API_LOG_BUFFER` (default 10000).

## Out of scope

Logging reads that succeed, sending the log to an outside log store (SIEM),
making the log tamper-proof, and a page to change the number of days kept (it
is the `days` of the schedule's payload).
