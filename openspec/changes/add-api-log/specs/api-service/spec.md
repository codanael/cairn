# Delta for api-service

## ADDED Requirements

### Requirement: Log of write calls

The API SHALL keep one entry for every call of a known route that is a write (`POST`, `PUT`, `PATCH`, `DELETE`,
whatever its status). An entry SHALL hold the time, method, route template, path parameters, status, actor, Keycloak
subject, roles, origin (`ui` or `api`), client id (`azp`), a request id, the trace id, the duration, and the id of the
change set the call committed, if any. The request id SHALL also be the `request_id` of that change set. With sign-in
off the actor SHALL be the declared `X-Actor`. Calls to unknown paths SHALL NOT be logged.

#### Scenario: AC1 a write is logged

- **WHEN** an admin creates a CI from the web UI and changes it through the API, and runs a job schedule
- **THEN** the log holds `POST /cis` 201 and `PATCH /cis/{ci_id}` 200 with the CI id as path parameter, the
  admin's username, subject, roles and client id, the origins `ui` and `api`, and the change set of each call;
  `POST /jobs/schedules/{name}/run` is logged without a change set, and a `DELETE` answered 404 without one

### Requirement: Log of refused calls

The API SHALL also keep an entry for every call answered 401 or 403, reads included. A call without a valid token
SHALL have no actor. Successful reads SHALL NOT be logged.

#### Scenario: AC2 refused calls are logged, reads are not

- **WHEN** a risk manager tries to create a CI, a user without a role lists CIs, a product owner deletes a server
  (refused by the rights in the database), and calls come without a token or with a bad one
- **THEN** each is logged with its status (403 or 401) and its actor when known; reads by the RSSI that succeed
  leave no entry

### Requirement: No secrets or bodies in the log

The log SHALL NOT hold the request body, the token, other headers or the query string.

#### Scenario: AC3 nothing secret

- **WHEN** an importer imports a CSV file and creates a CI with a marker text in the body
- **THEN** no entry holds the marker, the token or the query string, and the table has no column for them

### Requirement: The log never fails a request

The log SHALL be written after the response, outside the transaction of the request. A call that cannot be queued
(full queue, `CAIRN_API_LOG_BUFFER`, default 10000) or written SHALL be dropped, counted by the metric
`cairn.api_log.dropped` with its reason, and reported by an error log line; the request SHALL keep its answer.

#### Scenario: AC4 failure to log

- **WHEN** the table of the log cannot be written, or the queue is full
- **THEN** the write still answers 201 and is stored, and `cairn.api_log.dropped` counts the lost calls (reason
  `error` or `full`) with the log line `api log entries lost`

### Requirement: Retention

A daily job (schedule `cleanup_api_log`, kind `audit.cleanup_api_log`) SHALL delete the entries older than the
`days` of its payload, 365 by default.

#### Scenario: AC5 old entries are deleted

- **WHEN** the job runs with entries 400, 366, 364 and 1 days old
- **THEN** the first two are deleted and the job's result says `{"deleted": 2}`; with `days` 2 only the newest stays

### Requirement: Reading the log

`GET /audit/calls` SHALL give the entries newest first, filtered by actor, statuses (repeatable), route template and
a time range (`from` included, `to` excluded, with a time zone), paged with `limit` and `offset`, and say whether
older entries match (`more`). Only `admin` and `rssi` SHALL read it (403 for the other roles); with sign-in off,
everyone.

#### Scenario: AC6 access and filters

- **WHEN** each role reads the log, and an admin filters by actor, by 401 and 403, by route, by time and by page
- **THEN** admin and RSSI get 200, the other roles 403 (also logged), and each filter returns only matching entries
