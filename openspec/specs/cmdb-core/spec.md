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

### Requirement: Declare an application

The system SHALL create an application, a business service that depends on it, and one application instance per
environment (contained in the application) from a name, an owner, a business criticality from 1 to 4 and at
least one unique environment name. The database SHALL refuse a criticality outside 1 to 4.

#### Scenario: AC1 declare an application

- **WHEN** a product owner submits an application with name, owner, criticality 2 and environments prod and test
- **THEN** the application, the business service and two instances exist and are linked
- **AND** a criticality of 0 or 5, no environment or a repeated one gives 422 and stores nothing

### Requirement: Attach an instance to servers

The system SHALL link an application instance to existing servers with `runs_on` and SHALL reject the whole
request with 422 when a server is unknown, deleted or not a host.

#### Scenario: AC2 attach servers

- **WHEN** a product owner attaches an instance to two existing servers
- **THEN** two `runs_on` relationships exist
- **AND** a request that contains an unknown server gives 422 and creates no link

### Requirement: Record SBOM components

The system SHALL accept a CycloneDX 1.5 or 1.6 JSON document for an application instance and record each
component that has a package URL as one software CI (per purl) with its purl and version, linked to the instance.
Anything else (invalid JSON, another format or version) SHALL give 422. Up to 5,000 components SHALL be
recorded in under 10 seconds.

#### Scenario: AC3 upload an SBOM

- **WHEN** a product owner uploads an SBOM with two components
- **THEN** two software CIs with purl and version are linked to the instance
- **AND** a non-CycloneDX or invalid JSON body gives 422

### Requirement: SBOM upload is idempotent and keeps history

The system SHALL change nothing when the same SBOM is uploaded again and SHALL end the link to a component that
a new SBOM no longer lists, keeping it in history.

#### Scenario: AC4 re-upload and dropped component

- **WHEN** the same SBOM is uploaded twice
- **THEN** no CI or relationship version is written the second time
- **WHEN** a new SBOM drops a component
- **THEN** its link is ended and its deleted version stays in the relationship history

### Requirement: Read an application

The system SHALL return an application with its owner, criticality, environments, and for each environment its
instance, servers and components.

#### Scenario: AC5 get an application

- **WHEN** `GET /applications/{id}` is called for a declared application
- **THEN** the response lists each environment with its instance, servers and software components
- **AND** an unknown id or a CI that is not an application gives 404
