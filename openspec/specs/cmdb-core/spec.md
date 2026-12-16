# cmdb-core Specification

## Purpose

The core of the CMDB: the metamodel as data, configuration items in one supertable, typed relationships, history, rights, tenancy, and the search, filter, export and bulk changes on top of them.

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

### Requirement: Large seed for plan checks

`python -m cairn.demo --large` SHALL load, after the small demo estate, a fictional estate of about 5,000 CIs named
`demo-big-...` over 2 datacenters, with relationships between them: servers, virtual machines, VMware, Red Hat and
Windows clusters, OpenShift workloads, database instances, applications, application instances, business services and
software. It SHALL be one SQL file, built with set-based statements and no random values, so every load gives the same
CIs, attributes and relationships. No migration SHALL load it.

#### Scenario: AC1 size and shape

- **WHEN** the large seed is loaded into a fresh database
- **THEN** it holds between 5,000 and 6,000 `demo-big-` CIs of every class listed above and at least 12,000
  relationships of the types `located_in`, `member_of`, `runs_on`, `depends_on` and `contains`
- **AND** every server and VM is in a datacenter, every VM runs on a server and every application has an instance
- **AND** instances use every HA mode, and some have no HA mode

#### Scenario: AC2 deterministic

- **WHEN** the large seed is loaded into two fresh databases
- **THEN** both hold the same CI names, attributes and relationships

#### Scenario: AC3 idempotent

- **WHEN** `python -m cairn.demo --large` runs a second time
- **THEN** it creates no CI and no relationship

#### Scenario: AC4 never in production by accident

- **WHEN** the migrations run, or `python -m cairn.demo` runs without `--large`
- **THEN** the large seed is not loaded
- **AND** like the small demo estate, it is refused on a database that holds CIs that are not demo data

#### Scenario: AC5 heavy queries stay within a time limit

- **WHEN** the large seed is loaded
- **THEN** the impact of one host runs in less than 1 second, the impact of a datacenter in less than 15 seconds and
  the single points of failure report in less than 60 seconds

### Requirement: Every CI belongs to one organization

Every CI SHALL have exactly one owner organization (`org_id`), an active organization of the party tree. A CI
written without an owner SHALL get the default organization; when none is set, an active root organization named
"IT department" SHALL become the default, created when it does not exist. The database SHALL refuse an unknown
owner, a team or a person as owner, and an inactive organization, when a CI is created, moved or restored, and SHALL
refuse to remove the owner. The reference SHALL be checked through functions the two modules publish, with no
foreign key across modules (ADR 0003). Existing CIs SHALL get the default organization when the migration runs.

#### Scenario: AC1 default organization

- **WHEN** a CI is created through the API or in SQL without an organization, on a database with no organization
- **THEN** it belongs to a new root organization "IT department", created once and written in the party history;
  a product owner creating the first CI also gets it; an existing active root "IT department" is reused; CIs that
  existed before the migration belong to it, without a new version

#### Scenario: AC2 an active organization is required

- **WHEN** a CI is created or moved with an unknown id, a team, or an inactive organization, or its owner is set to
  null in SQL
- **THEN** the API answers 422 with a plain message ("unknown organization", "the organization is inactive") and the
  database raises CMD01

### Requirement: History of the owner

A change of owner SHALL be a new version of the CI, with `org_id` in its snapshot and diff and the change set of the
request. `GET /cis/{id}/history` SHALL name the organizations whose ids are in a diff (`refs`).

#### Scenario: AC3 a move

- **WHEN** a CI moves from Sales to Retail with a reason
- **THEN** the history has a version with diff `org_id: [Sales, Retail]`, both names in `refs`, and the reason

### Requirement: Organizations that own CIs stay

An organization that owns live CIs, or that is the default owner, SHALL NOT be deactivated; an organization that
owns any CI, deleted ones included, or is the default SHALL NOT be deleted.

#### Scenario: AC4 deactivation refused

- **WHEN** an admin deactivates an organization that owns a CI, then after moving the CI away; and deactivates the
  default organization
- **THEN** the first and the last are refused with 422 and a plain message; the second works

### Requirement: CSV import with an organization

The CI import SHALL take an optional `organization` column: the name of an active organization, or its path from
the root separated by `/` (spaces and case ignored). An empty cell SHALL keep the owner of an existing CI and give a
new one the default organization. An unknown name and a name that several active organizations share SHALL be row
errors; the message for an ambiguous name SHALL list the paths of the matching organizations, with their names as
written. A row that only moves a CI SHALL be an update. Files without the column SHALL work as before. `organization`
SHALL be refused as the code of an attribute (a check on `cmdb.attr_def`); a database that already has such an
attribute SHALL not take the migration, with a message that says why.

#### Scenario: AC5 CSV

- **WHEN** a file names organizations by name, by path, not at all, by an ambiguous name and by an unknown name
- **THEN** the first three rows are created in the right organizations; the last two are errors that say why

#### Scenario: AC10 an ambiguous name lists the paths

- **WHEN** a row names "shop" and two active organizations are "Group/Retail/Shop" and "Holding Nord/SHOP"
- **THEN** the row error is `2 active organizations are named "shop": give its path from the root:
  "Group/Retail/Shop" or "Holding Nord/SHOP"`

#### Scenario: AC11 writers at the same time

- **WHEN** two first CIs without an organization are written at the same time; or an organization is deactivated
  while a CI is added to it, in either order; or a deleted CI of an inactive organization is restored
- **THEN** both CIs get the same default organization (one organization, one setting); the deactivation and the new
  CI never both succeed (the loser gets CMD01); the restore is refused with CMD01

### Requirement: List by organization

`GET /cis` SHALL give each CI's `organization_id` and `organization_name`, and SHALL filter by `organization`, with
its sub-organizations at any depth when `include_sub_organizations` is true. An unknown organization SHALL be 422.

#### Scenario: AC6 filter

- **WHEN** CIs belong to Group, Retail (under Group) and Shops (under Retail)
- **THEN** `organization=Retail` gives the Retail CI only; with `include_sub_organizations=true` the Retail and Shops
  CIs; an unknown organization is 422

### Requirement: Demo data with tenants

The demo data SHALL spread its CIs over business units (Demo Commerce, Demo Energy, Demo Finance, Demo Health) and
the IT department (Demo IT, whose Demo Infrastructure owns the shared infrastructure, marked `shared_read`), and make
Demo IT the default organization. The large seed SHALL do the same.

#### Scenario: AC7 demo

- **WHEN** the demo data is loaded
- **THEN** its CIs belong to Demo Commerce, Demo Finance, Demo Health and Demo Infrastructure, and Demo IT is the
  default organization

### Requirement: Write scope by organization

A grant SHALL give a person, a team or a machine client (its Keycloak subject) the level `read`, `write` or
`overseer` on an organization and every organization under it; `overseer` SHALL give the same access as `write`.
A signed-in caller SHALL be the active person whose Keycloak subject is the token's `sub`, with the grants of that
person, of the active teams they are in, and of the subject itself. When the check is on, a caller with roles SHALL
create, change, delete or restore only CIs of organizations their write grants cover, and SHALL move a CI only between
two such organizations; the `admin` role SHALL write everywhere. A refused write SHALL raise CMD03 (403) with a message
that names no organization. The rights per class SHALL still apply. Sign-in off and callers without roles (the
worker, migrations, the demo loader) SHALL NOT be checked. When the check is off, every caller SHALL write as before.

#### Scenario: AC1 a unit changes only its own items

- **WHEN** a product owner with a write grant on Retail changes, moves or deletes a CI of Health, moves a CI of
  Retail to Health, or creates a CI in IT
- **THEN** each write is refused with 403 and "you have no write access to the organization of this item" (or "...
  you chose", "... of the new item"); changing and deleting their Retail CI works

#### Scenario: AC1 the owner of a new item

- **WHEN** a caller with one write grant creates a CI without an organization; an overseer of two organizations does
  the same; a caller without a grant does the same
- **THEN** the first CI belongs to the organization of the grant; the second is refused with 422 ("choose the
  organization"), then works with an organization; the third is refused with 403

#### Scenario: AC8 a grant under another grant

- **WHEN** a caller with a write grant on Retail and an overseer grant on Shop (under Retail) creates a CI without an
  organization
- **THEN** the CI belongs to Retail: a grant covered by another of the caller's write grants is not a second choice

#### Scenario: AC9 restore and relationship import outside the scope

- **WHEN** a writer of Retail restores a deleted CI of Health, or applies a relationship CSV with a row between
  Retail and Health
- **THEN** the restore is refused with CMD03; the import is not applied (422) and the row is an error

#### Scenario: AC2 overseers, subtrees, teams, machines and administrators

- **WHEN** an overseer of Retail and Health, a writer of Retail on a CI of Shop (under Retail), a member of a team
  with a grant, a machine client with a grant on the root, and an administrator without a grant write
- **THEN** each write inside the scope works, a team member removed from the team is refused, a machine client
  without a grant is refused

### Requirement: Links across organizations

A relationship SHALL need write access to the organization of one end and read access to the other, for a new
relationship, a change of its ends (old and new ends) and a delete. Read access SHALL be any grant, or an organization
marked `shared_read`. Relationships deleted with their CI SHALL NOT be checked again.

#### Scenario: AC3 shared infrastructure

- **WHEN** a writer of Retail links a Retail application to a database of the shared IT department, then to an
  application of Health, and a writer of Health deletes the first link
- **THEN** the first works; the second and the third are refused with 403

### Requirement: CSV import inside the write scope

The CI import SHALL report, as row errors, a new or changed item outside the caller's write scope (old and new
organization of a move) and a new item without an organization when the caller has several write grants; a new item
without an organization SHALL get the caller's only write grant. The relationship import SHALL report links outside the
scope as row errors.

#### Scenario: AC4 CSV

- **WHEN** a writer of Retail checks a file that changes a Retail item, creates an item without an organization,
  changes a Health item, creates an item in Health and moves a Shop item to Health
- **THEN** the first two rows are fine (the new item goes to Retail) and the last three are errors that say why

### Requirement: Grants are data with history

Grants SHALL be stored in the database, one per grantee and organization, for active people and teams on active
organizations. Only an administrator SHALL change grants and the switch (CMD03 otherwise, also in SQL). Every change
SHALL be kept with its change set. `GET /grants/history` SHALL give the changes of grants and of the switch, newest
first, with who and why.

#### Scenario: AC5 history of grants

- **WHEN** a product owner tries to give a grant; an administrator gives one with a reason, gives it again, changes
  its level, changes it with an old `row_version`, removes it and turns the check on
- **THEN** the product owner gets 403, the second grant 409, the stale change 409; the history lists the switch, the
  removal, the change and the new grant, with the actor and the reason

### Requirement: The check is a switch

The check SHALL be off after the migration and SHALL be turned on and off by an administrator (`PUT /write-scope`).
Roles set without a resolved scope SHALL be refused every write while it is on. `GET /me/organizations` SHALL give
whether it is on, whether the caller writes everywhere, the owner of a new item without a choice, and each active
organization the caller may read or write with the highest level.

#### Scenario: AC6 nothing changes for others

- **WHEN** the check is on and a client writes with sign-in off, or in SQL without roles; then the check is off and a
  product owner without grants writes
- **THEN** every write works, and a new CI without an organization gets the default organization

### Requirement: Read isolation by organization

When read isolation is on, a signed-in caller without the `admin` role SHALL see only the CIs of the organizations
their grants cover (any level, each with its subtree) and of the organizations marked `shared_read`; a relationship
only when both of its ends are visible; a CI version only when the caller may see the organization that owned the CI
when the version was written (versions written before migration 0014: the current owner); a relationship version
only when the caller may see the owners of both ends when the version was written (versions written before migration
0016: the owners at the migration). The database SHALL enforce
it with row level security, for every endpoint. An item the caller may not see SHALL answer as an id that does not
exist (404, or 422 "unknown" for a reference). Administrators, sign-in off and trusted callers (worker, migrations,
demo loader) SHALL see everything. The switch SHALL be off after the migration, SHALL need the check of writes, and
only an administrator SHALL change it.

#### Scenario: AC1 the leak suite

- **WHEN** a product owner of unit A calls every GET operation of the OpenAPI document, with the ids of unit B where
  an operation takes an id, and with queries that name unit B
- **THEN** no name or id of unit B, of its people, teams, grants or relationships, or of the parent organization,
  appears in any answer, and the items of unit B answer 404

#### Scenario: AC2 writes to hidden items

- **WHEN** the same caller changes or deletes a CI or a relationship of unit B, links a CI to a CI of unit B, or moves
  or creates a CI in unit B
- **THEN** the answers are the same as for ids that do not exist (404, "the source or the target CI does not exist",
  "unknown organization"), and nothing changes

#### Scenario: AC3 overseers, administrators, callers without grants and open mode

- **WHEN** an overseer of A and B, an administrator, a caller without grants and a caller with sign-in off list CIs
- **THEN** the overseer sees A and B, the administrator and sign-in off see everything, the caller without grants
  sees the shared organizations only

#### Scenario: AC4 fail closed

- **WHEN** a transaction switches to the role `cairn_scoped` without a scope, or with a forged "every organization"
- **THEN** it sees no row of any table with a policy; `cairn_scoped` is not a superuser, has no BYPASSRLS, cannot log
  in and owns nothing; every view runs with the rights of the caller; every SECURITY DEFINER function is on the
  reviewed list and has a fixed search_path; every table `cairn_scoped` may read has a policy or holds no data of an
  organization

#### Scenario: AC9 history after a move

- **WHEN** a CI of unit B with a relationship to a shared server is moved to unit A, and a product owner of unit A
  reads its history
- **THEN** the relationship versions written while the CI belonged to unit B are not listed, and a relationship
  written after the move is

### Requirement: Masked impact and reports

Impact and the single points of failure SHALL walk the full graph and SHALL show only what the caller may see: the
impacted CIs of other organizations as a count (`hidden`), their ids in a path as null, a single point of failure of
another organization without its name (`single_point_of_failure_hidden`), and "an item of another organization"
instead of a hidden name in a reason, once.

#### Scenario: AC6 impact from the shared infrastructure

- **WHEN** a product owner of unit A asks the impact of a shared server that hosts items of A and B
- **THEN** the items of A are listed, `hidden` counts the items of B, an item of A reached through an item of B has
  null in its path, and the administrator sees every item with no hidden count

### Requirement: Grants and CSV import do not tell what is hidden

`PATCH` and `DELETE /grants/{id}` SHALL answer 403 to a signed-in non-administrator before any lookup. For a scoped
caller, the CSV import SHALL resolve only the organizations the caller may see, an organization whose parent is
hidden starting a path, and SHALL match a CI by class, name and organization (the organization of the row, or else
the organizations the caller may write).

#### Scenario: AC5 grants

- **WHEN** a non-administrator changes or deletes a grant of unit B, or a grant id that does not exist
- **THEN** both answer 403

#### Scenario: AC7 CSV import (Grants and CSV import do not tell what is hidden)

- **WHEN** a product owner of unit A imports rows that name the organization of unit B (by name or path), a name of
  unit B without an organization, and a relationship to a CI of unit B
- **THEN** the organization is "unknown organization", as a name that does not exist; the CI name of unit B is a new
  item of A; the relationship row gets the same message as a name that does not exist

#### Scenario: AC10 CSV import of the own and the shared organization

- **WHEN** a product owner of unit A imports rows that name "Alpha Retail" (their organization, under a hidden
  parent) and "IT Shared"
- **THEN** both organizations are found; the row of unit A is created, the row of the shared organization fails on
  the write scope; "Omega Group/Alpha Retail" is "unknown organization"

### Requirement: Plan check

The CI list and the search as a scoped caller SHALL compute the scope once per statement and stay fast on the large
seed.

#### Scenario: AC8 the large seed

- **WHEN** a scoped caller of Demo Finance lists CIs and searches by name on the large seed
- **THEN** the plan computes the policy once (an InitPlan), the total is the number of CIs of their organizations, and
  each statement takes less than 2 seconds

### Requirement: Business criticality

A CI SHALL have an optional business criticality: critical, high, medium or low. It SHALL be read, written, removed
(null) and kept in the history like the other fields, and the list SHALL filter on it. `criticality` SHALL be refused
as the code of an attribute.

#### Scenario: AC1 set, filter and remove

- **WHEN** an importer creates an application with criticality high, lists the CIs with criticality high or critical,
  and then sets it to null
- **THEN** the list contains it, the CI reads null after the change, and its history has both versions

### Requirement: Effective criticality

The effective criticality of a CI SHALL be the highest criticality among the CI and the CIs its failure impacts, with
the CI it comes from (the nearest, then by name). Only the CIs the caller may read SHALL count, and the answer SHALL
give the number of impacted CIs the caller may not read (`hidden_impacted`), as the impact does, so that a caller knows
the value may be too low.

#### Scenario: AC2 a server under a critical service

- **WHEN** a server runs an application that a critical business service depends on
- **THEN** the effective criticality of the server is critical, from that service

#### Scenario: AC3 a service of another unit

- **WHEN** a server of unit A also runs an application of unit B whose service is critical, and a product owner of
  unit A reads its effective criticality
- **THEN** it counts only the items of unit A and of shared organizations, names no item of unit B, and says that
  one impacted item is not counted (`hidden_impacted` is 1); an administrator gets critical and 0

### Requirement: Criticality in the CSV import

The CSV import SHALL take an optional `criticality` column; an empty value SHALL keep no criticality, and any other
value than the four levels SHALL be refused with the line number.

#### Scenario: AC4 a bad level

- **WHEN** a file has a row with criticality `urgent`
- **THEN** the import is refused, says which line and lists the four levels

### Requirement: Plan check (contacts criticality)

The effective criticality and the owned items SHALL be checked with `EXPLAIN` on the large seed, as a trusted caller
and as a scoped caller (role `cairn_scoped`).

#### Scenario: AC5 large seed (Plan check (contacts criticality))

- **WHEN** the effective criticality of a data centre and of a server, and the owned items of a person, are read on
  the large seed
- **THEN** each answer comes in less than one second

### Requirement: Location classes

The metamodel SHALL have an abstract class `location` with the concrete classes `site`, `building`, `floor`, `room`
and `datacenter` under it, as data. A site SHALL have optional address, postal code, city, country, latitude and
longitude attributes; a building and a datacenter the address attributes; a floor a level.

#### Scenario: AC1 classes and attributes (Location classes)

- **WHEN** a client reads the classes and the attributes of `site`
- **THEN** `datacenter` has the parent `location`, `location` is abstract, and a site has the address and GPS
  attributes; a CI of class `location` is refused (422)

### Requirement: Places nest with located_in

A room SHALL be located in a floor, a building or a datacenter, a floor in a building, a building in a site, a
datacenter in a site or a building, and a host in any place. A CI SHALL be in one place at most. Other pairs SHALL be
refused (422).

#### Scenario: AC2 rules (Places nest with located_in)

- **WHEN** a client places a server in a room, then in a second place, and a site in a room
- **THEN** the first link is created, and the two others are refused

### Requirement: Impact of a place

A place that fails SHALL impact the places and CIs located in it, at every level, and the HA outcome of the
applications SHALL take the hosts lost through every level into account.

#### Scenario: AC3 a site fails

- **WHEN** a site fails, with a building, a room in it and a server in the room that runs an instance with HA mode
  `none` and one half of an `active_active` instance (the other half in another site)
- **THEN** the impact lists the building, the room, the server (depth 3) and both instances; the first stops, the
  second keeps working; with both sites failing it stops

### Requirement: Location tree and location path

`GET /locations/tree` SHALL list every place depth first, places by name under the place they are located in, with
the class, the lifecycle, the depth, the number of places and of other CIs directly in it. A CI read SHALL give its
`location_path`, the places it is in from the outermost to the one it is located in directly. Both SHALL follow read
isolation: a place of an organization the caller may not read is left out, a place under it is a root, and a path
stops below it.

#### Scenario: AC4 tree and path

- **WHEN** a site holds two buildings, one with a room that holds a server and a VM
- **THEN** the tree lists the site, its buildings by name and the room under its building with 2 items, and the server
  reads the path site, building, room

#### Scenario: AC5 read isolation

- **WHEN** a product owner of unit A reads the tree, where the shared site and building hold a room of unit B, and a
  shared room is in a building of unit B
- **THEN** no place or item of unit B is in the answer, the shared room is a root, and the counts leave out the items
  of unit B; an administrator sees everything

### Requirement: Typed attributes

The metamodel SHALL offer the attribute types `url` (http or https only),
`email`, `phone` (international format, `+` and 7 to 15 digits), `duration`
(ISO 8601) and `markdown` (text of at most 20,000 characters). A value that does not fit its type SHALL
be refused (422), through the API and the CSV import, with a message that
names the expected format.

#### Scenario: AC1 each new type

- **WHEN** a client stores valid and invalid values of each new type, such
  as `javascript:alert(1)` as a URL
- **THEN** the valid ones are stored and the invalid ones refused

### Requirement: Only administrators change the metamodel

Administrators SHALL add and change classes, attributes, relationship types
and relationship rules through the API. Other roles SHALL be refused (403),
also on a direct SQL write with their roles. Every role SHALL read the
metamodel (`GET /metamodel`).

#### Scenario: AC2 roles

- **WHEN** a product owner, an importer and an RSSI try to add a class, and
  an administrator does
- **THEN** the first three are refused with 403, the administrator gets 201,
  and every role reads the new class

### Requirement: Changes keep the items valid

Codes and the parent of a class SHALL be final. A class with live items
SHALL NOT become abstract. A class with items SHALL NOT be deleted; it SHALL
be deprecated instead, after which it takes no new items while its items
stay. A type change SHALL be refused while a live value does not fit it. An
attribute SHALL become required only when every live item has a value, or
with a value that fills the others. The codes `class`, `name`, `lifecycle`,
`organization` and `criticality` SHALL be refused for attributes. A rule
SHALL NOT be deleted, nor its maximum lowered, while live relationships need
it.

#### Scenario: AC3 rules of change

- **WHEN** an administrator makes a class with items abstract, deletes it,
  changes a text attribute with a free text value to `url`, makes an
  attribute required that items lack, and deletes a rule in use
- **THEN** each change is refused with 422 and a reason; deprecating the
  class, fixing the value, giving a value to fill and adding a wider rule
  first make them work

### Requirement: History of the metamodel

Every change of a class, an attribute, a relationship type or a rule SHALL
be kept with its change set (who, why, ticket), newest first in
`GET /metamodel/history`, and SHALL move the version of `GET /metamodel`.

#### Scenario: AC4 history

- **WHEN** an administrator adds a class, an attribute and a rule, and
  changes them
- **THEN** the history lists each change with the fields before and after
  and who made it, and the version is the id of the latest change

### Requirement: A new class works without code

A class added through the API SHALL be usable at once for items through the
API and the CSV import, and SHALL be in the rights matrix with the rights of
the classes above it.

#### Scenario: AC5 end to end

- **WHEN** an administrator adds a class under `application` with typed
  attributes
- **THEN** items of it are created through the API and the CSV import, a
  wrong value is named in the CSV check, and the rights matrix lists it

### Requirement: Built-in relationship types and rules stay

The relationship types and rules that come with Cairn SHALL keep what code
reads: their symmetry and containment SHALL NOT change, a built-in
`located_in` rule SHALL NOT get a higher maximum or none, and a built-in
rule SHALL NOT be deleted (422). The CSV import of a scoped caller SHALL
still match an item only in the organization of the row.

#### Scenario: AC8 built-in

- **WHEN** an administrator makes `runs_on` symmetric or `contains` not a
  containment, removes the maximum of the `located_in` rule from a room to a
  building, or deletes the rule `runs_on` from software to a host
- **THEN** each change is refused with 422, while the same changes on a
  type or rule added through the API work

### Requirement: Changes at the same time

A metamodel change that counts items or relationships SHALL lock them
first, so an item written at the same time is counted or sees the new rule.

#### Scenario: AC9 a required attribute and a new item at the same time

- **WHEN** an item without a value is being written while an administrator
  makes the attribute required
- **THEN** the change waits for the item and is then refused

### Requirement: Lookup lists

Administrators SHALL add lists of values and their values (code, label,
active, sort order). An attribute of type `lookup` SHALL take its values
from one list: a code that is not in the list SHALL be refused (422),
through the API and the CSV import, which also takes the label. A value
SHALL NOT be deleted; an inactive value SHALL stay valid on the items that
have it. A list that an attribute uses SHALL NOT be deleted.

#### Scenario: AC1 a lookup attribute

- **WHEN** an administrator adds a list and a `lookup` attribute that uses
  it, an item stores a code of the list and another item a code that is
  not in it, and the value is made inactive
- **THEN** the first item is saved, the second is refused with 422, and the
  first item can still be saved after the value became inactive

### Requirement: Product models of items

Manufacturers and product models (kind, end of sale, end of support, end of
extended support) SHALL be data. An item SHALL point to at most one
product model and one operating system model. A model SHALL be refused
(422) when its kind does not fit the rules of the class of the item. The
end of support of an item SHALL be the earliest of its two models, with a
status `ended`, `ending_soon` (within 180 days), `supported` or `unknown`,
and the CI list SHALL filter on the status and on a model.

#### Scenario: AC2 models and status

- **WHEN** a server gets a hardware model whose support ended and an OS
  model, and a virtual machine gets a hardware model as its operating
  system
- **THEN** the server shows both models with the status `ended`, the list
  filtered on `ended` holds it, and the virtual machine is refused with 422

### Requirement: Models in the CSV import

The CSV import SHALL read a `product_model` column and an `os` column as
`manufacturer/model[/version]` (case and spaces not counted), and SHALL
report a row whose model is unknown or does not fit the class.

#### Scenario: AC3 CSV columns

- **WHEN** a file names a known model, an unknown model and a model of the
  wrong kind
- **THEN** the first row is imported with its model and the two others
  are reported with a reason

### Requirement: Rights on lists and models

Every role SHALL read lists, manufacturers, models and rules, also under
read isolation. Only administrators SHALL change lists and rules;
administrators and importers SHALL change manufacturers and models. Other
roles SHALL be refused (403). The end-of-support report SHALL list only
the items of the caller's read scope.

#### Scenario: AC4 roles and scope

- **WHEN** an importer, a product owner and an RSSI change a list, a model
  and a rule, and read the report under read isolation
- **THEN** only the importer changes the model, and each caller sees in
  the report only the items it may read

### Requirement: End-of-support report

`GET /reports/end-of-support` SHALL list the items past or near their end
of support within a window, earliest first, without retired and disposed
items, in one statement that stays fast on the large seed.

#### Scenario: AC5 report on the large seed

- **WHEN** the report and the list filter run on the large seed
- **THEN** each answers in less than the time limit of the test, with more
  than 100 items

### Requirement: Dependency analysis

The dependencies of a CI SHALL be every CI whose failure impacts it: each
relationship followed against the direction impact flows for its type and
class pair. Each CI SHALL be listed once, at its shortest depth, with its path
and the relationship types crossed; cycles SHALL end; `max_depth` (1 to 50)
SHALL limit the walk. Deleted and non-operational CIs SHALL be skipped, as in
the impact walk. For operational CIs, B SHALL be in the dependencies of A
exactly when A is in the impact of B, at the same depth.

#### Scenario: AC1 direction per relationship type

- **WHEN** a service depends on an application that contains an instance that
  runs on a VM on a server in a datacenter, and the server is a member of a
  cluster
- **THEN** the dependencies of the service are the application, the instance,
  the VM, the server and the datacenter, nearest first, and not the cluster;
  the cluster depends on the server

#### Scenario: AC2 cycles and depth

- **WHEN** A depends on B, B on C and C on A
- **THEN** the dependencies of A are B (depth 1) and C (depth 2), once each;
  with `max_depth=1` only B

#### Scenario: AC3 a rule without impact flow

- **WHEN** a relationship rule says impact does not flow (`none`)
- **THEN** the relationship gives no dependency and no edge in the graph

### Requirement: Graph of impact and dependencies

`GET /cis/{id}/graph` SHALL give the CI and the CIs of its impact, of its
dependencies, or both, as nodes (with the depth on each side) and edges
("impact flows from `from` to `to`"), the nearest first, at most `max_nodes`
nodes (2 to 500), with `total` and `truncated`. Edges SHALL only join nodes of
the answer.

#### Scenario: AC4 bounded

- **WHEN** a server runs 12 VMs and the graph of its impact is asked with
  `max_nodes=5`
- **THEN** the answer has the server and the first 4 VMs by name,
  `total` 13 and `truncated` true

### Requirement: Dependencies and graph under read isolation

Both SHALL walk the full graph and SHALL show a CI of an organization the
caller may not read only as a count (`hidden`), a null id in a path, or a
graph node without id, name or class. The graph SHALL keep such a node only
when it lies on the path of a readable node it keeps; every other hidden CI
is only counted. A hidden CI SHALL answer 404.

#### Scenario: AC5 a unit's application depends on another unit

- **WHEN** an application of unit A depends on an application of unit B,
  which runs on a shared server, and a product owner of unit A asks for its
  dependencies and for the impact graph of the server
- **THEN** the shared server is listed at depth 3 with null ids in between,
  `hidden` is 2, the graph has two nodes without name, and no name of unit B
  is in any answer

#### Scenario: AC5b a hidden item with nothing readable behind it

- **WHEN** a VM of unit B also runs on the shared server, and a product
  owner of unit A asks for the impact graph of the server
- **THEN** the VM is not a node of the graph, and `hidden` counts it

#### Scenario: AC6 plan check

- **WHEN** the dependencies of an application and the graph of a datacenter
  are read on the large seed
- **THEN** each answers in less than 5 seconds, and its plan is kept

### Requirement: Identifiers of an item

An item SHALL have any number of identifiers, each with a kind, a value, a normalized value and an optional source.
The kinds SHALL be data (`cmdb.identifier_kind`), each with a normalization: `upper`, `lower`, `fqdn`, `mac` or
`exact`. A value SHALL be trimmed, at most 500 characters and not empty; a value the kind cannot normalize SHALL be
refused with CMD01 (422). An item SHALL NOT have the same normalized value of a kind twice (CMD05, 409). Writing an
identifier SHALL need the right to update the item's class and write access to its organization (CMD03, 403), and a
change set; each change SHALL be a version in the history of the item. A change of identifiers SHALL give the item a
new `row_version` (once per request), so `PATCH /cis/{id}` with an older `row_version` is refused with 409.

#### Scenario: AC1 normalization and history

- **WHEN** a caller creates a server with the serial number ` cz-123 `, the host name `Web01.Example.COM.` and the
  MAC address `00-50-56-AB-CD-EF`, then changes the list with `PATCH /cis/{id}` and removes one identifier
- **THEN** the normalized values are `CZ-123`, `web01.example.com` and `00:50:56:ab:cd:ef`, the MAC address keeps the
  value as given and its source; an invalid MAC address, an unknown kind and a host name with a space are refused
  with 422 and nothing is written; the same serial number twice on the item is refused with 409; the history of the
  item has the added, changed and removed versions with the label of the kind

#### Scenario: AC11 no lost update of identifiers

- **WHEN** a client reads an item, someone adds or removes an identifier of it, and the client sends its full list of
  identifiers with the `row_version` it read
- **THEN** the client gets 409; with the current `row_version` the list is written, and the answer gives the new
  `row_version`; a request that changes the item and its identifiers raises it once

#### Scenario: AC2 rights by the database

- **WHEN** a caller whose role may not update the class adds an identifier in SQL, a write without a change set does
  the same, and a product owner adds a rule
- **THEN** the first and the third are refused with CMD03, the second with CMD01

### Requirement: Uniqueness rules

An administrator SHALL add and remove rules: on a class and its subclasses, on an identifier kind or an attribute
(`name` for the name of the item), with the scope `global` or `organization`. Under a rule, no two live items SHALL
have the same value (same normalized identifier, or same attribute value without case and outer spaces; a MAC
address normalized as the `mac` kind, a number without trailing zeros), across all organizations or within each one.
Retired items SHALL keep their values. The database SHALL enforce it without a race, also against a rule added or
deleted at the same time. A refused value SHALL raise CMD05
(409) with a message that names the holder only when the caller may read it. A rule SHALL NOT be added while live
items share a value (CMD01, 422, naming up to 3 values). Each change of a rule SHALL be recorded.

#### Scenario: AC3 rules per class and scope

- **WHEN** an administrator adds a global rule on the serial number of hosts, a per-organization rule on the name of
  servers and a rule on the FQDN attribute of hosts, then items take, change, move and give back values
- **THEN** a virtual machine cannot take the serial number of a server ("Serial number "SN-1" is already used by the
  item "srv-1"") and nothing of the statement is written, an application can; a server can take the name of a server
  of another organization but not of its own, also when it moves there; case and outer spaces do not count; a
  deleted item frees its values; the same rule twice is refused with 409; removing the rule allows the value again
  and is in the history of the rules

#### Scenario: AC4 no race

- **WHEN** two transactions give the same serial number to two servers at the same time
- **THEN** one commits and the other is refused with CMD05

#### Scenario: AC12 races with rules and moves

- **WHEN** a rule is added while an item takes a value another item holds; a rule is deleted while an item of its
  class is written; an item moves into an organization while a new item there takes its name; a retired item holds
  a value; the holder of a name moves to another organization
- **THEN** the rule, or the later write, is refused (CMD01 or CMD05); the write after the delete goes through; the
  new item is refused; the retired item keeps its value; the name is free in the first organization

#### Scenario: AC5 rule refused while values are shared

- **WHEN** an administrator adds a rule on a value two live items share, and a user without the admin role adds a
  rule
- **THEN** the first is refused with 422 naming the value and the two items; the second with 403

#### Scenario: AC6 read isolation (Uniqueness rules)

- **WHEN** a caller of one organization gives an item a value that an item of another organization holds under a
  global rule, and reads the identifiers, the history and the duplicates
- **THEN** the message says "another item" and names nothing of the other organization; the caller reads only the
  identifiers, versions and pairs of items they may read

### Requirement: Identifiers in the CSV import

The CSV import of items SHALL read `identifier:<kind>` columns. In a dry run it SHALL report, per row, an unknown
kind, a value that is not valid, a value (identifier, name or attribute) the file gives to several items under a
rule, and a value an item the caller may read holds already under a rule; a new item without an organization is
checked in the default organization. Applied identifiers SHALL have the source `csv`.

#### Scenario: AC7 CSV import (Identifiers in the CSV import)

- **WHEN** a file gives serial numbers and host names to new and existing items, one of them twice
- **THEN** the dry run lists the errors by line; once fixed, the import adds the identifiers with the source `csv`

#### Scenario: AC13 CSV rules on names and attributes

- **WHEN** a dry run has a new item without an organization whose name another item of the default organization
  has, a name given twice and an attribute value an item holds, under rules on names and attributes
- **THEN** each of those rows has its error; MAC addresses and numbers written in two ways count as the same value

### Requirement: Duplicates report

`GET /reports/duplicates` SHALL list pairs of live items the caller may read that share a normalized identifier, or
that are of the same class, have the same digits in their name and the same or a very similar name (trigram
similarity of at least 0.8), with the reasons, optionally for one class and its subclasses, a page at a time. Items
that share an identifier, or the same name, SHALL be paired with the oldest of them. The cost SHALL stay near linear
in the number of items, also for a class of many names without digits.

#### Scenario: AC8 duplicates and plan check

- **WHEN** two servers share a serial number written in two ways, two applications are named `Billing-API` and
  `billing api`, and the report runs on the large seed
- **THEN** both pairs are listed with their reasons; on the large seed the report lists the 4 VMs that share a host
  name and takes well under a second (about 80 milliseconds)

#### Scenario: AC14 a large class of names without digits

- **WHEN** the report runs on 2,000 servers whose names have no digits, among them a typo and three copies of a name
- **THEN** it finds the typo and pairs the copies with the oldest of them, in well under a second (as the owner and
  as a scoped caller), and the filter of candidates finds the same pairs as a comparison of every pair

### Requirement: Typed attributes of relationship types

A relationship type SHALL declare attributes in `cmdb.rel_attr_def`: a code, a label, a type, the values of an `enum`,
the list of a `lookup`, whether it is required, and a help text. The types SHALL be those of the attributes of
classes except `ci_ref`. The codes of the columns of the CSV import of relationships SHALL be reserved. Only an
administrator SHALL add or change a definition (CMD03, 403); the code and the relationship type SHALL never change; a
new type SHALL fit every live value, and an attribute SHALL become required only when every live relationship of the
type has a value (CMD01, 422, naming up to 3 relationships). Every change SHALL be kept in `metamodel.history` with
the kind `rel_attribute`. A lookup list that a relationship attribute uses SHALL NOT be deleted.

#### Scenario: AC1 seed and definitions

- **WHEN** a client reads `GET /metamodel` and `GET /classes/application_instance/relationship-rules` after the
  migrations
- **THEN** the type `data_flow` has the attributes `direction`, `port` and `protocol` (a lookup of the list
  `protocol`), the type `cabled_to` has `source_port`, `target_port` and `cable`, a rule of `data_flow` gives its
  attributes with the values of the list, a type without attributes has no `attributes` key in the metamodel, and the
  version of the metamodel is still 0

#### Scenario: AC2 administrators define, the rules keep the values valid

- **WHEN** a product owner and an administrator add an attribute `port` to `runs_on`, and the administrator then adds
  it again, adds a `ci_ref` attribute, a reserved code, a lookup without a list, makes `port` required while a
  relationship has no port, then after giving it one, changes its type to `bool`
- **THEN** the product owner gets 403; the administrator gets 201, then 409, 422, 422, 422, 422 naming the
  relationship, then 200, then 422; a new relationship without a port is refused; the history has the changes of
  `runs_on.port` with their change set; deleting the list `protocol` is refused naming `data_flow.protocol`

### Requirement: Values of the attributes of a relationship

The database SHALL check the attributes of a relationship on every write that changes them: no attribute its type
does not define, every value of its type (as `cmdb.attr_value_ok`), every required attribute present (CMD01, 422). A
change of the attributes SHALL be an update of the relationship: the `link` right on the class of either end and the
write scope of the relationship (CMD03, 403), a version in its history with the diff `attrs.<code>`, and a new
`row_version`. `PATCH /relationships/{rel_id}` SHALL take a merge patch of the attributes (null removes a key) and an
optional `row_version` (409 when it is not the current one); a deleted or hidden relationship SHALL be 404.
`GET /cis/{id}/relationships` SHALL give the attributes and the `row_version` of each relationship, and the edges of
`GET /cis/{id}/graph` between two items the caller may read SHALL give the attributes of their relationship when it has
some.

#### Scenario: AC3 values, merge patch and history

- **WHEN** a client creates data flows with an unknown attribute, a port as text, an unknown protocol and an unknown
  direction, then a valid one; changes its port and removes its direction with `row_version` 1; sends `row_version` 1
  again; sends the same port again; deletes it and changes it
- **THEN** the four first are refused with 422; the valid one keeps its values; the change gives `row_version` 2 and
  the history of the item shows `attrs.port` and `attrs.direction`; the stale one gets 409; the same value writes no
  version; the deleted one gets 404

#### Scenario: AC4 rights and tenancy

- **WHEN** a caller with the `rssi` role changes the attributes of a data flow; a product owner of unit A changes a
  relationship between an item of unit A and the shared infrastructure, then one of unit B and one between units A
  and B; a product owner of unit B writes a value on a relationship of unit B
- **THEN** the first is refused with 403; the product owner of unit A changes the first, gets 404 for the others, and
  never reads the value of unit B in the relationships, history or graph of a shared item

#### Scenario: AC5 graph

- **WHEN** a `depends_on` type has an attribute `port` and an application instance depends on a database instance with
  the port 5432, another one without a port
- **THEN** the impact graph of the database gives the edge to the first with `attrs` `{"port": 5432}` and the edge to
  the second without `attrs`

### Requirement: Attributes in the CSV import of relationships

The CSV import of relationships SHALL read the columns after the five fixed ones as attribute codes of the type of
each row, as cells are read for items (a lookup by its code or its label, a decimal comma in files separated by `;` or
tab). An unknown attribute, a value that does not fit or a missing required attribute SHALL be an error of the row. A
live relationship SHALL get the values of its row (an empty cell changes nothing): `update` when one changes, with
the rights of a new relationship, else `unchanged`.

#### Scenario: AC6 CSV import

- **WHEN** a file gives a data flow with an unknown protocol and one with a port `many`, then a file with valid values
  (the protocol by its label), then the same file with a new port and an empty protocol, then a file with a column
  `colour`
- **THEN** the first has 2 errors; the second creates 2 relationships with their values; the third updates 1 (the
  protocol kept) and leaves 1 unchanged; the fourth is refused with 422

### Requirement: CI group class

The metamodel SHALL have, as data, a class `ci_group` under `ci` with a kind (lookup list `group_kind`) and a purpose
(text), and a relationship type `in_group` ("is in group" / "has member") whose impact is `none`. The seed SHALL add no
metamodel history.

#### Scenario: AC1 class, attributes and type

- **WHEN** a client reads the class and its attributes, creates a patch group, then a group with a kind not in the list
- **THEN** the path is `ci.ci_group`, the type `in_group` has impact `none`, the patch group is created and the other
  is refused (422)

### Requirement: Membership

Any CI SHALL be able to be `in_group` any number of groups, a group included. A link to a CI that is not a group SHALL
be refused (422, "no rule"). A link from a CI to itself SHALL be refused with 422 for every type.

#### Scenario: AC2 members

- **WHEN** a client puts a VM in two groups, an application in one, a group in another group, then tries to put the VM
  in the application and a group in itself
- **THEN** the first four links are created, the last two are refused (422), and the group lists its three members

### Requirement: No impact through groups

Impact, dependencies and the HA state SHALL NOT follow `in_group`.

#### Scenario: AC3 no impact

- **WHEN** two VMs are in one group and a client reads the impact of one VM and the dependencies of the group
- **THEN** the impact names neither the group nor the other VM, and the dependencies of the group name no member

### Requirement: Rights on groups

Product owners SHALL be able to create, link and delete groups.

#### Scenario: AC4 product owner

- **WHEN** a product owner creates a group, puts a VM in it and deletes the group, then tries to delete the VM
- **THEN** the group is deleted (204) and the VM is not (403)

### Requirement: Groups in the large seed

The large seed SHALL have four patch groups of 100 VMs each and a landscape with ten applications and a service, and a
second load SHALL add nothing.

#### Scenario: AC5 seed

- **WHEN** the large seed is loaded twice
- **THEN** the groups have 100, 100, 100, 100 and 11 members, and the second load adds no item

### Requirement: Container classes

The metamodel SHALL have, as data, the classes `container_platform`, `namespace` and
`container_image`. A platform SHALL have a distribution (lookup list `container_distribution`), a version, an API
address and a console address; an image a registry, a repository and a tag. The seed SHALL NOT write metamodel
history.

#### Scenario: AC1 classes, attributes and list

- **WHEN** a client reads the classes, the attributes of `container_platform` and `container_image`, the lookup lists
  and the metamodel after the migrations
- **THEN** the classes have the paths `ci.container_platform`, `ci.namespace` and `ci.container_image`, the
  attributes are there with their types, a distribution outside the list is refused (422), the type `uses_image`
  flows impact to its source and has the attribute `container`, and the metamodel history is empty

### Requirement: Container rules

A namespace SHALL run on one container platform at most, an OpenShift workload SHALL run in one namespace at most,
and an OpenShift workload or an application instance SHALL use container images with `uses_image`. Other pairs SHALL
be refused (422).

#### Scenario: AC2 rules (Container rules)

- **WHEN** a client makes a node a member of a platform, runs a namespace on two platforms, runs a workload in the
  namespace, links the workload and an instance to an image, and a namespace to an image
- **THEN** the second platform and the namespace link are refused, the others are created, and the workload lists
  the rules `runs_on` namespace and `uses_image` container image

### Requirement: Image digest

A digest SHALL be an identifier of kind `image_digest`, compared in lower case. No uniqueness rule SHALL be seeded;
once an administrator adds the suggested global rule on `container_image`, it SHALL keep one live image per digest.

#### Scenario: AC3 one image per digest

- **WHEN** a client reads the rules, adds the global rule on the digest of images, creates an image with the digest
  `SHA256:ABC123`, then another with `sha256:abc123`
- **THEN** no digest rule was listed before, the first image keeps its value as written and the second is refused
  (409)

### Requirement: Impact of an image

A failing or vulnerable image SHALL impact the workloads and instances that use it, and through them the
applications; a failing platform SHALL impact its namespaces and their workloads.

#### Scenario: AC4 impact

- **WHEN** an image is used by a workload that an instance of an application runs on, and the workload runs in a
  namespace of a platform
- **THEN** the impact of the image lists the workload (via `uses_image`), the instance and the application, and the
  impact of the platform reaches the instance via three `runs_on` steps

### Requirement: Large seed

The large seed SHALL hold 2 platforms, 20 namespaces and 40 images, every workload in a namespace and using one image
with a container name, and SHALL add nothing when loaded again.

#### Scenario: AC5 large seed (Large seed)

- **WHEN** the large seed is loaded twice
- **THEN** the counts are as above, and the second load adds nothing

### Requirement: Database schema class

The metamodel SHALL have, as data, the class `database_schema` under `ci`, with the optional attributes `size_mb`
(int), `character_set` and `schema_account`. The seed SHALL NOT write metamodel history.

#### Scenario: AC1 class and attributes

- **WHEN** a client reads the attributes of `database_schema` and creates a schema with a size, then one with a size
  that is not a number
- **THEN** the attributes are listed, the first schema keeps its values, and the second is refused (422)

### Requirement: Schema rules

A schema SHALL run on one database instance at most. An application and an application instance SHALL depend on
schemas, and an application instance MAY have a data flow to a schema. Other pairs SHALL be refused (422).

#### Scenario: AC2 rules (Schema rules)

- **WHEN** a client runs a schema on two instances, makes an application and an instance depend on it, adds a data
  flow with a protocol and a port, and runs the schema on a server
- **THEN** the second instance and the server are refused, the others are created, and the instance lists the
  incoming rule `runs_on` from `database_schema`

### Requirement: Impact through schemas

A failing database instance SHALL impact its schemas, the applications that depend on them and the services that
depend on those applications; the dependencies of an application SHALL list its schemas and their instance.

#### Scenario: AC3 impact (Impact through schemas)

- **WHEN** an instance hosts a schema that an application of a business service depends on
- **THEN** the impact of the instance lists the schema via `runs_on` and the service via `runs_on`, `depends_on`,
  `depends_on`, and the dependencies of the application list the schema and the instance

### Requirement: Rights of product owners

Product owners SHALL have the rights `create`, `update`, `delete` and `link` on `database_schema`.

#### Scenario: AC4 rights

- **WHEN** a product owner creates and deletes a schema, then tries to delete a server they created
- **THEN** the schema is created and deleted, and the server delete is refused (403)

### Requirement: Large seed (pack database schemas)

The large seed SHALL hold 100 schemas, each running on a database instance and used by the prod instance of one
application, and SHALL add nothing when loaded again.

#### Scenario: AC5 large seed (Large seed (pack database schemas))

- **WHEN** the large seed is loaded twice
- **THEN** there are 100 schemas and 100 dependencies on them, and the second load adds nothing

### Requirement: End-user device classes

The metamodel SHALL have, as data, an abstract class `end_user_device` with `pc`, `mobile_phone`, `tablet` and
`peripheral`. A device SHALL have a purchase date and an end of warranty, a PC a form factor (lookup list
`pc_form_factor`), a phone a number of type `phone`, a peripheral a kind (lookup list `peripheral_kind`). A contact
role `device_user` SHALL exist.

#### Scenario: AC1 classes, attributes, lists and role

- **WHEN** a client reads the classes, attributes and contact roles, creates a laptop, then a phone with a number that
  is not a phone number
- **THEN** the paths are under `ci.end_user_device`, the laptop is created, the phone is refused (422), and the role
  "User of the device" is listed

### Requirement: Identity of devices

An end-user device SHALL have IMEIs (new identifier kind `imei`). No uniqueness rule SHALL be seeded. Once an
administrator adds the suggested global rule on the IMEI of `end_user_device`, an IMEI SHALL be unique over all
organizations (409).

#### Scenario: AC2 uniqueness

- **WHEN** a client reads the rules, adds the suggested rule, gives an IMEI to a phone, the same (with spaces around)
  to a tablet of another organization, and one serial number to two PCs
- **THEN** no rule was listed before, the tablet is refused (409) and both PCs are created

### Requirement: Device rules

A device SHALL be located in one place, a PC cabled to peripherals, an IP address assigned to a device, and software
SHALL run on a PC; software on a peripheral SHALL be refused. A person SHALL be a contact of a device with the role
`device_user`.

#### Scenario: AC3 rules and contacts

- **WHEN** a client places a PC and a printer in an office, cables them, gives the printer an address, runs software
  on the PC and on the printer, and makes a person the user of the PC
- **THEN** only the software on the printer is refused; the dependencies of the software list the PC; the contact has
  the role `device_user`

### Requirement: Large seed (pack end user devices)

The large seed SHALL hold 20 PCs, 10 phones with an IMEI and 4 printers, and SHALL add nothing when loaded again.

#### Scenario: AC4 large seed (Large seed (pack end user devices))

- **WHEN** the large seed is loaded twice
- **THEN** the counts are as above, and the second load adds nothing

### Requirement: Network classes

The metamodel SHALL have, as data, an abstract class `network_device` with `network_switch`, `network_router`,
`network_firewall` and `load_balancer`, and the classes `subnet` and `ip_address`. A device SHALL have a management
address, a firmware version, a role (lookup list `network_role`) and a number of ports; a subnet a required network
(`cidr`), a gateway and a VLAN number; an address a required address (`ip`), a DNS name and an allocation (lookup list
`ip_allocation`).

#### Scenario: AC1 classes and attributes (Network classes)

- **WHEN** a client reads the classes and attributes, creates a switch with a role, a subnet without a network, an
  address given as a network, and a `network_device`
- **THEN** the paths are under `ci.network_device`, `ci.subnet` and `ci.ip_address`; the switch is created; the
  three others are refused (422); the metamodel history is empty

### Requirement: Network rules

An address SHALL be `in_subnet` one subnet at most and `assigned_to` one host or network device at most. A device
SHALL be `located_in` one place and `cabled_to` hosts and devices. Other pairs SHALL be refused (422).

#### Scenario: AC2 rules (Network rules)

- **WHEN** a client places a switch in a room, cables a server to it, puts an address in two subnets, assigns it to a
  server and to a switch, and puts a server in a subnet
- **THEN** the second subnet, the second item and the server in a subnet are refused; the others are created

### Requirement: An address inside its subnet

The address of an IP address SHALL be inside the network of its subnet: a link to a subnet that does not hold it, a
new address outside the network and a smaller network that leaves addresses outside SHALL be refused (CMD01, 422),
naming the address and the network (up to 3 addresses).

#### Scenario: AC3 address check

- **WHEN** a client links 10.1.2.15, 10.1.3.15 and fd00::1 to 10.1.2.0/24, moves the first to 10.1.9.1 then 10.1.2.200,
  shrinks the network to /25, then widens it to 10.1.0.0/16 and links 10.1.3.15 again
- **THEN** the second and third links, the move to 10.1.9.1 and the shrink are refused; the others succeed; a site
  that changes its postal address is not concerned

### Requirement: Checks that take turns and see every address

The link, a change of an address and a change of a network of one subnet SHALL take turns (advisory locks), so that two
transactions at the same time cannot leave an address outside its network. A caller with read isolation on (ADR 0017)
SHALL only make the network of a subnet larger (the old network inside the new one); a smaller or another network SHALL
be refused for them (CMD03, 403) without naming any hidden address. A caller who reads every organization keeps the
check of AC3.

#### Scenario: AC9 two transactions at the same time

- **WHEN** one transaction makes the network of a subnet smaller and, before it commits, another links an address that
  only the old network holds
- **THEN** the link waits for the first transaction and is then refused (CMD01)

#### Scenario: AC10 a scoped caller widens only

- **WHEN** a product owner of unit A changes the network of a subnet of unit A that also holds an address of unit B,
  first to a smaller network, then to a larger one
- **THEN** the smaller one is refused (403) without naming the address of unit B, and the larger one is saved

### Requirement: One form for addresses and networks

The attributes `address`, `network`, `gateway` and `management_ip` of type `ip` or `cidr` SHALL be stored in one form:
`host(v::inet)` for an address and `v::cidr::text` for a network. A postal `address` of type string SHALL NOT change.

#### Scenario: AC11 IPv6 forms compare equal

- **WHEN** a client writes the address `FD00:0:0::1` and the network `FD00:0::/64`, and the suggested rule on addresses
  per organization exists
- **THEN** they are stored as `fd00::1` and `fd00::/64`, and a second address `fd00::1` in the same organization is
  refused (409)

### Requirement: Unique networks and addresses

No uniqueness rule SHALL be seeded. Once an administrator adds the suggested rules (per organization, on the network
of a subnet and on the address of an IP address), a network and an address SHALL be unique per organization (CMD05,
409), and the same value SHALL be allowed in another organization.

#### Scenario: AC4 uniqueness

- **WHEN** a client reads the rules, adds the two suggested rules, creates a subnet and an address twice in one
  organization, then the address in another one
- **THEN** no rule was listed before, the second ones are refused (409) and the third is created

### Requirement: The addresses of a subnet

`GET /cis/{ci_id}/addresses` SHALL give the network of the subnet, the number of addresses of an IPv4 network (null
for IPv6 and for an item that is not a subnet), the number recorded, and the live addresses by address, each with its
name, lifecycle, address, DNS name, allocation label and the item it is assigned to. An unknown item SHALL be 404. It
SHALL be read as the caller: addresses and items of other organizations are left out and not counted.

#### Scenario: AC5 list

- **WHEN** a /28 holds 10.1.2.10, 10.1.2.9 (assigned to a server) and 10.1.2.1
- **THEN** the list gives size 16, used 3, the addresses in the order .1, .9, .10, and the server on .9; a server gives
  an empty list, an IPv6 subnet no size, an unknown id 404

#### Scenario: AC6 read isolation (The addresses of a subnet)

- **WHEN** a product owner of unit A reads a shared subnet that holds an address of unit A and one of unit B
- **THEN** only the address of unit A is listed and counted, nothing of unit B is in the answer, an administrator sees
  both, and the address of unit B gives 404

### Requirement: Large seed (pack network)

The large seed SHALL hold 8 network devices, 2 subnets and 400 addresses; the list of a subnet of 200 addresses SHALL
take less than 500 ms.

#### Scenario: AC7 large seed

- **WHEN** the large seed is loaded twice and the list of `demo-big-net-1` is read
- **THEN** the counts are as above, the list has 200 addresses out of 256 in time, and the second load adds nothing

### Requirement: Rack and power classes

The metamodel SHALL have, as data, the places `rack` (with a required height in units) and `enclosure`, under
`location`, and an abstract `power_device` with `power_source` (kind from the lookup list `power_source_kind`) and
`pdu`. The type `located_in` SHALL have the attributes `position_u` and `height_units`; a type `powered_by` SHALL have
the attribute `outlet`, flow impact to its source, and combine its providers as alternatives (`any_of`).

#### Scenario: AC1 classes and types

- **WHEN** a client reads the classes and the metamodel, and creates a rack without a height and a UPS
- **THEN** the paths are `ci.location.rack`, `ci.location.enclosure` and under `ci.power_device`, the rack is refused
  (422), the UPS is created, and the types have their attributes

### Requirement: Units of a rack

A rack SHALL be located in a room, a floor, a building or a datacenter, and an enclosure in a rack. An item located in
a rack MAY have a position: the units it takes (`position_u` to `position_u + height_units - 1`) SHALL be inside the
rack and taken by no other live item of it; a position in a place that is not a rack, a height without a position and
a unit below 1 SHALL be refused (CMD01, 422), naming the item that takes the units. A rack SHALL NOT get lower than
the items it holds.

#### Scenario: AC2 units

- **WHEN** a client places a server in units 10-11 of a 42-unit rack, then a switch in unit 11, in units 42-43, in unit
  0, with a height only, then in unit 12; a PDU with no position; moves the server to unit 20 and back to 11; lowers
  the rack to 20 then 21; puts an enclosure in units 1-8 with a blade in it
- **THEN** unit 11, units 42-43, unit 0, the height only, the move back and the height 20 are refused; the others
  succeed; the blade reads the location path room, rack, enclosure

### Requirement: Units kept over every organization

The units taken SHALL be kept by the key table `cmdb.rack_unit` (primary key rack and unit), written by triggers only,
with no SECURITY DEFINER function, so that a caller who may not read an item SHALL NOT take its units, nor make the
rack lower than it; the message SHALL NOT name a hidden item. A placement and a change of the height of one rack SHALL
take turns (an advisory lock per rack, taken before the height is read).

#### Scenario: AC6 two transactions at the same time

- **WHEN** one transaction makes a rack lower and, before it commits, another places an item above the new height; two
  transactions place items in the same unit; one places an item and another makes the rack lower under it
- **THEN** each second transaction waits for the first and is then refused (CMD01)

#### Scenario: AC7 a hidden item

- **WHEN** a product owner of unit A places an item in units a hidden item of unit B takes, and makes the rack lower
  than it, then uses free units and a height that keeps it
- **THEN** the first two are refused (422) without naming the item of unit B, and the others succeed; an administrator
  is told the names of both items

#### Scenario: AC8 keys follow the relationships

- **WHEN** an item is moved in its rack, its link is deleted, an item is deleted, and an item goes to another rack
- **THEN** the units it left are free and only the units taken are kept

### Requirement: Impact of power and places

A failed power provider SHALL impact what it powers; with two providers, the item SHALL be degraded while one works
and down when both fail. A failed room SHALL impact the items in its racks, and the HA outcome SHALL take them into
account.

#### Scenario: AC3 power and impact

- **WHEN** a server in a rack of a room is powered by two PDUs fed by one UPS and runs an instance with HA mode `none`
- **THEN** the impact of one PDU gives the server as degraded, of the UPS as down, and of the room as down via two
  `located_in` steps, with the instance stopping

### Requirement: Large seed (pack racks power)

The large seed SHALL hold 4 racks, 4 enclosures placed in units, 8 PDUs and 2 UPS, and SHALL add nothing when loaded
again.

#### Scenario: AC4 large seed (Large seed (pack racks power))

- **WHEN** the large seed is loaded twice
- **THEN** the counts are as above, 4 items have a position, and the second load adds nothing

### Requirement: Storage classes

The metamodel SHALL have, as data, an abstract class `storage_device` with `storage_array`, `nas` and `tape_library`,
and the classes `logical_volume` and `file_share`. A device SHALL have a capacity and a firmware version, a volume a
size, a RAID level (lookup list `raid_level`) and a LUN number, a share a path, a protocol (lookup list
`share_protocol`) and a size. A relationship type `mounts` SHALL carry the attributes `mount_point` and `access`
(`read-write` or `read-only`) and flow impact to its source.

#### Scenario: AC1 classes, attributes and lists

- **WHEN** a client reads the classes, attributes and metamodel, and creates a volume with RAID 6, then with RAID 7
- **THEN** the paths are under `ci.storage_device`, `ci.logical_volume` and `ci.file_share`, the first volume is
  created and the second refused (422), and `mounts` has its two attributes

### Requirement: Storage rules

An array SHALL contain volumes and a NAS shares; a host SHALL mount volumes and shares; a device SHALL be located in
one place and cabled to hosts and network devices. Other pairs SHALL be refused (422).

#### Scenario: AC2 rules (Storage rules)

- **WHEN** a client places an array in a room, puts a volume in it and a share in a NAS, mounts both on hosts with
  attributes, mounts with an access outside the list, puts a volume in a NAS and makes a volume mount a server
- **THEN** the access outside the list and the last two are refused; the others are created with their attributes

### Requirement: Impact of storage

A failed array SHALL impact its volumes, the hosts that mount them and what runs on those hosts.

#### Scenario: AC3 impact (Impact of storage)

- **WHEN** an array holds a volume mounted by a server that runs a database instance
- **THEN** the impact of the array lists the volume via `contains`, the server via `contains`, `mounts` and the
  instance via `contains`, `mounts`, `runs_on`

### Requirement: WWN

The WWN of a volume SHALL be an identifier of kind `wwn`, compared in lower case. No uniqueness rule SHALL be seeded;
once an administrator adds the suggested global rule on `logical_volume`, a WWN SHALL be unique over all
organizations.

#### Scenario: AC4 WWN

- **WHEN** a client reads the rules, adds the suggested rule, gives a WWN to a volume, then the same WWN in lower case
  to a volume of another organization
- **THEN** no rule was listed before, the second volume is refused (409), and the kind is listed

### Requirement: Large seed (pack storage)

The large seed SHALL hold 54 storage items (2 arrays, 2 NAS, 40 volumes with a WWN, 10 shares) and 50 mounts with a
mount point, and SHALL add nothing when loaded again.

#### Scenario: AC5 large seed (Large seed (pack storage))

- **WHEN** the large seed is loaded twice
- **THEN** the counts are as above, and the second load adds nothing

### Requirement: Allowed lifecycle transitions

An administrator SHALL be able to set, per class, the allowed changes of lifecycle (`from`, `to`). The rules of a class
SHALL hold for its subclasses unless a subclass has rules of its own (the nearest class with rules wins); rules on the
class `ci` SHALL be the default for every class. A class whose branch has no rules SHALL allow every change. The
database SHALL refuse any other change with a plain message (422) for every writer; a new item MAY start in any state
and keeping the state SHALL always be allowed. An unknown state or a transition from a state to itself SHALL be refused
(422), an unknown class SHALL answer 404.

#### Scenario: AC1 rules and inheritance

- **WHEN** an administrator sets rules on `ci` and on `host`, then a client moves a server and an application
- **THEN** the server follows the rules of `host`, the application those of `ci`, a refused change answers 422 with
  the states allowed, a disposed item cannot leave its state, and once the rules of `host` are removed the server
  follows `ci`; a change made in SQL is refused too

### Requirement: Rules are part of the data model

Only an administrator SHALL change the rules (403 otherwise). Every transition added or removed SHALL be a change of
`GET /metamodel/history` (kind `lifecycle_transition`) with its change set, and SHALL raise the metamodel version.
Every role SHALL read the rules.

#### Scenario: AC2 administrators and history

- **WHEN** a product owner and then an administrator set the rules of `host`, and the administrator removes one
- **THEN** the product owner gets 403, the history has the added and removed transitions by the administrator, and the
  version grows

### Requirement: CSV import and the rules

The dry run and the apply of a CSV import SHALL report a refused change of lifecycle of an existing item as an error of
the row.

#### Scenario: AC3 CSV

- **WHEN** a file moves one item along an allowed change, another along a refused one, and creates a retired item
- **THEN** the first is an update, the second an error that names the states, the third a creation

### Requirement: Obsolete items hidden by default

Retired and Disposed SHALL be obsolete states (`is_obsolete` on `GET /lifecycle-states`). `GET /cis` and
`GET /reports/duplicates` SHALL leave obsolete items out unless `include_obsolete=true`. An obsolete item SHALL still
open by its id.

#### Scenario: AC4 hidden

- **WHEN** an active and a retired server share a serial number and a disposed one exists
- **THEN** the list and the report show only the active one, with `include_obsolete=true` they show all, and the
  retired one opens by its id

### Requirement: Deleted items and restore

`GET /deleted-cis` SHALL list the deleted items the caller may read, latest first, with who deleted them and why, with
the filters `q` and `class`. `POST /cis/{ci_id}/restore` SHALL bring a deleted item back with the relationships deleted
with it whose other end is live. A value another item holds now under a uniqueness rule SHALL be refused (409) and
nothing restored. A relationship a rule or the rights refuse now, or whose other end is deleted, SHALL stay deleted and
be listed with the reason; the other end SHALL be locked before its state is read. An item that is not deleted SHALL
answer 409; an unknown one 404. The history SHALL show the restore of the item and of its relationships in one change
set.

`POST /relationships/{rel_id}/restore` SHALL bring one deleted relationship back, through the same checks as adding
it (the `link` right, the write scope, the relationship rules), so that a relationship a restore left deleted can come
back later. Both ends SHALL be live (422 otherwise). A relationship that is not deleted SHALL answer 409, the same live
relationship 409, an unknown one 404.

#### Scenario: AC5 restore

- **WHEN** a client deletes an application linked to a database, lists the deleted items and restores it; then
  restores a server whose name a new server took; then restores a host whose VM now runs on another host
- **THEN** the list names the application with who and why, the application and its link come back, the server is
  refused with 409, and the host comes back without the link of the VM, which is listed with "at most 1"

#### Scenario: AC5b restore one relationship later

- **WHEN** a client deletes an application, then the database it depends on, restores the application, then the
  database, then the link alone; and restores a host whose VM now runs on another host, then that link alone, before
  and after removing the other link
- **THEN** the application's restore lists the link with "the other end is deleted", restoring the link answers 422
  until the database is back, then 200 and the link is live; the VM's link answers 422 "at most 1", then 200; a second
  restore answers 409

### Requirement: Rights and tenancy of restore

Restoring SHALL need the `delete` right on the class and write access to the organization of the item. A caller SHALL
only list and restore items they may read; a relationship to an item they may not read SHALL stay deleted and not be
named, and restoring it alone SHALL answer 404 as an unknown id. Someone who reads both ends SHALL be able to restore
it alone. The lifecycle rules SHALL hold for a scoped caller too.

#### Scenario: AC6 scoped caller

- **WHEN** a unit user deletes an item linked to an item of another unit, lists the deleted items, and restores it
  with a role without the delete right, then with their own role; then tries to restore an item of the other unit
- **THEN** the list shows only their item, the first restore answers 403, the second restores the item without the
  hidden link and names nothing of the other unit, and the other unit's item answers 404

#### Scenario: AC6b a relationship a scoped restore skips

- **WHEN** a unit user deletes and restores an item linked to an item of another unit, then tries to restore that link
  alone; then an administrator restores it alone
- **THEN** the restore result names nothing, the unit user gets the same 404 as for an unknown id, and the
  administrator finds the link in the history of the item and restores it

### Requirement: Software licence contracts

Cairn SHALL have a class `software_licence` for licence contracts, with a
publisher, a kind and a metric (lookup lists), a quantity, a start and an
end date and a contract reference, and a relationship type `licensed_for`
("covers" / "is covered by licence") from a licence to the items it covers,
with no impact. Cairn SHALL refuse an end before the start and a quantity
below 1. Cairn SHALL NOT store licence keys or secrets, and SHALL NOT count
compliance.

#### Scenario: AC1 a licence covers items

- **WHEN** a person creates a licence contract and links it to a VM and an
  application
- **THEN** the page of each item lists the licence under "is covered by
  licence", the page of the licence lists both items under "covers", and
  the impact of the VM does not reach the licence

#### Scenario: dates and quantity

- **WHEN** a licence ends before it starts, or counts 0 units
- **THEN** the write is refused with 422 and a plain message

#### Scenario: no rule

- **WHEN** a person links a licence to a business service, or an item to a
  licence
- **THEN** the link is refused with 422

### Requirement: Components

Cairn SHALL have, as data, a class `component` under `ci` with a kind, a
language and a build tool (lookup lists) and a folder in the repository,
and a relationship type `instance_of` ("is an instance of" / "has
instance") from an application instance or an OpenShift workload to a
component. An application SHALL contain components; an application or a
component SHALL depend on components. Other pairs SHALL be refused (422).
The seed SHALL NOT write metamodel history.

#### Scenario: AC1 class, lists, type and rules

- **WHEN** a client reads the metamodel, makes a component with a kind,
  adds it to an application, and links an instance and a workload to it
- **THEN** the class has the path `ci.component`, a kind outside the list
  is refused, `instance_of` flows impact to its source, the links are
  created, a host or an application as an instance is refused, and the
  metamodel history is empty

### Requirement: Keys of the delivery tools

Cairn SHALL have the identifier kinds `git_url`, `maven_coordinates`,
`npm_package`, `image_repository`, `sonar_project_key` and `k8s_workload`.
A Git address SHALL compare without its scheme, user, port, query, `.git`
and `/` at the end, with the `:` of the SSH form as `/` and the host in
lower case. The other modes SHALL give the same values as before.

#### Scenario: AC2 one form for a Git address

- **WHEN** a component gets `git@git.corp:pay/payments-api.git`, and the
  global rule on `git_url` for components is added
- **THEN** its normalized value is `git.corp/pay/payments-api`, a value
  with a space is refused, and another component with
  `https://GIT.corp/pay/payments-api` is refused (409)

### Requirement: Impact of a component

A bad component SHALL impact its instances, and through them the
application and its business services; `contains` from an application to a
component SHALL carry no impact, so that the healthy components of an
application never soften the loss of all its instances. A failed instance
SHALL NOT impact its component.

#### Scenario: AC3 impact (Impact of a component)

- **WHEN** a library component that a component depends on is bad
- **THEN** its impact lists the component, its instance (via
  `depends_on`, `instance_of`), its workload, the application and the
  business service, and the effective criticality of the component is the
  one of the service

### Requirement: Components of an application

`GET /cis/{ci_id}/components` SHALL list the live components an item
contains, by name, with the labels of their kind, language and build tool,
their identifiers and their live instances, and the instances the item
contains that are an instance of none of them. It SHALL read as the
caller: a unit SHALL see only its own instances of a shared component.

#### Scenario: AC4 components and instances

- **WHEN** an application contains two components, a deleted one, and two
  instances, one linked to a component
- **THEN** the read lists the two live components with their instances,
  and the other instance; an unknown item answers 404

#### Scenario: a unit and a shared component

- **WHEN** the IT department builds a component that the applications of
  units A and B contain, and each unit links its instance to it
- **THEN** unit A sees the component and only its own instance, nothing of
  unit B, and an overseer of both sees both instances

#### Scenario: AC5 large seed (Components of an application)

- **WHEN** the large seed is loaded twice
- **THEN** it holds 40 components, each with its own Git URL, linked to
  instances, and the second load adds nothing

### Requirement: APIs

Cairn SHALL have, as data, a class `api` under `ci` with a style and a
visibility (lookup lists), a major version, the address of its
specification and a base path; an identifier kind `api_id`; and the
relationship types `provides` (impact to the API) and `consumes` (impact
to the consumer), both only from a component to an API. `consumes` SHALL
have the attributes `criticality` (blocking, degraded, optional),
`protocol`, `auth`, `since_version` and `notes`. Other pairs SHALL be
refused (422). The seed SHALL NOT write metamodel history.

#### Scenario: AC1 class, lists, types and rules

- **WHEN** a client reads the metamodel, makes an API with a style and
  links a provider and a consumer with attributes
- **THEN** the class has the path `ci.api`, a style outside the list and
  an unknown criticality are refused, an API cannot provide a component,
  an application cannot consume an API, and the metamodel history is empty

### Requirement: Impact through an API

A bad provider SHALL take its API down, and a down API SHALL hit its
consumers, their instances, applications and business services. A
`consumes` link with criticality `degraded` SHALL never make the consumer
down, only degraded; one with `optional` SHALL carry no impact and SHALL
NOT be a dependency. No value SHALL mean blocking.

#### Scenario: AC2 criticality of consumers

- **WHEN** a provider is bad and its API has a blocking, a degraded, an
  optional and an unset consumer
- **THEN** the blocking and unset consumers and what they serve are down,
  the degraded one and what it serves are degraded, the optional one is
  not impacted, the API is not in its dependencies, the impact graph has
  no edge for it, and a change of the criticality changes the impact at
  once

### Requirement: API lists

`GET /cis/{ci_id}/apis` SHALL list, as the caller, the APIs a component
provides and consumes, and the providers, consumers (with the labels of
the criticality, protocol and authentication) and other versions (same
`api_id`) of an API, each by name (versions by major version). Other
items SHALL get empty lists; an unknown item 404.

#### Scenario: AC3 lists

- **WHEN** a client reads the lists of an API with two versions, a
  provider and a consumer, and of the component
- **THEN** each list holds what was linked, a deleted version is left out,
  and an application has empty lists

### Requirement: API map

`GET /cis/{ci_id}/api-map` SHALL give, as the caller, the `provides` and
`consumes` links around an item as nodes and edges, bounded by a depth
(default 4, at most 10) and a number of nodes (default 150, at most 500),
the nearest first. A provider SHALL be one column left of its API and a
consumer one column right. From an application, the walk SHALL start at
the components it contains. Items and links the caller may not read SHALL
NOT be walked, shown or counted.

#### Scenario: AC4 map

- **WHEN** a client reads the map of an API, of the application of a
  consumer, with a small depth and with two nodes at most
- **THEN** the columns and edges follow the calls, the attributes of a
  consumer are on its edge, the instances of the application are not in
  the map, and `truncated` says when nodes were left out

#### Scenario: AC5 tenancy

- **WHEN** two units consume a shared API of the IT department
- **THEN** each unit sees only its own consumer in the lists and the map,
  nothing of the other unit leaks, and an overseer sees both

### Requirement: Filter engine

`POST /search/cis` SHALL take a query (format version 1: `class`, `where`
with field tests in groups `and`, `or` and `not`, `columns`, `sort`,
`include_obsolete`) with `limit` (1 to 200) and `offset` (0 to 10,000), and
SHALL answer the total and a page of the live items that match, each with
its id and its cells by column, as the caller. Every field and operator of
design section 2.4 (item fields and `attr:<code>` of every data type) SHALL
work. An unknown field, class or key, an operator the field does not take,
or a value of the wrong type SHALL be refused (422) with a plain message
that names the place in the query and no value of the data. A test on a
field that is not set SHALL be false, and its `not` true.

#### Scenario: AC1 every field and operator

- **WHEN** a client searches servers with each field and operator, once
  with a right value and once with a wrong one
- **THEN** each right value finds the expected servers, each wrong value is
  422, and a wrong field names its place (`where.and[1].field`)

#### Scenario: AC2 groups, sort, columns and paging

- **WHEN** a client nests `and`, `or` and `not`, sorts on an attribute and
  on two fields, chooses columns and pages
- **THEN** the items, their order (empty values last, then the id), the
  cells and the total are right, obsolete items come only when asked, and
  groups deeper than 5 levels are refused

### Requirement: Safe statements

The engine SHALL build its statement from the metamodel only: values SHALL
be read from the query parameter by their path, names SHALL come from the
metamodel tables, and operators and words SHALL be constants. The functions
SHALL be SECURITY INVOKER and the search SHALL NOT write.

#### Scenario: AC3 hostile input

- **WHEN** quotes, comment signs, `$1`, long strings and wrong types are
  sent in every position of a query, to the API and to the database
  functions directly
- **THEN** the answer is an error (422, SQLSTATE CMD01) or a normal result,
  never 500, the statement text holds nothing of the input, and no item
  changes

### Requirement: Search under tenancy

A search SHALL run as the caller. A scoped caller SHALL NOT get an item, a
total, a sort position, a name or an id of an organization they may not
read, through any field, group, column or sort key.

#### Scenario: AC4 no leak

- **WHEN** a caller of unit A searches by name, organization (with its
  subtree), id and attribute of unit B, sorts by organization and pages one
  item at a time
- **THEN** no answer holds a name or id of unit B, the totals equal the
  number of items of the list of CIs, and an administrator finds the items
  of unit B with the same queries

### Requirement: Cost guards

A query SHALL be refused (422) over 32 kB, 50 conditions, groups 5 levels
deep, 200 values in a list, 30 columns or 3 sort keys, by the API and by
the database. A search SHALL stop after its time limit (10 seconds by
default) with 503 "this search takes too long; add a class or a condition".

#### Scenario: AC5 limits and time

- **WHEN** a query passes a limit, or a search runs longer than its limit
- **THEN** the first is 422 from the API and CMD01 from the database, the
  second 503 with the plain message, and the next request runs normally

### Requirement: Search tools and reads by POST

`POST /search/check` SHALL give the errors of a query in words.
`GET /classes/{code}/filter-fields` SHALL list the fields of a class with
their kind, operators and values (an attribute code with two data types
left out); 404 for an unknown class. `GET /search/sql` SHALL give the
statement of a query to administrators only. The two search POSTs SHALL be
allowed to every role that reads and SHALL NOT be in the log of API calls
unless refused.

#### Scenario: AC6 tools and log

- **WHEN** a reader searches, a client checks a query, reads the fields and
  asks for the statement, and a caller without a role searches
- **THEN** the reader gets 200, the check names the place of the error,
  the fields list operators and values, the statement holds no value and is
  refused to a non-administrator, and the log holds the refused search but
  no search that ran

### Requirement: Link tests in filters

A condition of a query SHALL be able to be a link test
`{"rel", "direction", "where", "link", "count"}`: true when the item has
relationships of the type `rel` in the direction (`out`: the item is the
source; `in`: the target; both ends for a symmetric type) whose item at the
other end matches `where` and whose attributes match `link`. Without
`count`, at least one; with `count`, their number compared with a whole
number from 0 to 10,000. Link tests SHALL nest 3 levels deep at most, and a
`link` filter SHALL hold only groups and attributes of the relationship.

#### Scenario: AC1 servers that run an application owned by team X

- **WHEN** a client searches servers with a link test `runs_on` in, whose
  VM runs an instance (`runs_on` in) contained in an application
  (`contains` in) with the contact test owner of team X with `members`
- **THEN** the answer is the servers that host the applications owned by
  team X or by one of its people on the demo estate, and nothing else

#### Scenario: AC2 applications with no instance

- **WHEN** a client searches applications with `not` of the link test
  `contains` out, or with `count` equal to 0
- **THEN** the answer is the applications without an instance; other
  counts (`ge 2`, `lt 1`...) and a filter on the attributes of the
  relationship (`link`) find the right items

### Requirement: Contact tests and identifier fields

A contact test `{"contact": <role>, "party": <id>, "members": true}` SHALL
be true when that person or team has that role on the item; without
`party`, any contact with the role; with `members`, also a person of the
team. A field `identifier:<kind>` SHALL compare the normalized value for
`eq`, `ne` and `in`, and parts without case for `contains`, `starts_with`
and `ends_with`; as a column it SHALL give the values as written, and it
SHALL sort.

#### Scenario: AC3 contacts and identifiers

- **WHEN** a client searches by a role and a team, and by a host name or a
  serial number written in another case or form
- **THEN** the items found are those with the contact, or with the
  identifier once normalized, and the fields of a class list the kinds of
  identifier

### Requirement: Links under tenancy and hostile input

A link, a contact or an identifier of an item that the caller may not read
SHALL NOT match, SHALL NOT be counted, and SHALL NOT show in the items, the
total, the sort order, the cells or the errors. Relationship type codes,
directions, counts, contact roles, parties, kinds of identifier and nested
link groups SHALL follow the safety rules of ADR 0052.

#### Scenario: AC4 another unit

- **WHEN** a caller of unit A searches by a link to an item of unit B, a
  count of such links, a contact of unit B, an identifier of an item of
  unit B, or sorts by an identifier
- **THEN** nothing of unit B matches or shows, and an administrator finds
  the same items with the same queries

#### Scenario: AC5 hostile input and cost guards

- **WHEN** quotes, comment signs, `$1`, long strings and wrong types are
  sent in every new position, and a query nests link tests 4 levels deep,
  puts a link test inside `link`, or passes 50 conditions
- **THEN** the answer is 422 (CMD01 in the database) or a normal result,
  never 500, the statement holds nothing of the input, a 3-level link test
  runs, and on the large seed each page stays under the time limit as the
  owner and as a scoped caller

### Requirement: Search inside attributes

A query SHALL take a key `text`: at most 5 words (split at spaces, tabs and
line breaks) and 200 characters. An item SHALL match when every word is a
part, case ignored, of its name, of a text or number value of its
attributes, or of the value of one of its identifiers. `%`, `_` and `\`
SHALL be plain characters. A blank text SHALL find every item. `GET /cis`
with `everywhere=true` SHALL search its `q` the same way.

#### Scenario: AC1 a part of an attribute, an IP address or a serial number

- **WHEN** a client searches with a part of a text attribute, of an IP
  address attribute or of a serial number, in any case
- **THEN** the item is found, a word that no item holds finds nothing, a
  deleted item is never found, and `50%_b` finds only a value that holds
  these characters

#### Scenario: AC2 the indexes and the cost of writes

- **WHEN** a text search runs on the large seed, and 2,000 items are
  written in one statement
- **THEN** the plan of the owner reads the trigram index of the search
  text (and of the identifiers when the table is large), a page stays under
  the time limit as the owner and as a scoped caller, and the write takes at
  most 30 % (plus 1 second) more than without the two indexes

### Requirement: Text search under tenancy and hostile input

A text search SHALL run as the caller. An item of another unit SHALL NOT be
found by its name, attributes or identifiers, and SHALL NOT show in the
items, the total, the sort order, the cells or the errors. The words SHALL
stay in the JSON parameter of the statement.

#### Scenario: AC3 another unit

- **WHEN** a caller of unit A searches for words that only items of unit B
  hold, in an attribute or an identifier, by `POST /search/cis` or by
  `GET /cis?everywhere=true`
- **THEN** nothing of unit B matches or shows, and an administrator finds
  those items with the same words

#### Scenario: AC4 hostile input

- **WHEN** quotes, comment signs, `$1`, format signs, LIKE signs, long
  strings, 6 words and wrong types are sent in `text`
- **THEN** the answer is 422 (CMD01 in the database) or a normal result,
  never 500, and the text of the statement holds nothing of the input

### Requirement: Export the items of a query

`POST /exports/cis` SHALL write the items of a query, with its columns and
its sort order, as a CSV file (`format=csv`, the default) or an Excel file
(`format=xlsx`). It SHALL run the statement of the search without paging,
as the caller, and SHALL write the file as the rows come, without holding
it whole in memory. An export SHALL hold at most 100,000 items: a query
that finds more SHALL be refused (422) before the file starts.

#### Scenario: AC1 a CSV file imports again with no change

- **WHEN** a client exports the demo estate, class by class, as CSV with
  code headers (comma or semicolon) and the columns the CSV import knows,
  and sends the file to `POST /imports/cis`
- **THEN** every row is "unchanged"

#### Scenario: AC2 the Excel file

- **WHEN** a client exports items with every data type and hostile texts
  as `xlsx`
- **THEN** the file holds the six parts of the minimal set (content types,
  relationships, workbook, its relationships, styles, one sheet), every part
  is valid XML, texts are inline strings and never formulas, characters XML
  forbids are removed, numbers, true and false, dates and dates with a time
  (in UTC) are typed cells, and the header is bold, frozen and filtered

#### Scenario: AC3 100,000 rows

- **WHEN** a client exports 100,000 items as CSV and as Excel
- **THEN** each export ends within the time limit (60 seconds), the file is
  sent in many chunks, and the memory of the process does not grow with
  the number of rows; one more item gives 422

### Requirement: Safe files

A CSV cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage return
SHALL get a leading `'`, unless it is a number written with digits, spaces,
`.` and `,` only, or the client asks `raw=true`. The file name of
`Content-Disposition` SHALL hold only `cairn-`, a class code of plain
letters, digits and `_` (else `items`), the date and the extension.

#### Scenario: AC4 CSV injection and header injection

- **WHEN** items hold formulas, DDE calls, tabs, markup and control
  characters, and a query names a class with a line break, a quote or a
  path
- **THEN** the formula cells start with `'` (and come back as stored with
  `raw=true`), phone numbers and negative numbers stay as they are, the
  hostile class is refused with 422 and no header of the answer holds it

### Requirement: Export under tenancy, rights and the log of API calls

An export SHALL hold only what the caller may read: items, organizations,
contacts and linked items. Every role that reads SHALL be allowed to
export. The log of API calls SHALL keep each export (who and when, not the
content). At most 2 exports SHALL run at once in one API process; a third
SHALL get 429.

#### Scenario: AC5 another unit

- **WHEN** a caller of unit A exports every item with its contacts and
  linked items, a search for names of unit B and a search on the group, as
  CSV and as Excel
- **THEN** nothing of unit B shows, a shared server names only its links
  to unit A, and an administrator gets the items of unit B with the same
  query

#### Scenario: AC6 rights, log and limits

- **WHEN** a reader, a token with no role and a third export at once call
  the export
- **THEN** the reader gets the file, the token with no role gets 403, the
  third export gets 429 with `Retry-After`, the log of API calls holds
  each of them, and a reader that goes away gives the slot back

### Requirement: An item at a past date

`GET /cis/{ci_id}/state` SHALL give the item as it was at the time `at`,
read from its history in one statement as the caller: the version of the
item whose period holds `at` (its fields and attributes, with the names of
today for classes, organizations and product models), its relationships
at that time with the other item as it was then, and its identifiers at
that time. It SHALL give the version (`version`, `valid_from`, `valid_to`,
null for the current one) and its change set. When the item was deleted at
that time, it SHALL say so (`deleted_at`) and give no relationships. It
SHALL be 404 when the item did not exist at that time, or when the caller
could not read it at that time.

#### Scenario: AC1 three changes and a delete

- **WHEN** an item is created with a serial number and a relationship,
  renamed with one more identifier, given a criticality and another
  relationship, renamed with the serial number removed, then deleted
- **THEN** each time between these changes gives the name, criticality,
  relationships (with the name the other item had then) and identifiers of
  that time, the time of each line of the history gives the version of
  that line, and a time before the item is 404

#### Scenario: AC2 now and the future

- **WHEN** a caller asks for an item with no `at`, with today's date or
  with a time in the future
- **THEN** the answer has the fields, identifiers and relationships of
  `GET /cis/{ci_id}` and `GET /cis/{ci_id}/relationships`

### Requirement: The time of a past state

`at` SHALL be ISO 8601 with an offset or `Z`. A time without an offset
SHALL be UTC. A date alone SHALL be the end of that day in UTC
(23:59:59.999999). A `+` of an offset sent unencoded (a space) SHALL be
read as `+`. Anything else SHALL be 422.

#### Scenario: AC3 the same instant in any form

- **WHEN** a caller sends the same instant in UTC, with an offset of
  `+02:00`, with the `+` as a space, and without an offset in UTC
- **THEN** each answer is the same version, and `at` in the answer is that
  instant

### Requirement: The past follows the read scope of that time

The past state SHALL follow the history policies: a scoped caller SHALL
see an item only in the periods when it belonged to one of their
organizations, identifiers only as written while it did, and a
relationship only when its version was written while both ends did and
the other item belonged to one of their organizations at that time.

#### Scenario: AC4 an item that moved between units

- **WHEN** an item created in unit B moves to unit A, gets an identifier
  and a relationship to another item of unit A, that other item moves to
  unit B, and the item goes back to unit B
- **THEN** a product owner of unit A gets 404 for the times in unit B,
  sees the item for the times in unit A without the identifier written in
  unit B, sees the relationship only while the other item was in unit A,
  and no answer holds a name or an id of unit B; an administrator sees all
  of it

### Requirement: The cost of the period indexes

The state of one item SHALL read indexes only (no scan of a history
table), as the owner and as a scoped caller. The period indexes SHALL keep
an update of 2,000 items within 30 % (plus 1 second) of the same update
without them, on the large seed.

#### Scenario: AC5 plans and writes on the large seed

- **WHEN** the large seed gets ten versions per item
- **THEN** the plan of the state of one item reads the primary key of
  `ci_history` and an index of `ci_rel_history`, "every version valid at a
  time" reads `ci_history_period`, and the update of 2,000 items stays
  within the margin

### Requirement: A search at a past date

A query of the filter engine SHALL take the key `at`: a date (the end of
that day in UTC) or a date and time in ISO 8601 (UTC without an offset).
With `at`, the engine SHALL answer the whole query (class, field and
attribute tests, link tests, identifiers, text, columns, sort, total and
page) from the versions valid at that time, in one statement run as the
caller, with the values of the query read from its parameter only. A time
in the future SHALL give the same answer as no `at`. Contact tests,
`contact:<role>` columns and the field `last_seen_at` SHALL be refused at a
date (422) with a message that says they are not kept as of a date. A
value of `at` that is not one of these forms SHALL be refused (422) by the
API and by the database.

#### Scenario: AC1 the count of last month

- **WHEN** the count and the names of a class, of a link test, of an
  identifier test and of a text search are taken, then items are renamed,
  deleted, added and linked again, and that history is moved 40 days back
- **THEN** the same queries with `at` set to that day give the same counts
  and names, and without `at` they give those of today

#### Scenario: AC2 a link test of that date

- **WHEN** an instance ran on server A last month and runs on server C
  today
- **THEN** "servers that host an instance" as of last month gives A, and
  today gives C; the other end is tested with its name of that time

#### Scenario: AC3 a scoped caller at a date

- **WHEN** an item moves from unit B to unit A and back, and a user of
  unit A searches as of each time
- **THEN** they see the item only while it was in unit A, no total, link
  count, text search or column names an item, an identifier or a
  relationship of unit B, and an administrator sees all of them

#### Scenario: AC4 parts not kept at a date

- **WHEN** a query with `at` holds a contact test, a `contact:<role>`
  column or `last_seen_at`
- **THEN** the search, the check and the export answer 422 with "not kept
  as of a date"; a quality rule with `at` in its scope is refused

#### Scenario: AC5 hostile values

- **WHEN** `at` is not a date (text, SQL, a number, a list, year 0, year
  275000) or a hostile query is sent with `at`
- **THEN** the answer is 422 or a normal page, and the built statement
  holds no value of the query

### Requirement: The export at a past date

`POST /exports/cis` SHALL export a query with `at` as of that time, with
the same rules, in the log of API calls, with the date of `at` in the name
of the file.

#### Scenario: AC6 export of last month

- **WHEN** a user exports servers as of last month as CSV
- **THEN** the file holds the servers, identifiers and linked items of
  that day, its name is `cairn-server-<that day>.csv`, and the call is in
  the log of API calls

### Requirement: Cost of a page at a past date

A page at a past date SHALL stay under the time limit of a search on the
large seed with ten versions per item, as the owner and as a scoped
caller.

#### Scenario: AC7 plans on the large seed

- **WHEN** seven kinds of query (all items, a field, a name, a link test,
  three levels of link tests, text, identifier and link columns) run now,
  at a recent date and at an old date
- **THEN** each page takes less than 3 seconds (best of 3 runs); the owner
  reads the versions through the period index

### Requirement: A preview of a delete

`GET /cis/{ci_id}/delete-preview` and `POST /bulk/cis/delete` without
`apply` SHALL say what deleting the items does, and SHALL write nothing:
the number of items and a token of the set, the ids asked that are not
live items the caller may read, the items by class, the items the caller
may not delete with the reason, the relationships deleted with the items
by type and direction, the items that depend on them (those the caller may
read, with their highest criticality, and a count of the others), and a
count per kind of what else goes away, from a function each module
publishes (identifiers, contacts, software lists, open vulnerabilities,
linked records). The items SHALL be a list of ids (at most 2,000) or the
live results of a query of the filter engine (at most 2,000, without a
date). Everything SHALL run as the caller.

#### Scenario: AC1 the preview writes nothing (A preview of a delete)

- **WHEN** one item and a set of two linked items are previewed
- **THEN** no change set, version or delete is written, the relationships,
  the impact and the counts of contacts and identifiers are those of the
  items, and the relationship between the two items counts once

#### Scenario: AC2 nothing of other organizations (A preview of a delete)

- **WHEN** a scoped caller previews a shared server that hosts items of
  another unit, and sets with ids of that unit
- **THEN** the answers name nothing of the other unit, its items depend on
  the server only as a count, and its ids are only "missing"

### Requirement: A bulk delete, all or nothing

`POST /bulk/cis/delete?apply=true` SHALL delete every item of the set in
one statement and one change set with the reason, or none. A reason and
`expected_count` SHALL be required (422). When the live items of the set
are not `expected_count`, or their token is not `expected_token` when
given, nothing SHALL be deleted and the answer SHALL be 409. The triggers
SHALL check the `delete` right and the write scope of every item, also by
SQL as `cairn_scoped`; one refusal SHALL cancel the whole call (403). The
call SHALL be kept in the log of API calls with its change set.

#### Scenario: AC3 apply writes all, in one change set with the reason (A bulk delete, all or nothing)

- **WHEN** two items are deleted in bulk with a reason
- **THEN** both are deleted, with their relationships, in one change set
  with that reason, the log of API calls holds the call with that change
  set, and an item can be restored after

#### Scenario: AC4 a row the caller may not change cancels the whole call (A bulk delete, all or nothing)

- **WHEN** a product owner deletes an application of their unit and a
  shared server
- **THEN** the preview names the server with the reason, the apply answers
  403 and deletes nothing, and the same by SQL as `cairn_scoped` is refused
  with CMD03

#### Scenario: AC5 a set changed between preview and apply

- **WHEN** an item of the set is deleted and another one starts to match
  the query after the preview
- **THEN** the apply by ids, by query with the token, and by query with
  the old count each answer 409 and delete nothing

#### Scenario: AC6 2,000 items on the large seed

- **WHEN** 2,000 items of the large seed are previewed and deleted
- **THEN** each step stays well under the limit of the test (about 0.5 s
  and 5.5 s measured on PostgreSQL 16)

### Requirement: A preview of a bulk change

`POST /bulk/cis/update` without `apply` SHALL say what changing the items
does, and SHALL write nothing: the number of items and the token of the
set, the ids that are not live items the caller may read, the items whose
values change and those that have them already, the number of items per
field that changes, the old and new values of the first 50 items, the
items the caller may not change so with every reason (no right, outside
the write scope, a lifecycle change the rules do not allow, an attribute
or value the class does not take, a field managed by a source), and the
number of items that get the lock against the sources. The items SHALL be
named as for the bulk delete. The fields SHALL be the lifecycle, the
organization, the criticality, the product models and the attributes. A
value no item can take SHALL be refused for the whole call (422).
Everything SHALL run as the caller.

#### Scenario: AC1 the preview writes nothing (A preview of a bulk change)

- **WHEN** three items are previewed with a new lifecycle and criticality
- **THEN** no change set, version or claim is written, and the answer
  gives each item with its old and new values, the count per field, and
  the lock warning for three items

#### Scenario: AC2 nothing of other organizations (A preview of a bulk change)

- **WHEN** a scoped caller previews a change of ids of another unit, and
  of a query
- **THEN** the answers name nothing of the other unit, its ids are only
  "missing", and an organization the caller may not read is refused

### Requirement: A bulk change, all or nothing

`POST /bulk/cis/update?apply=true` SHALL change every item of the set
whose values change, in one statement and one change set with the reason,
or none. A reason and `expected_count` SHALL be required (422). When the
set changed since the preview, nothing SHALL be changed and the answer
SHALL be 409. The triggers SHALL check every rule of an edit of one item;
one refusal SHALL cancel the whole call. Each changed field SHALL get a
claim of `manual`. The call SHALL be kept in the log of API calls.

#### Scenario: AC3 apply writes all, in one change set with the reason (A bulk change, all or nothing)

- **WHEN** two items are changed in bulk with a reason
- **THEN** both get one version in one change set with that reason, each
  changed field a manual claim, and the log of API calls holds the call

#### Scenario: AC4 a row the caller may not change cancels the whole call (A bulk change, all or nothing)

- **WHEN** a product owner changes an application of their unit and a
  shared server
- **THEN** the preview names the server, the apply answers 403 and
  changes nothing, and the same by SQL as `cairn_scoped` is refused with
  CMD03

#### Scenario: AC5 rules of the items

- **WHEN** a lifecycle change the rules refuse, or a value of the wrong
  type, is asked for one item of the set
- **THEN** the preview names the item with the reason, and the apply
  answers 422 and changes nothing

#### Scenario: AC6 a field managed by a source

- **WHEN** a source ranks before edits by hand for a field of an item of
  the set
- **THEN** the preview names the item ("managed by the source"), the apply
  answers 422 and changes nothing; without that rule, the preview counts
  the item among those where a source gives the field

#### Scenario: AC7 a set changed between preview and apply

- **WHEN** an item of the set is deleted and another one starts to match
  the query after the preview
- **THEN** the apply by ids, by query with the token, and by query with
  the old count each answer 409 and change nothing

### Requirement: Copy an item

`POST /cis/{ci_id}/copy` SHALL make, in one statement, a new item with the
class, attributes, business criticality, product model and operating
system model of the item, the name given, the lifecycle `planned`, and the
organization given or else the one of the item, and the attribute values
given (`attrs`), which replace or add to the copied ones. It SHALL NOT copy
the identifiers, the attributes that a uniqueness rule of the class or of a
parent class covers (unless `attrs` gives them a value), the claims of the sources, the software lists, the
exposures, the linked records, `last_seen_at` or the history. The answer
SHALL give the id of the copy, the number of contacts and relationships
copied, and the attributes left out. In a copied relationship the copy
SHALL take the place of the item, in the same direction. Every write SHALL be checked by the
triggers as a normal create; one refusal SHALL cancel the whole copy. The
reason of the change set SHALL be the one given, else
`Copy of item <id>`.

#### Scenario: AC1 a server with links, contacts and a serial number

- **WHEN** a server with a serial number, an FQDN that a uniqueness rule
  covers, a criticality, a product model, a place in a datacenter, a
  symmetric link stored with the server as the target, a virtual machine
  running on it, and three contacts (one of an inactive person) is copied
  with its contacts and the types `located_in`, `connected_to` and
  `runs_on`
- **THEN** the copy has the class, criticality, product model and the
  other attributes, the lifecycle `planned`, no identifier and no FQDN
  (named in `left_out_attributes`), its own place and symmetric link (in
  the direction of the one of the server) but
  not the virtual machine, the two contacts of active people, and one
  version whose reason is `Copy of item <id>`; the server does not change

#### Scenario: AC1 without choices, and a place in a rack

- **WHEN** an item is copied without contacts and without types, and an
  enclosure placed at units 10 and 11 of a rack is copied with
  `located_in`
- **THEN** the first copy has no contact and no relationship and the
  reason given; the enclosure copy is in the rack, without a position

#### Scenario: AC1 a required attribute that must be unique

- **WHEN** an item whose required attribute a uniqueness rule covers is
  copied without a value for it, with the value of the item, and with a
  new value
- **THEN** the answers are 422, 409 and 201; the third copy has the new
  value and nothing is left out

#### Scenario: AC1 a symmetric type allowed in one direction

- **WHEN** a server is the target of a symmetric relationship whose rule
  allows only a datacenter as the source, and is copied with that type
- **THEN** the copy is the target of a new relationship from the
  datacenter

#### Scenario: AC2 errors cancel the whole copy

- **WHEN** the item does not exist, a relationship type is unknown, the
  name is empty, the name is taken under a uniqueness rule, or the item is
  deleted
- **THEN** the answer is 404, 422, 422, 409 and 422, and nothing is
  written

### Requirement: A copy follows the read and write scope

A copy SHALL read the item, its relationships and its contacts as the
caller: a hidden item SHALL be 404, a relationship to a hidden item SHALL
NOT be copied, and the copy SHALL go only to an organization the caller
may write.

#### Scenario: AC3 a user of one unit

- **WHEN** a user who writes unit A copies an item of unit B, copies an
  item of unit A that depends on an item of unit B, and copies an item into
  a shared organization they may only read and into unit B; and a
  read-only user copies an item
- **THEN** the answers are 404, 201 with no relationship copied, 403, 422
  and 403, and only the second copy exists

#### Scenario: AC3 contacts need the right to change the copy

- **WHEN** a user who may create but not change items of the class copies
  an item with its contacts, then without them
- **THEN** the answers are 403 and 201, and only the second copy exists

### Requirement: Templates of items

A template SHALL keep a name, a description, a class, an organization
(none: for every organization) and the values of a new item: lifecycle,
business criticality, product model, operating system and attributes,
each one optional. Its code SHALL be made by the server from the name and
SHALL never change, nor its class. A template SHALL NOT be an item: it is
in no list of items, search, report or uniqueness rule. The values SHALL
be checked against the data model on every write that sets them (a
concrete class that is not deprecated, a known lifecycle state and
criticality, models of a kind the class takes, attributes the class
defines with the right type, and no attribute of type `ci_ref`, whose
item id other readers may not see); a required attribute MAY be missing. A
template whose values no longer fit the data model SHALL be marked
`needs_fix` with the reason, and the list SHALL still answer.

#### Scenario: AC1 values are checked

- **WHEN** a template names an unknown class, an abstract class, an
  unknown lifecycle state, an attribute the class does not define, a
  value of the wrong type, a reference to an item, or a model of a kind the class does not take
- **THEN** the answer is 422 with the reason, and nothing is saved

#### Scenario: AC2 a model goes away

- **WHEN** the product model of a template is deleted
- **THEN** the template shows `needs_fix` with "unknown product model",
  and the list of templates still answers

### Requirement: Who manages and who reads templates

The database SHALL check every write of a template (403): an
administrator manages every template; a template for every organization
needs an administrator; a template of an organization needs a role that
may write, the right `create` on its class and write access to the
organization, for the old row and for the new organization. A read-only
role SHALL manage none. Every role SHALL read the templates for every
organization and those of the organizations it may read; with read
isolation, a template of another organization SHALL answer 404, as an
unknown one. Every write SHALL keep a version with its change set, and a
version SHALL be visible only to the readers of its organization.

#### Scenario: AC3 a writer of one unit

- **WHEN** a product owner of unit A saves a template for unit A, for
  unit B and for every organization
- **THEN** the first is saved, the two others are refused with 403, and
  unit B does not see the template of unit A

#### Scenario: AC4 the right on the class

- **WHEN** the role of a writer loses the right `create` on a class
- **THEN** the writer can no longer save or change templates of that
  class, and `may_change` is false

#### Scenario: AC5 a stale change

- **WHEN** a change sends a `row_version` that is no longer current
- **THEN** the answer is 409 and nothing changes

### Requirement: Owners and criticality in the impact and the dependencies

Each item of `GET /cis/{id}/impact` and of `GET /cis/{id}/dependencies`
SHALL have its `criticality` (null when not set) and its `owners`: the
people and teams with the role `owner`, by name, each with id, kind and
name. They SHALL be read as the caller, in the same statement: an owner the
caller may not read SHALL be left out, and an item of another organization
SHALL stay only counted (`hidden`), with no name and no owner.

#### Scenario: AC1 owners of the impacted items

- **WHEN** a person of unit A asks for the impact of a shared server
- **THEN** each impacted item of unit A lists its owners and its
  criticality
- **AND** an owner who is a person of unit B is not listed, and the items of
  unit B are only counted
