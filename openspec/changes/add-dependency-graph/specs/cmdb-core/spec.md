# Delta for cmdb-core

## ADDED Requirements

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
