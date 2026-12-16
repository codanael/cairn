# Delta for cmdb-core

## ADDED Requirements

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
