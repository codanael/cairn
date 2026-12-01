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
