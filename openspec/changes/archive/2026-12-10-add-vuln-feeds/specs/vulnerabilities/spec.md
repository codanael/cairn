# Delta for vulnerabilities

## ADDED Requirements

### Requirement: Import from the mirror

An import SHALL read the manifest of a feed folder in the mirror and apply
the files it has not applied yet, in order, each checked against its size
and sha256. It SHALL create vulnerabilities, aliases and ranges of affected
versions. The same import again SHALL write nothing.

#### Scenario: AC1 sample files

- **WHEN** the feeds are imported from a folder of sample files (OSV JSON,
  the CISA KEV JSON file, an EPSS CSV file), then imported again
- **THEN** the CVEs, their aliases and their ranges are there, and the
  second import applies no file and changes no row; reading the files again
  changes no row either (same hashes)

### Requirement: Changed and withdrawn advisories

A changed advisory SHALL replace its ranges. A withdrawn advisory SHALL lose
its statements, and a vulnerability that only withdrawn documents name SHALL
be marked withdrawn.

#### Scenario: AC2 change and withdrawal

- **WHEN** an advisory comes again with other ranges, then another one comes
  withdrawn
- **THEN** the first has only its new ranges, and the CVE of the second is
  marked withdrawn and has no range

### Requirement: Advisories join the CVE

An OSV advisory with a CVE alias SHALL write its statements on the CVE
row, and its own id SHALL be an alias of that row.

#### Scenario: AC3 alias

- **WHEN** KEV adds CVE-2021-44228, then OSV brings GHSA-jfh8-c2jp-5v3q
  with the alias CVE-2021-44228
- **THEN** there is one row CVE-2021-44228, with the KEV dates and the
  ranges of the advisory, and GHSA-jfh8-c2jp-5v3q is its alias

### Requirement: KEV and EPSS

KEV SHALL set the date added, the due date and the ransomware flag of a
CVE, and clear them when the CVE leaves the list. EPSS SHALL write a score
only when it changed.

#### Scenario: AC4 KEV and EPSS

- **WHEN** a KEV file without one of the CVEs, and an EPSS file of the next
  day with one changed score and one new CVE, are imported
- **THEN** the CVE that left KEV has no KEV dates, and only the changed and
  the new EPSS rows are written

### Requirement: A stopped import goes on

An import that stops SHALL leave the files it applied noted, and the next
import SHALL go on from the next file.

#### Scenario: AC5 killed import

- **WHEN** the worker is killed while it reads the second file of a feed,
  and its job is taken back
- **THEN** the next import does not read the first file again and applies
  the second

### Requirement: Only the mirror

The import SHALL call no host but the mirror. The mirror job SHALL call no
host but the feeds and the mirror, and send the token of the mirror only to
the mirror. A redirect SHALL not be followed.

#### Scenario: AC6 hosts

- **WHEN** the feeds are mirrored to an HTTP repository and imported from it
- **THEN** every connection goes to the configured hosts only

### Requirement: Untrusted feed files

A document that cannot be read (not JSON, too deep, too large, no id, no
modified time, a value the database refuses) SHALL be counted as failed and
reported with its reason, and the import SHALL go on. Unknown fields SHALL
be ignored.

#### Scenario: Bad documents

- **WHEN** a zip of OSV documents holds broken, too deep and incomplete
  documents next to good ones
- **THEN** the good ones load, the others are counted and listed with their
  reason, and the import ends as done

### Requirement: Feeds page

Every role SHALL read the feeds (state, date of the data, last import) and
their imports. Only an administrator SHALL turn a feed on or off.

#### Scenario: Feeds page

- **WHEN** a reader opens the Feeds page, and a product owner tries to turn
  a feed off
- **THEN** the reader sees the feeds and their imports, and the product
  owner gets 403; an administrator turns it off
