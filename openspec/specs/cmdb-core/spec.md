# cmdb-core Specification

## Purpose

TBD - created by archiving change intent-8-metamodel-configuration-items-and-relati. Update Purpose after archive.

## Requirements

### Requirement: Metamodel and CI storage

Migrations SHALL create the metamodel (classes with inheritance, attribute definitions, lifecycle states, relationship types and rules), the CI supertable with JSONB attributes and the typed relationship table.

#### Scenario: AC1 schema exists

- **WHEN** migrations run on an empty database
- **THEN** the tables `ci_class`, `attr_def`, `lifecycle_state`, `rel_type`, `rel_rule`, `ci`, `ci_rel`, `change_set`, `ci_history`, `ci_rel_history` exist in schema `cmdb` and `ci.attrs` is JSONB

### Requirement: Attribute validation

A CI created or updated with an attribute its class (or an ancestor) does not define, or with a value of the wrong type, SHALL be rejected with 422. Abstract classes cannot be instantiated.

#### Scenario: AC2 unknown attribute

- **WHEN** `POST /cis` carries an attribute the class does not define
- **THEN** the answer is 422 and nothing is stored

#### Scenario: AC2 wrong type

- **WHEN** `POST /cis` or `PATCH /cis/{id}` carries a string for an `int` attribute
- **THEN** the answer is 422

### Requirement: Relationship rules

A relationship SHALL be accepted only if a `rel_rule` allows its type between the classes of source and target (subclasses inherit rules); otherwise the answer is 422.

#### Scenario: AC3 forbidden pair

- **WHEN** `POST /relationships` links two classes no rule allows
- **THEN** the answer is 422

### Requirement: Impact analysis

`GET /cis/{id}/impact` SHALL return every CI impacted if this one fails, with depth and path, computed by one SQL query that terminates on cycles. It SHALL take under 200 ms on 10,000 CIs and 50,000 relationships.

#### Scenario: AC4 impact with depth, path and a cycle

- **WHEN** a database CI is depended on by an application that is depended on by a service, and a cycle exists
- **THEN** the answer lists application at depth 1 and service at depth 2 with their paths, each CI once

#### Scenario: AC4 performance

- **WHEN** impact is computed on 10,000 CIs and 50,000 relationships
- **THEN** it takes under 200 ms and the plan is one recursive statement

### Requirement: History

Every change to a CI or relationship SHALL record a version with a diff and a change set (actor, reason). `GET /cis/{id}/history` SHALL list the versions.

#### Scenario: AC5 history

- **WHEN** a CI is created, then updated with actor and reason
- **THEN** history lists two versions, the second with a diff and the change set actor and reason; relationship changes write `ci_rel_history`

### Requirement: Seed data

The seed migration SHALL create the base classes (server, virtual machine, database instance, application, application instance, business service, software) and relationship types (runs on, depends on, contains, connected to).

#### Scenario: AC6 seed

- **WHEN** migrations run
- **THEN** those classes and relationship types exist, with rules, and CIs of them can be created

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

### Requirement: Datacenters and clusters are data

The system SHALL provide a `datacenter` class and the cluster classes `vmware_cluster` (attribute
`ha_enabled`), `redhat_cluster`, `windows_cluster` and `openshift_workload` (attribute `replicas`) as seed
data. Hosts SHALL link to a datacenter with `located_in` and to clusters with `member_of`.

#### Scenario: AC1 datacenter and host link

- **WHEN** migrations have run
- **THEN** a server or virtual machine can be `located_in` a datacenter, and other classes cannot

#### Scenario: AC2 cluster classes

- **WHEN** migrations have run
- **THEN** the four cluster classes exist with their attributes and hosts and VMs can be `member_of` them

### Requirement: HA mode of an application instance

The system SHALL let an application instance (and a database instance) carry an `ha_mode`: `none`,
`active_active`, `active_passive`, `vm_restart`, `cluster` or `container_replicas`.

#### Scenario: AC3 set the HA mode

- **WHEN** a product owner sets `ha_mode` on an application instance
- **THEN** one of the six values is accepted and any other value is rejected with 422

### Requirement: Single points of failure report

`GET /reports/single-points-of-failure` SHALL list applications and business services that stop when one
host, cluster node or datacenter fails alone, with that CI and the path to it, computed in SQL.

#### Scenario: AC4 report

- **WHEN** the report is requested
- **THEN** an application on one server is listed with the server and its datacenter, and an application
  on two hosts in two datacenters is not

### Requirement: Impact outcome from stored HA data

`GET /cis/{id}/impact` SHALL give each impacted application, instance or business service an `outcome`
(`stops`, `keeps_working` or `unknown`) and a `reason`, using only stored HA data.

#### Scenario: AC5 host or datacenter fails

- **WHEN** a host or a datacenter is impacted
- **THEN** applications with VMware HA, replicas, cluster nodes or hosts in another datacenter keep working
  and the others stop

### Requirement: Missing HA data is unknown

The system SHALL report an item as `unknown`, never as safe, when the HA data needed to decide is missing.

#### Scenario: AC6 missing data

- **WHEN** the HA mode, the replicas, the VMware `ha_enabled` flag or the placement is not stored
- **THEN** the outcome is `unknown`, in impact and in the report

### Requirement: Failing a cluster

The impact evaluation SHALL treat a failed cluster as losing all its member hosts. The single points of failure
report SHALL also list application and database instances with no live host or cluster as `unknown`.

#### Scenario: Review failed cluster

- **WHEN** a cluster CI fails
- **THEN** the instances running on it are `stops` or `keeps_working` from their HA data, not `unknown`

#### Scenario: Review deleted host

- **WHEN** the only host of an instance is deleted
- **THEN** the report lists the instance as `unknown`

### Requirement: List CIs

`GET /cis` SHALL return a page of CIs that are not deleted, sorted by name, with the total count. Query parameters:
`q` (case-insensitive part of the name), `class` (a class and all its subclasses), `limit` (default 50, max 200) and
`offset` (default 0). The query SHALL be one SQL statement that uses an index for the name search.

#### Scenario: AC1 page, search and class filter

- **WHEN** `GET /cis?q=bill&class=application&limit=2` is called
- **THEN** the answer holds at most 2 matching items sorted by name, and the total of all matches

#### Scenario: AC1 limits

- **WHEN** `limit` is above 200 or `offset` is negative
- **THEN** the answer is 422

### Requirement: Relationships of a CI

`GET /cis/{id}/relationships` SHALL return the relationships of the CI in both directions, not deleted, each with its
type, its direction and the other CI as a `CIRef`.

#### Scenario: AC2 both directions

- **WHEN** a CI is the source of one relationship and the target of another
- **THEN** the answer holds one `outgoing` and one `incoming` entry, each with the other CI

### Requirement: List classes

`GET /classes` SHALL return the classes of the metamodel with code, label and parent.

#### Scenario: AC3 classes

- **WHEN** `GET /classes` is called
- **THEN** every class is listed, parents before children

### Requirement: Demo data

`python -m cairn.demo` SHALL load a small fictional estate of about 30 CIs named `demo-...` over 2 datacenters, with
relationships. Running it again SHALL create no duplicates. The Helm chart SHALL run it after the migrations only when
`demoData.enabled` is true (default false).

#### Scenario: AC13 idempotent load

- **WHEN** the demo job runs twice
- **THEN** the second run creates no CI and no relationship

### Requirement: Metamodel for edit forms

`GET /classes/{code}/attributes` SHALL list the attributes a CI of the class may have, inherited ones included, with
label, type, allowed values and whether they are required. `GET /classes/{code}/relationship-rules` SHALL list the
relationships a CI of the class may have, in both directions, read from its side. `GET /lifecycle-states` SHALL list
the lifecycle states in order. An unknown class SHALL be 404.

#### Scenario: AC21 attributes and rules of a class

- **WHEN** a client asks for the attributes and the relationship rules of `server`
- **THEN** the attributes of `host` are included, and the rules on `host` are listed in both directions

### Requirement: Edits do not overwrite each other

`PATCH /cis/{id}` SHALL accept the `row_version` the client read. If the CI changed since, it SHALL answer 409 and
change nothing.

#### Scenario: AC22 stale edit

- **WHEN** a client sends an old `row_version`
- **THEN** the API answers 409 and the CI keeps its current values

### Requirement: Symmetric relationships are stored once

A live symmetric relationship (such as `connected_to`) SHALL NOT be stored again in the other direction.

#### Scenario: AC23 reverse edge

- **WHEN** A is connected to B and a client links B to A with the same type
- **THEN** the API answers 422

### Requirement: Change headers in any language

`X-Actor`, `X-Change-Reason` and `X-Change-Ticket` MAY be percent-encoded UTF-8; the API SHALL store the decoded
text.

#### Scenario: AC24 encoded name

- **WHEN** a client sends `X-Actor: %C5%81ukasz`
- **THEN** the change set records `Łukasz`

### Requirement: CSV import

`POST /imports/cis` SHALL read a CSV file (UTF-8; comma, semicolon or tab) with the columns `class`, `name`, an
optional `lifecycle` and one column per attribute code. A row SHALL update the live CI of its class with its name
(case ignored) or create one; an empty cell SHALL change nothing. `POST /imports/relationships` SHALL read the columns
`source_class`, `source_name`, `rel_type`, `target_class`, `target_name`, where a class may group others, and SHALL
leave a live relationship unchanged. Without `apply`, nothing SHALL be written. With `apply`, all rows SHALL be
written in one change set, or none when any row has an error (422). Every row SHALL be reported with its line, what
it does and what is wrong with it. Matching by class and name is temporary, until reconciliation exists.

#### Scenario: AC25 check

- **WHEN** a client sends a file without `apply`
- **THEN** each row says whether it creates, updates, changes nothing or has an error, and nothing is written

#### Scenario: AC26 all or nothing

- **WHEN** a client sends a file with `apply` and one row has an error
- **THEN** the API answers 422 with every row's problems, and nothing is written

#### Scenario: AC27 same file twice

- **WHEN** the same file is imported twice
- **THEN** the second import changes nothing and writes no new version

#### Scenario: AC28 volume

- **WHEN** a file of 5,000 CIs is imported
- **THEN** it is checked and written in under 10 seconds
