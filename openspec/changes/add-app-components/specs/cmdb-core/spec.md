# Delta for cmdb-core

## ADDED Requirements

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

#### Scenario: AC3 impact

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

#### Scenario: AC5 large seed

- **WHEN** the large seed is loaded twice
- **THEN** it holds 40 components, each with its own Git URL, linked to
  instances, and the second load adds nothing
