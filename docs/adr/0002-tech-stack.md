# ADR 0002: Tech stack

- Status: proposed (backend language awaits the owner's choice)
- Date: 2026-11-30

## Context

Cairn runs on-prem and is built mostly by coding agents, with the owner
reviewing. The stack must be one our teams already run, so they can operate
and fix it without the agents: in-house we run Java, Angular and Python
applications, PostgreSQL, RHEL and OpenShift. PHP and MySQL are ruled out.
The CMDB needs many connectors (vCenter, Hyper-V, OpenShift, AD/LDAP,
Tanium, Qualys, Jira Assets, SQL Server, Oracle), so the backend's library
ecosystem matters more than raw speed at a few thousand assets.

## Decision

| Layer | Choice |
|---|---|
| Database | PostgreSQL 17, see [ADR 0001](0001-postgresql-core.md) |
| Backend | **Python 3.13, FastAPI, SQLAlchemy Core with psycopg 3, Alembic migrations, Pydantic v2** (proposed) |
| Background jobs | Imports and reconciliation as worker processes; a PostgreSQL-backed queue first, no extra broker |
| API | REST over HTTP/JSON, described by OpenAPI 3.1 generated from the code |
| Frontend | Angular (current LTS), with a TypeScript client generated from the OpenAPI spec |
| Packaging | OCI images built on internal mirrors of the base images |
| Deployment | OpenShift with a Helm chart; a Podman Compose file for a single VM and for development |
| Observability | OpenTelemetry SDKs for traces, metrics and logs, exported over OTLP to an on-prem collector |
| Quality gates | `ruff` (lint and format), `mypy --strict`, `pytest` with a real PostgreSQL, Angular ESLint and tests, all inside `make check` |

Alternatives considered for the backend:

- **Java 21 with Spring Boot, jOOQ and Flyway.** In-house and strongly typed,
  but heavier, and JPA fits a JSONB metamodel poorly.
- **TypeScript with NestJS and Kysely.** One language end to end, but no
  backend experience in-house.

Python is proposed because it is already used in-house, has the strongest
libraries for our sources (pyVmomi, ldap3, python-oracledb, pyodbc, the
Kubernetes client, HTTP APIs), is where coding agents perform best, and
matches the factory's check image.

## Consequences

- Type safety comes from tools, not the compiler: `mypy --strict` and ruff
  are mandatory gates from the first commit.
- SQL stays close to the data model (SQLAlchemy Core, not a heavy ORM), since
  much of the logic lives in PostgreSQL (triggers, recursive queries).
- The project needs its own check image (Python, Node.js for Angular,
  PostgreSQL for tests), set through `FACTORY_DOCKERFILE`.
- Once the owner confirms, this ADR moves to accepted. If they pick another
  backend, this ADR is rewritten before any code lands.
