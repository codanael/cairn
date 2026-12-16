# Delta for cmdb-core

## ADDED Requirements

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
