# ADR 0014: Log of API calls, written after the response

- Status: proposed
- Date: 2026-12-08

## Context

Roadmap item 1.4 asks for a log of the write calls to the API (gap row "Log of
API calls"): who called what, when, with which result. Refused calls (401 and
403) matter too: they show a person or a script that tries what it may not.
The CMDB history already says what changed (change sets); this log also
covers calls that changed nothing (refused, invalid, failed) and calls of
other modules (jobs, rights).

[docs/data-access.md](../data-access.md) rule 2 says a request runs one
statement. Writing the log in the transaction of the request would add a
second one, and a refused or failed request rolls back its transaction, so
its log row would be lost exactly when it matters.

| Option | For | Against |
|---|---|---|
| A middleware notes the call; one background task per process writes batches from a bounded in-memory queue, after the response (chosen) | The request never waits for the log and never fails because of it. Refused and failed calls are kept. One insert per batch, not per call. | Calls still in memory are lost if the process is killed (not on a normal stop). A full queue drops calls. Both are counted and logged. |
| Insert in the middleware, after the response, in its own short transaction | Simple. Nothing in memory. | Every write call takes a second pooled connection; when PostgreSQL is slow, requests hold the worker of the server longer. |
| Insert in the request transaction | One commit for data and log. | Breaks rule 2. Lost on rollback, so no refused calls. |
| PostgreSQL logs (`log_statement`, pgaudit) | Nothing to write. | No route, actor or roles; an extension for the DBA; not readable in the UI. |

## Decision

- **Module `audit`, schema `audit`**, table `api_call`. One row per call of
  a known route that is a write (`POST`, `PUT`, `PATCH`, `DELETE`, whatever
  its status) or was refused (401, 403, also for reads), and only when the
  route really takes the method. A request to an unknown path, or to a known
  path with another method (405, e.g. `POST /ui/x`), is not logged: URL scans
  would fill the table.
- **What is kept:** time, method, route template (`/cis/{ci_id}`), path
  parameters, status, actor (the token's user, or the declared `X-Actor` with
  sign-in off), Keycloak subject, roles, origin (`ui` or `api`), client id
  (`azp`), a request id, the trace id, the duration, and the change set the
  call committed. The request id is also stored in the change set, so the two
  match. **Never** the body, the token, other headers or the query string.
  Control characters in texts (a NUL in a path parameter or in `X-Actor`)
  are stored as U+FFFD: PostgreSQL cannot store a NUL.
- **Written after the response** by `ApiLog`: the middleware puts the call
  in a queue of `CAIRN_API_LOG_BUFFER` calls (default 10,000) and never waits.
  One task writes up to 200 calls with one `insert ... from
  jsonb_to_recordset`, in its own transaction, on the API's pool (waiting at
  most 2 seconds for a connection). On a normal stop, the queue is written
  first, for up to 3 seconds; not when the pool never reached the database
  (then nothing can be written, and the stop does not wait).
- **A bad call costs one entry.** When the database refuses a batch for its
  data (`DataError`, `IntegrityError`), the writer splits it in halves and
  tries again, down to single calls. Other errors (database down) drop the
  batch.
- **Anonymous floods cannot push out the writes.** Once the queue is half
  full, calls without a known caller (mostly 401s without a valid token) are
  dropped, with reason `full_anonymous`. The other half stays for calls of
  known callers.
- **Losses are visible, never errors for the user.** A full queue, a batch
  that cannot be written, or calls left at shutdown add to the counter
  `cairn.api_log.dropped` (attribute `reason`: `full`, `full_anonymous`,
  `error`, `shutdown`)
  and write the error log line `api log entries lost` (for a full queue at
  most once a minute). `cairn.api_log.written` counts the calls written.
- **Retention:** the schedule `cleanup_api_log` (kind
  `audit.cleanup_api_log`, daily at 03:30 UTC) deletes rows older than the
  `days` of its payload, 365 by default.
- **Reading:** `GET /audit/calls` (filters, newest first, paged), for the
  roles `admin` and `rssi` only; with sign-in off, for everyone, as every
  route. The web UI has an "API log" page for them.

## Consequences

- If a pod is killed (out of memory, `SIGKILL`), the calls of its last
  moments may be missing from the log. The CMDB history (change sets) is
  still complete: it is written in the transaction of the change.
- The log is not tamper-proof: a DBA can change it. A copy to an outside
  log store (SIEM) can be added later from the same queue or the table.
- One more query shape to keep fast: the table grows with the write traffic
  (a year of calls). It has indexes on time, on actor and on status; the
  list query holds only the filters given (`psycopg.sql`).
- Under a flood of 401s, some anonymous refused calls are not in the log;
  the counter says how many.
