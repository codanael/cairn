# CMDB core

## ADDED Requirements

### Requirement: Failure impact with severity

Each CI in the answer of `GET /cis/{id}/impact` SHALL have a severity: `down` when no working provider is left,
`degraded` when a redundant provider still works. Providers of a CI through a relationship type are alternatives
(`any_of`) or all required (`all_required`) as the type says; a CI depending only on degraded CIs SHALL be at most
degraded. `also_failing` SHALL add CIs assumed failing at the same time.

#### Scenario: AC7 single server

- **WHEN** the server of an application with one instance fails
- **THEN** the instance, the application and the business service on it are `down`

#### Scenario: AC8 HA with one server down

- **WHEN** one of the two servers of an application with two instances fails
- **THEN** its instance is `down`, the application and the business service are `degraded`

#### Scenario: AC9 HA with all nodes down

- **WHEN** both servers fail (`also_failing`)
- **THEN** both instances, the application and the business service are `down`

#### Scenario: AC10 severity propagates

- **WHEN** an application is `degraded` and another CI depends only on it
- **THEN** that CI is `degraded`, and a CI that also loses an all-required provider is `down`

### Requirement: Containment carries impact upwards

An application instance failing SHALL impact the application that contains it and what depends on the application.

#### Scenario: AC11 instance fails

- **WHEN** `GET /cis/{instance}/impact` is called
- **THEN** the application and the business services depending on it are impacted, with `contains` in `via`

### Requirement: Impact visits each CI once

The impact walk SHALL be breadth first and visit each CI once, with its shortest path.

#### Scenario: AC12 dense mesh

- **WHEN** impact is computed on 150 hosts all connected to each other
- **THEN** every CI appears once and the query takes under 200 ms

### Requirement: Deleting a CI deletes its relationships

Deleting a CI SHALL soft-delete its active relationships in the same change set, with history.

#### Scenario: AC13 cascade

- **WHEN** a CI is deleted
- **THEN** its active relationships are soft-deleted in the same change set and appear in the history

### Requirement: Connection pool

The API SHALL use one PostgreSQL connection pool per process, sized by `CAIRN_DB_POOL_MIN` and
`CAIRN_DB_POOL_MAX`, closed on shutdown.

#### Scenario: AC14 bounded connections

- **WHEN** 30 requests run at once with a pool of at most 2
- **THEN** PostgreSQL sees at most 2 connections from the API, and the pool is closed after shutdown

### Requirement: ltree deployment note

Migration 0002 and the README SHALL say that `create extension ltree` needs the CREATE privilege on the database,
or that the DBA creates the extension beforehand.

#### Scenario: AC15 documented

- **WHEN** an operator reads migration 0002 or the README
- **THEN** the CREATE privilege on the database, or the pre-created extension, is explained
