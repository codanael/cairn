# Delta for cmdb-core

## ADDED Requirements

### Requirement: Failing a cluster

The impact evaluation SHALL treat a failed cluster as losing all its member hosts. The single points of failure
report SHALL also list application and database instances with no live host or cluster as `unknown`.

#### Scenario: Review failed cluster

- **WHEN** a cluster CI fails
- **THEN** the instances running on it are `stops` or `keeps_working` from their HA data, not `unknown`

#### Scenario: Review deleted host

- **WHEN** the only host of an instance is deleted
- **THEN** the report lists the instance as `unknown`
