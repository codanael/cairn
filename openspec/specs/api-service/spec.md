# api-service Specification

## Purpose

TBD - created by archiving change intent-7-stateless-api-service-skeleton. Update Purpose after archive.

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
