# api-service Specification

## Purpose

The API service of Cairn: a stateless FastAPI process with health probes, configuration from the environment, and OpenTelemetry traces, metrics and logs for every call.

## Requirements

### Requirement: Environment-only configuration

The service SHALL read all configuration from environment variables and keep no state on local disk.

#### Scenario: AC1 configuration and no disk state

- **WHEN** the service starts and serves requests
- **THEN** settings come from `CAIRN_*` and `OTEL_*` variables, a missing `CAIRN_DATABASE_URL` is rejected, and no file is written

### Requirement: Liveness and readiness

`GET /healthz` SHALL answer 200 while the process is alive. `GET /readyz` SHALL answer 200 only if PostgreSQL answers, 503 otherwise, within one second.

#### Scenario: AC2 probes

- **WHEN** PostgreSQL is down or hangs
- **THEN** `/healthz` is 200 and `/readyz` is 503 in under a second

### Requirement: Observability

Every request SHALL emit an OpenTelemetry trace, request metrics and structured logs carrying the trace id, exported over OTLP to `OTEL_EXPORTER_OTLP_ENDPOINT`.

#### Scenario: AC3 trace, metrics and logs

- **WHEN** a request is served with an OTLP endpoint configured
- **THEN** a span, the `http.server.request.duration` metric and a log line with the same trace id are produced and posted to `/v1/traces`, `/v1/metrics` and `/v1/logs`

### Requirement: Safe idempotent migrations

The migrate command SHALL apply pending versioned SQL migrations once, safely when two copies start together, and do nothing on a second run.

#### Scenario: AC4 migrate

- **WHEN** two copies run at the same time, then again
- **THEN** each migration is applied exactly once and the later runs apply nothing

### Requirement: OpenAPI contract

The committed `openapi.json` SHALL match the one generated from the code, or the checks fail.

#### Scenario: AC5 contract drift

- **WHEN** the API changes without regenerating `openapi.json`
- **THEN** the test suite (and so `make check`) fails

### Requirement: Hardened image

The container image SHALL use an approved hardened base and run as a non-root user with a read-only root filesystem.

#### Scenario: AC6 image

- **WHEN** the image is built and run with `--read-only`
- **THEN** it starts and answers `/healthz` as a non-zero uid

### Requirement: Bearer tokens open the API

With `CAIRN_AUTH_MODE=oidc`, every endpoint except `/healthz`, `/readyz`, `/config` and the web UI files SHALL need
a bearer access token of the configured Keycloak realm, checked by the API itself with no call to Keycloak per
request. `GET /me` SHALL give the subject, preferred username, name, roles and auth mode of the caller.
The OpenAPI document SHALL list every such operation with the bearer scheme and a 401 answer, and each of them SHALL
answer 401 to a request without a token.

#### Scenario: AC1 valid token and /me

- **WHEN** a client calls `GET /me` with a valid token several times
- **THEN** it gets 200 with its subject, preferred username, name and Cairn roles (realm roles and client roles of
  Cairn's clients, other roles dropped), and the issuer is called only once for its keys

### Requirement: Token rules

The API SHALL refuse with 401 and `WWW-Authenticate: Bearer` a missing token, a token whose `alg` is not RS256
(`none` and `HS*` included), a bad signature, a wrong `iss`, an `aud` without the audience (unless `azp` is the
audience), an expired or not yet valid token (30 s leeway), a token without `sub`, a token whose `typ` is missing or not
`Bearer` (case ignored; Keycloak ID and refresh tokens), and a malformed one (JSON with duplicate keys or with `NaN`
or `Infinity` included). Keys under 2048 bits SHALL NOT be used. Tokens SHALL never be logged.

#### Scenario: AC2 refused tokens

- **WHEN** a client sends each of these tokens, or none
- **THEN** it gets 401 with a Bearer challenge, and the logs hold the reason but no token

### Requirement: Key rotation

The keys SHALL come from the `jwks_uri` of the issuer's discovery document, whose `issuer` must match; the
`jwks_uri` SHALL have the same scheme, host and port as the issuer. They SHALL be
cached and fetched again on an unknown key id, at most once every 30 seconds. When the issuer cannot be reached the
known keys stay in use; with no key at all the API SHALL answer 503.

#### Scenario: AC3 unknown key id

- **WHEN** Keycloak rotates its key, and then tokens with made-up key ids arrive
- **THEN** the token with the new key is accepted after one refresh, and the made-up ones are refused without new
  calls to the issuer until 30 seconds have passed

### Requirement: Roles

A read SHALL need one of Cairn's seven roles (`product-owner`, `operator`, `risk-manager`, `rssi`, `it-manager`,
`admin`, `importer`), else 403 (ADR 0007, ADR 0066). `GET /me` SHALL need no role, so the web UI can show
"no access". A write (any method but GET, HEAD, OPTIONS) SHALL need `admin`, `importer`, `product-owner` or `operator`, else 403. Machine clients SHALL get
roles the same way. The server span SHALL carry the subject as
`enduser.id` and no name or email.

#### Scenario: AC4 a reader cannot write

- **WHEN** a user with only `risk-manager`, `rssi` or `it-manager`, or no role, creates, changes or deletes a CI or a
  relationship, imports a CSV file, or runs or turns off a schedule; and a user with none of Cairn's roles reads
- **THEN** the API answers 403, except on `GET /me`, which answers 200 with no roles; a user with any one of the
  seven roles reads; and every operation of the OpenAPI document but `/config`, `/healthz` and `/readyz` has the
  bearer scheme and answers 401 without a token

### Requirement: Public client configuration and open mode

`GET /config` SHALL answer without a token with the auth mode, the issuer and the UI client id. With
`CAIRN_AUTH_MODE=open`, no token SHALL be needed and the API SHALL log a warning at start.

#### Scenario: AC5 /config and open mode

- **WHEN** a client calls `/config`, and when the app runs in `open` mode
- **THEN** `/config` gives the mode, issuer and client id, and in `open` mode `/me` answers without a token and a
  warning is logged

### Requirement: Explicit auth mode

The server entry point SHALL refuse to start unless `CAIRN_AUTH_MODE` is `oidc` or `open`; `oidc` SHALL need
`CAIRN_OIDC_ISSUER` (https, or http on loopback) and `CAIRN_OIDC_AUDIENCE`. The Helm chart SHALL have no default
mode, so an install that does not choose fails. The OpenShift deploy script SHALL choose `open` explicitly until
that environment has a Keycloak URL.

#### Scenario: AC6 configuration

- **WHEN** the server starts without `CAIRN_AUTH_MODE`, or with `oidc` and no issuer or audience
- **THEN** it exits with an error that names the variable; the chart has `auth.mode: ""` (required), issuer,
  audience and client id values, and the OpenShift deploy script passes `auth.mode=open`

### Requirement: Actor and origin of a change

A change set SHALL record the actor and, when signed in, the token's subject (`actor_subject`). With sign-in on, the
actor SHALL be the token's preferred username, else the client id for a machine (a token with a `client_id` claim
or a `service-account-` username), else the subject; never `azp` for a person, never `X-Actor`. A change set SHALL
record its `origin`: `ui` when the client sends `X-Cairn-Origin: ui`, `csv` for CSV imports, `api` otherwise; the
database SHALL also allow `sync` and `job` and refuse other values or none. Schedule changes and runs SHALL record
the signed-in actor.

#### Scenario: AC7 actor and origin recorded

- **WHEN** a signed-in user creates a CI from the UI, changes it through the API and imports a CSV file
- **THEN** the change sets hold the user, the subject and the origins `ui`, `api`, `csv`, the history shows them,
  and a jobs run or switch records the user; a person's token without a username records the subject, a machine's
  token without one records its client id

### Requirement: Contract

The OpenAPI document SHALL describe the bearer security scheme on every protected operation, with 401, 403 and 503
answers (401 and 503 only on `GET /me`), and the UI client SHALL be regenerated from it.

#### Scenario: AC8 contract

- **WHEN** the OpenAPI document is generated
- **THEN** it equals the committed `openapi.json`, which has the `bearer` scheme

### Requirement: Rights as data

The database SHALL hold rights as rows (role, class, action, allowed) for the actions `create`, `update`,
`delete`, `link` and `import`. A right on a class SHALL count for its subclasses; for one role the right on the
deepest class SHALL win; no right SHALL mean not allowed; a user SHALL be allowed when any of their roles is. The
read-only roles (`risk-manager`, `rssi`, `it-manager`) SHALL have no rights. The defaults SHALL be: `admin` every
action on every class; `importer` create, update, link and import on every class; `product-owner` every action on
the application side (`application`, `application_instance`, `business_service`, `api`, `component`,
`database_instance`, `database_schema`, `software`, `software_licence`, `container_image`, `ci_group`); `operator`
every action on the infrastructure side (`host`, `cluster`, `container_platform`, `namespace`, `network_device`,
`ip_address`, `subnet`, `storage_device`, `logical_volume`, `file_share`, `location`, `power_device`,
`end_user_device`, `ci_group`) and their subclasses (ADR 0066).

#### Scenario: AC1 defaults

- **WHEN** the migrations have run
- **THEN** `GET /rights` shows these defaults, the seven roles (writers are `admin`, `importer`, `product-owner`
  and `operator`), a product owner may delete an application but may not create or change a server, and an
  operator may create, change and delete a server but may not change an application

### Requirement: Checked in the database

With sign-in on, the API SHALL give the caller's roles to the database in the transaction of every write. Triggers
SHALL check every insert, update and delete of a CI (`create`, `update`, `delete`) and of a relationship (`link` on
the class of either end; a change of the ends needs it on the old and the new ends), and raise SQLSTATE `CMD03` with a
plain message when the roles do not allow it. Writes made by another trigger (deleting a CI deletes its relationships)
SHALL NOT be checked again. A transaction without roles (sign-in off, migrations, the worker) SHALL NOT be checked.

#### Scenario: AC2 per role, class and action

- **WHEN** a reader writes anything, an importer deletes a server, a product owner deletes a server, or a role
  with a "no" on `host` and a "yes" on `ci` changes a server
- **THEN** the database refuses with `CMD03`; an admin, a product owner deleting an application, and a transaction
  without roles succeed

### Requirement: 403 for refused writes

The API SHALL answer `CMD03` with 403 and the database's message. The CSV import SHALL report, per row, a class the
caller may not import, create or change (or link, for relationships), and write nothing then.

#### Scenario: AC3 refused write

- **WHEN** a product owner deletes a server through the API, or checks a CSV file with servers after an admin took
  away their import right
- **THEN** the API answers 403 "your roles do not allow deleting items of class Server", and the check lists
  "your roles do not allow importing items of class Server" for the row; an importer imports CIs and relationships

### Requirement: Changing the rights

`GET /rights` SHALL give the actions, roles, classes, stored rights and effective rights, to any role. `PUT /rights`
SHALL replace the stored rights, for administrators only (403 otherwise, checked in the database), refusing unknown
roles, classes or actions, duplicates and rights for read-only roles (422). Each changed right SHALL be kept with its
change set (actor, subject, time, reason) and shown by `GET /rights/history`, newest first. `GET /rights` SHALL give a
`version`; `PUT /rights` SHALL require it and answer 409, writing nothing, when the rights changed since. Two changes
at the same time SHALL run one after the other, so the stored rights never mix two lists.

#### Scenario: AC4 admin edits the matrix

- **WHEN** an importer or a product owner sends `PUT /rights`, then an admin gives the importer `delete` on
  `server`
- **THEN** the first get 403; after the admin's change the importer deletes a server but not a VM, and the history
  holds one change by the admin with the reason

#### Scenario: AC4b changes from an old version

- **WHEN** two admins read the rights and both save, one after the other or at the same time
- **THEN** the first change is saved and the second gets 409 (`CMD04` in the database) and writes nothing

### Requirement: The caller's rights

`GET /me/rights` SHALL give, for every class, the actions the caller's roles allow; with sign-in off, every action.

#### Scenario: AC5 my rights

- **WHEN** a product owner, a risk manager and a user with both `importer` and `product-owner` call it
- **THEN** the product owner may delete applications and not servers, the risk manager may do nothing, and the
  third may do every action on applications

#### Scenario: AC6 sign-in off

- **WHEN** sign-in is off
- **THEN** every write is allowed, `PUT /rights` works, and the existing tests pass unchanged

### Requirement: Log of write calls

The API SHALL keep one entry for every call of a known route that is a write (`POST`, `PUT`, `PATCH`, `DELETE`,
whatever its status). An entry SHALL hold the time, method, route template, path parameters, status, actor, Keycloak
subject, roles, origin (`ui` or `api`), client id (`azp`), a request id, the trace id, the duration, and the id of the
change set the call committed, if any. The request id SHALL also be the `request_id` of that change set. With sign-in
off the actor SHALL be the declared `X-Actor`. Calls to unknown paths SHALL NOT be logged, nor calls of a known path
with a method its route does not take (405). Control characters in stored texts SHALL be replaced by U+FFFD.

#### Scenario: AC1 a write is logged

- **WHEN** an admin creates a CI from the web UI and changes it through the API, and runs a job schedule
- **THEN** the log holds `POST /cis` 201 and `PATCH /cis/{ci_id}` 200 with the CI id as path parameter, the
  admin's username, subject, roles and client id, the origins `ui` and `api`, and the change set of each call;
  `POST /jobs/schedules/{name}/run` is logged without a change set, and a `DELETE` answered 404 without one

#### Scenario: AC1b wrong methods and control characters

- **WHEN** a caller sends `POST /ui/x`, `POST /healthz` or `POST /config` (405), and a write whose path parameter
  and `X-Actor` hold a NUL
- **THEN** the 405 calls leave no entry, and the write is logged with U+FFFD in place of the control characters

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
Once the queue is half full, calls without a known caller SHALL be dropped (reason `full_anonymous`). A batch the
database refuses for its data SHALL be split and tried again, so one bad call costs at most one entry. On a normal
stop the queued calls SHALL be written for up to 3 seconds (not when the database was never reached); the rest SHALL
be counted with reason `shutdown`.

#### Scenario: AC4 failure to log

- **WHEN** the table of the log cannot be written, or the queue is full
- **THEN** the write still answers 201 and is stored, and `cairn.api_log.dropped` counts the lost calls (reason
  `error` or `full`) with the log line `api log entries lost`

#### Scenario: AC4b bad rows, floods and stop

- **WHEN** a batch holds one call the database cannot store, anonymous calls come while the queue is half full,
  or the process stops with calls in the queue
- **THEN** only the bad call is lost (`error`), the anonymous calls are dropped (`full_anonymous`) while known
  callers are still queued, and the queued calls are written at stop, or counted as `shutdown` when time runs out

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

### Requirement: The caller is a person

`GET /me/person` SHALL give `person_id`, the active person whose Keycloak
subject is the caller's, read in one statement as the caller (read
isolation and tenancy apply), and null when there is none, with sign-in
off and for a machine client. Like every data route it SHALL need a role
(403 without one). A contact test of a search
SHALL take the value `me` for `party`: the caller's person and the active
teams they are in. It SHALL follow the read scope of the caller, and a
caller with no person SHALL get an empty answer, not an error. `members`
with `me` SHALL be refused (422). `GET /me` SHALL read no database and
SHALL not give `person_id`.

#### Scenario: AC1 the signed-in user is a person

- **WHEN** a user whose Keycloak subject is that of an active person calls
  `GET /me/person`
- **THEN** `person_id` is the id of that person; for a user that no
  person has, an inactive person, a machine client and with sign-in off,
  it is null; a user with no role gets 403

#### Scenario: AC2 `me` finds the items of the person and of their teams

- **WHEN** a person searches with `{"contact": "owner", "party": "me"}`
- **THEN** the answer has the items they own, or one of their teams owns,
  among the items they may read, and no item of another unit

#### Scenario: AC3 no person, no items

- **WHEN** a caller with no person, or sign-in off, searches with `me`
- **THEN** the answer is 200 with no item

#### Scenario: AC4 the search of "My items"

- **WHEN** two people search with `me` as owner, business owner,
  technical owner or support team (the query of the block "My items" of
  Home)
- **THEN** each gets the items they or their teams own or support, among
  the items they may read

#### Scenario: AC5 the sign-in never waits on the database

- **WHEN** a person calls `GET /me` and the database does not answer
- **THEN** the answer is 200 at once, with the token's facts only and no
  `person_id`; `GET /me/person` answers null without the database for a
  caller who cannot be a person (sign-in off, machine client),
  and 503 for a person

### Requirement: What needs the caller on their items

`GET /home/attention` and `GET /home/changes` SHALL each run one SQL
statement as the caller, so that row level security and tenancy apply.
The caller's items SHALL be the items where the caller's person or one
of their teams is the owner, the business owner, the technical owner or
the support team, among the items the caller may read. An item of
another unit SHALL never show, even when a team of the caller is its
contact. A caller with no person, and sign-in off, SHALL get an empty
answer with `person: false`, not an error.

#### Scenario: AC1 the owner sees the counts and the items that need them

- **WHEN** a person who owns items calls `GET /home/attention`
- **THEN** the answer gives the number of their items, of those with an
  open vulnerability, past end of support and with a data error, and the
  items with at least one reason (exploited or critical CVE with no
  decision in force, ended support, no owner, no support team or no
  criticality for an application or business service, data error), the
  most critical first, each reason with a detail and since when

#### Scenario: AC2 another unit's items never show

- **WHEN** a person of unit B is in a team that is a contact of items of
  unit A, and reads only unit B
- **THEN** neither read names, counts or leaks an item of unit A, and a
  person of unit A never sees an item, a CVE or a rule finding of unit B

#### Scenario: AC3 recent changes

- **WHEN** a person calls `GET /home/changes`
- **THEN** the newest versions of their items come first, with the
  actor, the origin, the reason and the labels of the fields changed,
  and a version written while the item was in an organization the
  caller cannot read is not given

#### Scenario: AC4 no person

- **WHEN** a signed-in user who is no person of Cairn, or anyone with
  sign-in off, calls either read
- **THEN** the answer is 200 with `person: false` and nothing in it

### Requirement: The "To do" counts of Data care

`GET /home/todo` SHALL give, in one statement read as the caller, the runs
that need a person (waiting for approval, held by the safety stop, and
failed while the newest run of their source), the records to review, the
records to link, the pairs of possible duplicates and the errors of the last
data quality run with the number of rules in error and the rule with the
most errors. Each count SHALL equal the number the page of today gives for
the same caller: `GET /sync-runs?needs_action=true`, `GET /sync-review`,
`GET /source-records?filter=to_link`, `GET /reports/duplicates` and
`GET /quality/summary`. The records to review and to link SHALL stop at
`bound` + 1 (`bound` is 1,000 and is in the answer), so the counts stay
cheap for a scoped caller on a source with many thousands of records.

#### Scenario: AC1 the counts equal the old pages

- **WHEN** a person of a unit calls `GET /home/todo`
- **THEN** each count equals the number of rows or the total that the
  matching list operation gives to the same person

#### Scenario: AC2 a unit sees only its own

- **WHEN** two units each have runs and records of their own sources
- **THEN** each unit counts only the runs and records of its own sources
  and the items it may read
- **AND** with sign-in off the counts hold every unit

#### Scenario: AC9 the counts stop at the bound

- **WHEN** a source has 300,000 records, 6,000 of them with no item, and
  5,000 runs
- **THEN** `to_review` and `to_link` are 1,001 and `bound` is 1,000
- **AND** the estimated cost of the statement, for a scoped caller, stays
  under `jit_above_cost`

### Requirement: The API log of one item

`GET /audit/calls?ci_id=` SHALL give only the calls whose address names this
item (`path_params.ci_id`), with the other filters, to the same readers as
the rest of the log (administrators and the RSSI). The address keeps the id
as it was typed, so the id SHALL be compared in lower case: a call on
`/cis/<ID IN UPPER CASE>` is found too. The statement SHALL use the index
`api_call_ci_idx` of migration 0076 (on `lower(path_params ->> 'ci_id')`).

#### Scenario: AC1 the calls on one item

- **WHEN** an administrator changes two items and a product owner is refused
  a delete of the first one
- **THEN** `GET /audit/calls?ci_id=<first>` gives the refused delete and the
  change of the first item only
- **AND** a product owner gets 403, and an id that is not a UUID gets 422

#### Scenario: AC1b an id typed in upper case

- **WHEN** a call names the item with its id in upper case
- **THEN** `GET /audit/calls?ci_id=<id>` gives that call too

### Requirement: The organization scope on the lists

The list operations that have the filter `organization` (`GET /cis`,
`GET /vulnerabilities` and its detail, exposed items, decisions and trend,
`GET /patches`, `GET /patches/items` and the data quality reads) SHALL take
`scope`, a list of organization ids. They SHALL then keep only the items of
these organizations, of the organizations under them, and of the shared
organizations (`shared_read`). With `organization` too, both SHALL hold.

#### Scenario: AC1 the scope narrows and keeps the shared items

- **WHEN** an overseer of two units calls `GET /cis?scope=<unit A>`
- **THEN** the items of unit A and of the shared organization are listed,
  and not those of unit B
- **AND** `GET /vulnerabilities?scope=<unit A>` lists only the
  vulnerabilities of these items

#### Scenario: AC2 the filter of a page narrows the scope

- **WHEN** the caller gives `organization=<unit B>&scope=<unit A>`
- **THEN** the list is empty

### Requirement: The scope only narrows

The scope SHALL only narrow what the caller may read: it SHALL be read as
the caller, and an id that names no organization the caller reads SHALL keep
nothing more than the shared items.

#### Scenario: AC3 a unit never widens its reads

- **WHEN** a person of unit A calls `GET /cis?scope=<unit B>`
- **THEN** only the shared items are listed

### Requirement: The item list with a scope stays cheap

The item list with a scope SHALL cost less than `jit_above_cost` on the
large seed.

#### Scenario: AC4 the list with a scope stays cheap

- **WHEN** the item list with a scope of two organizations runs on the
  large seed
- **THEN** its estimated cost stays under `jit_above_cost`, as the owner
  and as a scoped caller

### Requirement: The upgrade keeps rights set by hand

Migration 0078 SHALL set the new defaults only for a right (role, class, action) that has no row in the rights
history: a right an administrator changed by hand SHALL stay as it is. On a database in use (one with change sets)
the changes of the migration SHALL be in the rights history, in a change set of the actor `cairn-migrate` with its
reason; a new database SHALL get them without history (version 0).

#### Scenario: AC3 hand edits are kept

- **WHEN** an administrator took the right of product owners to change every class away and gave it back, and
  denied them the import of applications, and then migration 0078 runs
- **THEN** product owners still change servers and still may not import applications, but no longer create or link
  servers; the rights history holds the changes of `cairn-migrate`

### Requirement: Monitoring guide

The repository SHALL hold `docs/monitoring.md`, linked from `deploy/README.md`. It SHALL say how to send
telemetry to an OTLP collector, list every metric the code creates (name, type, unit, labels, meaning), and
suggest alerts, each with its metric (or, for a failure that no metric shows, the log message that the code writes),
a condition and what to do. A check SHALL fail when a metric of the code is not listed or has another type or unit
than the code, or when an alert names a metric or a log message that no code creates.

#### Scenario: AC1 A metric is not documented

- **WHEN** the code creates a metric that is not in the table of the guide
- **THEN** the check fails and says to add the metric to the table

#### Scenario: AC2 An alert names an unknown metric

- **WHEN** an alert of the guide names a metric that no code creates
- **THEN** the check fails and names the metric

### Requirement: Network policy of the chart

The Helm chart SHALL hold a NetworkPolicy that is off by default (`networkPolicy.enabled: false`). When on, it
SHALL select the pods of the API, the worker, the migration Job and the demo Job, and hold the ingress and
egress rules given in the values (DNS, PostgreSQL, OIDC, OTLP, SMTP, webhooks, sources). The rules of OTLP, SMTP
and webhooks SHALL open only when the feature is on. Only the API SHALL accept connections. A missing value that
the settings need SHALL stop the render with a message that names the value.

#### Scenario: AC3 Off by default

- **WHEN** the chart is installed with the default values
- **THEN** no NetworkPolicy is created

#### Scenario: AC4 Incomplete setting

- **WHEN** the policy is on and `email.host` is set but `networkPolicy.egress.smtp.to` is empty
- **THEN** the render fails and names `networkPolicy.egress.smtp.to`

### Requirement: Deploy with an existing Keycloak

The OpenShift deploy script SHALL use an existing Keycloak when `CAIRN_OIDC_ISSUER` is set: it SHALL deploy no
Keycloak and no Keycloak database, check that the discovery document names exactly that issuer, and pass the
issuer, the audience (`CAIRN_OIDC_AUDIENCE`, required), the web client (`CAIRN_OIDC_CLIENT_ID`) and the ConfigMap of
authorities (`CAIRN_OIDC_CA_CONFIGMAP`) to the chart. A missing or contradictory setting SHALL stop it with a message
that names the setting. The chart SHALL give the API pod the authorities of `auth.caBundle` as `SSL_CERT_FILE`, only
when set, and TLS SHALL always be checked.
Before any build, the script SHALL refuse a value outside a strict list of characters (and an issuer with a user name
or password), without repeating it, and SHALL pass the four values as Helm literals. It SHALL check the discovery
document before any build, pass the Route host when the apps domain is known and print the addresses to register, and
after the deploy send a token with an unknown key id, failing on 503 (keys not readable). It SHALL refuse to point a
release that runs on an existing Keycloak back at its own Keycloak, unless `CAIRN_OIDC_SWITCH_TO_OWN_KEYCLOAK=true`.
`CAIRN_OIDC_ISSUER` SHALL refuse a user name or a password in the API settings.

#### Scenario: AC1a unsafe value

- **WHEN** a value holds a comma or a space, or the issuer holds `@`
- **THEN** the script exits with an error that names the setting and not the value, before any deploy

#### Scenario: AC1b keys not readable

- **WHEN** the API answers 503 to the token with an unknown key id
- **THEN** the deploy fails and names the likely causes

#### Scenario: AC1c release switched back

- **WHEN** the deployed release has another issuer and the script would deploy its own Keycloak
- **THEN** the script exits with an error before any deploy

#### Scenario: AC1 contradictory settings

- **WHEN** the issuer is set without an audience, or with `CAIRN_SIGN_IN=off`, or an audience is set without an issuer
- **THEN** the script exits with an error that names the setting, before any deploy

#### Scenario: AC2 authorities for the issuer

- **WHEN** `auth.caBundle.configMap` is set
- **THEN** the API pod mounts it and has `SSL_CERT_FILE`; the worker does not; by default neither has it
