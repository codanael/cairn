# ADR 0002: Tech stack

- Status: accepted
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

**We always target the latest stable version** of the language, the
database and every dependency, and Renovate keeps us there
([ADR 0004](0004-dependency-policy.md)).

| Layer | Choice |
|---|---|
| Database | PostgreSQL 18, see [ADR 0001](0001-postgresql-core.md) |
| Backend | Python 3.14 and FastAPI, as a modular monolith ([ADR 0003](0003-modular-monolith-sql-first.md)) |
| Data access | Hand-written, optimized SQL through psycopg 3; heavy queries live in the database (views, functions, stored procedures). No ORM in the query path |
| Validation | Pydantic v2 models at the API boundary |
| Migrations | Plain, versioned SQL migration files |
| Background jobs | Imports and reconciliation run as worker processes of the same codebase; a PostgreSQL-backed queue first, no extra broker |
| API contract | REST over HTTP/JSON, described by OpenAPI 3.1. The spec is the contract: it is committed, checked in CI against the code, and breaking changes are reviewed |
| Frontend | Angular (latest major), with a TypeScript client generated from the OpenAPI spec |
| Packaging | OCI images built from internal mirrors of the base images |
| Deployment | OpenShift with a Helm chart, against an external PostgreSQL (not run by Cairn's chart). A Podman Compose file for development |
| Runtime model | Stateless: no local state, sessions or files in the pods; all state in PostgreSQL. API and workers scale horizontally behind a load balancer; migrations run as a one-off job before rollout |
| Observability | OpenTelemetry logs, traces and metrics for every request, job and SQL call, exported over OTLP to an on-prem collector |
| Typing | Fully typed Python: `mypy --strict` (or an equivalent strict checker), enforced in `make check` and CI. No untyped definitions, no unchecked `Any` |
| Quality gates | `ruff` (lint and format), strict type checking, `pytest` against a real PostgreSQL, SQL tests for database functions, OpenAPI diff, Angular lint and tests, dependency CVE and licence scans; all inside `make check` |

Alternatives considered for the backend:

- **Java with Quarkus 4.** Strong OpenShift integration and agent tooling
  (Dev MCP, Agent MCP), but 4.0 was days old and not an LTS, and entity
  mapping fits a metamodel-as-data design poorly.
- **Java with Spring Boot.** In-house and strongly typed, but heavier, with
  the same mapping mismatch.
- **TypeScript with NestJS.** One language end to end, but no backend
  experience in-house.

Python was chosen because it is already used in-house, has the strongest
libraries for our sources (pyVmomi, ldap3, python-oracledb, the Kubernetes
client, HTTP APIs), is where coding agents perform best, and matches the
factory's check image.

## Consequences

- Type safety comes from tools, not the compiler, so the strict type check
  is a hard gate from the first commit.
- Performance-critical logic (impact analysis, reconciliation, search,
  reporting) is SQL, tested in the database.
- The project needs its own check image (Python 3.14, Node.js for Angular,
  PostgreSQL 18 for tests), set through `FACTORY_DOCKERFILE`.
- Upgrades are continuous and small rather than rare and large.
- Statelessness rules out in-process caches that must be consistent, local
  file storage and sticky sessions; background jobs must be safe when
  several workers run at once (PostgreSQL `SKIP LOCKED` queue).
