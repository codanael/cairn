# Delta for vulnerabilities

## ADDED Requirements

### Requirement: RPM versions

RPM versions SHALL compare as rpm does: epoch, then version, then release;
`~` sorts before everything, `^` after the end; numbers beat letters. A
version with no epoch SHALL be compared with the epoch of the bound of a
range.

#### Scenario: AC1 RPM order

- **WHEN** a test set of RPM versions (epoch, `~`, `^`, release) is keyed
- **THEN** the keys order as rpm does

### Requirement: The Red Hat CSAF VEX feed

Cairn SHALL import the CSAF VEX documents of Red Hat from the mirror, with
the incremental import of the other feeds, as one statement per CVE, rpm
name and product stream. Only the product streams named in the options of
the feed SHALL be loaded.

#### Scenario: AC4 streams

- **WHEN** a document names products of streams that are not in the options
- **THEN** no statement of those streams is loaded

#### Scenario: mirror job

- **WHEN** the mirror job runs for Red Hat
- **THEN** it writes a full set from the archive the first time, then the
  documents changed or deleted since the last run, calling only the Red Hat
  host

### Requirement: Only the vendor feed counts for its packages

For an rpm of Red Hat, only the statements of the Red Hat feed SHALL decide
whether a version is affected; NVD ranges reached through a CPE name SHALL
NOT count.

#### Scenario: AC2 fixed version

- **WHEN** a RHEL 9 package is below the fixed version of Red Hat
- **THEN** its item has an exposure
- **AND** at or above the fixed version it has none, even when the range of
  NVD holds the version

#### Scenario: AC3 not affected

- **WHEN** Red Hat says a package of a stream is not affected
- **THEN** no exposure is opened
- **AND** the CVE page shows the statement "not affected"
