# Cairn

An on-premises CMDB: the configuration items of our estate, how they depend
on each other, who owns them and what software they run, reconciled from the
tools we already have. Built to answer one question fast when a new CVE
drops: which business services are at risk, and what do we fix first?

- [Vision and scope](docs/vision.md)
- [Data model principles](docs/data-model.md)
- [Decision records](docs/adr/): PostgreSQL core, tech stack, modular monolith with SQL first, dependency policy,
  background jobs, bearer token checks
- [Dependencies](docs/dependencies.md)
- [Operating Cairn](docs/operations.md): install with an external PostgreSQL, every setting, upgrade, backup, retention
- [Deploy](deploy/README.md) and [monitoring](docs/monitoring.md)
- [Rules for agents](AGENTS.md) and the [constitution](CONSTITUTION.md)

`make check` runs every check (lint, types, tests) in the check image, the
same as CI. `make check-native` runs them with the tools of your machine.
It needs PostgreSQL 18, `vcsim` and Helm 4 too: without `helm`, the chart
tests fail.

## Database

Cairn needs PostgreSQL 18 and an empty database. `python -m cairn.migrate` creates the schema from the versioned
migrations. The first migration runs `create extension ltree` (class inheritance), which needs the
CREATE privilege on the database for the migration role (`ltree` is a trusted extension, no superuser needed).
Migration 0006 does the same with `pg_trgm` (search of CIs by name, also a trusted extension). On an external
PostgreSQL where the role lacks this privilege, the DBA runs `create extension ltree; create extension pg_trgm;` in
the Cairn database beforehand: the migrations then skip them. If not, the migration Job fails and Helm keeps the
previous release.

The API keeps one connection pool per process, sized by `CAIRN_DB_POOL_MIN` (default 1) and `CAIRN_DB_POOL_MAX`
(default 10); the sum over all replicas must stay under the PostgreSQL `max_connections`.

Every write call and every refused call (401, 403) is kept in the log of API calls (schema `audit`, page "API log"
for administrators and the RSSI). It is written after the response; `CAIRN_API_LOG_BUFFER` (default 10000) calls
can wait in memory, more are dropped and counted (`cairn.api_log.dropped`). The schedule `cleanup_api_log` deletes
entries older than 365 days. Details: [ADR 0014](docs/adr/0014-log-of-api-calls.md).

## Sign-in

The API server needs `CAIRN_AUTH_MODE`. With `oidc` it checks Keycloak bearer tokens and needs
`CAIRN_OIDC_ISSUER` (the realm URL) and `CAIRN_OIDC_AUDIENCE` (the client id tokens must name);
`CAIRN_OIDC_CLIENT_ID` is the web UI's client, by default the audience. With `open` nobody signs in and the API logs a
warning at start: only for tests, local development or a demo. Reading needs one of Cairn's seven roles; changes need
the role `admin`, `importer`, `product-owner` or `operator`. `GET /me` shows who you are and needs no role. Details:
[ADR 0011](docs/adr/0011-bearer-token-checks.md).

## Background jobs

`python -m cairn.jobs.worker` runs background jobs and schedules (same image, another command; see
[ADR 0010](docs/adr/0010-job-queue-in-postgresql.md)). Each worker uses up to 4 connections. The Jobs page of the
web UI lists the schedules and the recent jobs.

## Impact, dependencies and printing

The page of an item has two views: Impact (what stops or is degraded if it fails) and Depends on (what it needs to
work), each as a list and as a graph (`GET /cis/{id}/impact`, `/dependencies` and `/graph`). Items of other
organizations are counted, never named ([ADR 0022](docs/adr/0022-graph-of-impact-and-dependencies.md)). The Print
button prints the page without its controls, with the open view (list and graph). To get a PDF file, choose "Save as
PDF" (or "Microsoft Print to PDF") as the printer in the browser's print dialog; the graph stays a vector drawing.

## Status

Phase 7 (collaboration and notifications) is in progress. In place today: the API, the data model, a web UI to find,
create and edit items and their relationships, CSV import, reconciliation of sources, vulnerability feeds and matching,
reports, background jobs with schedules, notes, files and ticket links on items, events, signed webhooks, email and
in-app notifications, monitoring through OpenTelemetry, a Helm chart with a network policy, and the
[operator guide](docs/operations.md). The next steps are listed in [docs/roadmap-state.md](docs/roadmap-state.md).
