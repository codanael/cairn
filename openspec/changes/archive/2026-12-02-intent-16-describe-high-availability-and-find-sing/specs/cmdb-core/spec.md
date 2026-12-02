# Delta for cmdb-core

## ADDED Requirements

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
