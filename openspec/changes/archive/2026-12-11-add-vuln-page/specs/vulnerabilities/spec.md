# Delta for vulnerabilities

## ADDED Requirements

### Requirement: Ranked by business impact

`GET /vulnerabilities` SHALL list the vulnerabilities with an open
exposure on the items the caller reads, in this order: known exploited
(CISA KEV) first, then the highest business criticality the exposed items
reach (themselves and what their failure impacts), then the EPSS score,
the CVSS score and the number of items. Each row SHALL carry the values
that give its place.

#### Scenario: AC1 critical service

- **WHEN** a CVE is on a host under a critical business service, and the
  same kind of CVE is on a host under nothing
- **THEN** the first ranks above the second

#### Scenario: AC1 known exploited

- **WHEN** a CVE is in the CISA KEV list
- **THEN** it ranks above the CVEs that are not, whatever they reach

#### Scenario: AC2 why

- **WHEN** a user reads the list
- **THEN** each row says why it has its rank ("Known exploited. Reaches a
  critical business service. 12 items.")

### Requirement: The rank follows the read scope

The reach SHALL be computed by the worker on the full graph and read
through a policy that needs both organizations. The CVE page SHALL name
only the items the caller reads and count the others.

#### Scenario: AC3 unit user

- **WHEN** a unit user reads a CVE whose items reach a critical service of
  another unit
- **THEN** the rank uses only the items they read, the CVE page shows a
  count of hidden items and names none, and an administrator sees the
  true rank

#### Scenario: AC4 organization filter

- **WHEN** an overseer chooses an organization
- **THEN** the list and its counts only hold the items of that
  organization (and of its sub-organizations)

### Requirement: The CVE page

`GET /vulnerabilities/detail?id=` SHALL give the record of a vulnerability
(named by its CVE id or an alias), what each feed says with the date of
its data, and the business services at risk, live.
`GET /vulnerabilities/exposed?id=` SHALL list the exposed items with their
owner, version and fixed version.

#### Scenario: AC6 Log4Shell end to end

- **WHEN** a user uploads an SBOM with log4j-core 2.14.1 on an application,
  the sample feed is imported and the user opens the CVE page
- **THEN** the page shows the application, its owner and the business
  service that depends on it

### Requirement: An item that comes back is matched again

The matcher SHALL take the items with a software list whose row changed
since its last run.

#### Scenario: Retired, then active again

- **WHEN** a retired or deleted item with a software list becomes active
  again
- **THEN** the next run of the matcher opens its exposures again

### Requirement: Fast on the size of the design

The ranked list of exposures SHALL answer quickly at the size of the design (about 200,000 open exposures).

#### Scenario: AC5 generated data

- **WHEN** the estate has about 200,000 open exposures
- **THEN** the ranked list answers within the time limit of the test
