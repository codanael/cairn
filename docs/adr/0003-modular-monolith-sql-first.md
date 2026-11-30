# ADR 0003: Modular monolith, SQL first

- Status: accepted
- Date: 2026-11-30

## Context

Cairn is a small team's product with a few thousand assets to manage.
Microservices would add network hops, distributed transactions and
deployment overhead we do not need. But domains such as discovery imports,
reconciliation and vulnerability matching may one day need to scale or ship
on their own. Most of Cairn's heavy work (graph walks, reconciliation,
history, search) is set-based and runs best inside PostgreSQL.

## Decision

**One deployable, split into modules with hard boundaries.**

- Each domain is a Python package under one `cairn` package (for example
  `catalog` for the metamodel, `ci` for configuration items and
  relationships, `recon` for identification and reconciliation, `sources`
  for connectors, `vuln` for software inventory and CVEs, `history`).
- A module exposes a small public interface (`<module>/api.py`: functions
  and typed models). Other modules import only that interface, never its
  internals. An import-linter contract in `make check` enforces it.
- Each module owns its tables, in its own PostgreSQL schema. Other modules
  read them only through the owning module's interface or through views it
  publishes. No cross-module foreign keys except to the shared CI
  supertable.
- Modules talk in-process through their interfaces, and asynchronously
  through domain events written to an outbox table. The same events can
  later travel over a broker if a module moves out.

**SQL first for heavy queries.**

- Big queries have no Python code path: Python validates input, calls one
  optimized SQL statement, view, function or stored procedure, and returns
  the rows. No loading rows into Python to filter, join or aggregate them.
- Database code lives in versioned migration files, is reviewed like any
  other code, and has its own tests run against a real PostgreSQL 18.
- Every heavy query's plan is checked (`EXPLAIN`) on realistic seed data
  when it is introduced.

## Consequences

- A module can move to its own service by putting a network API in front
  of its interface and its event outbox, without rewriting its callers.
- Business logic is split between Python and SQL; the rule for where it
  goes is: set-based and data-heavy in SQL, orchestration and integration in
  Python.
- Database skills matter as much as Python skills to work on Cairn.
