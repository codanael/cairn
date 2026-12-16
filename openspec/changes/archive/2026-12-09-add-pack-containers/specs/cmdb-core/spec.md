# Delta for cmdb-core

## ADDED Requirements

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

#### Scenario: AC2 rules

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

#### Scenario: AC5 large seed

- **WHEN** the large seed is loaded twice
- **THEN** the counts are as above, and the second load adds nothing
