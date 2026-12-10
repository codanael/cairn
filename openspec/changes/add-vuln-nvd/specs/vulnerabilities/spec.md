# Delta for vulnerabilities

## ADDED Requirements

### Requirement: The NVD feed

Cairn SHALL import the CVE records of NVD from the mirror (pages of the NVD
API 2.0), with the same incremental import as the other feeds: a file is
read once, and a record whose hash did not change, or that is older than
the one loaded, writes nothing.

#### Scenario: AC3 full set then window

- **WHEN** a full set of sample pages is imported, then a "modified"
  window
- **THEN** the window writes only the CVEs that changed, and an older copy
  of a record does not come back

#### Scenario: AC4 scale

- **WHEN** a generated full set of 300,000 records is imported for the
  first time (in a check run: 20,000 records of the same shape, the time
  extrapolated per record)
- **THEN** it ends within the time and memory limits of the test

#### Scenario: mirror job

- **WHEN** the mirror job runs for NVD
- **THEN** it writes a full set the first time and a window of modified
  CVEs after, waits between calls as NVD asks, and sends the API key only to
  the host of the API

### Requirement: NVD over OSV

The summary, dates and links of a CVE SHALL come from NVD when NVD has the
CVE. The CVSS data SHALL come from NVD when NVD has a metric (3.x, then
4.0, then 2.0; NVD's own before the one of the numbering authority), else
from OSV. Statements stay per feed.

#### Scenario: AC1 record from NVD

- **WHEN** OSV and NVD both have a CVE
- **THEN** its summary and CVSS come from NVD
- **AND** an advisory that only OSV knows keeps its own

### Requirement: Matching by CPE

A package with a CPE product, and an item with a `cpe` or `purl`
identifier, SHALL be matched with the statements of NVD for that product.
A match by CPE SHALL be marked less exact and SHALL be left out with the
status filter `exact`.

#### Scenario: AC2 software item

- **WHEN** a `software` item has a CPE identifier with a version in an NVD
  range
- **THEN** it has an exposure, marked less exact

#### Scenario: no version

- **WHEN** the CPE identifier has no version and the item has no attribute
  `version`
- **THEN** the exposure is "to check", never "safe"
