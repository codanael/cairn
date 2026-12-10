# Delta for vulnerabilities

## ADDED Requirements

### Requirement: CVSS 3 base score

The import SHALL compute the base score of a CVSS 3.0 or 3.1 vector as
the FIRST specification says, Roundup included. A broken vector SHALL give
no score. A CVSS 4.0 vector SHALL be kept with no score.

#### Scenario: Official examples

- **WHEN** an advisory has the vector
  `CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H`
- **THEN** its score is 10.0 and its severity is critical

### Requirement: Only the owner changes a software list

Anyone who can read a software list SHALL be able to read its items. Only
a user who can write in the list's organization (or an administrator)
SHALL add, change or remove the list, its items and its links to items.

#### Scenario: Other unit

- **WHEN** a user of unit A tries to change or remove a list of unit B
- **THEN** no row changes

### Requirement: Match per version

Cairn SHALL match each distinct package version once against the ranges
of the feeds. A version with no key, a range that cannot be read, or a
statement with no range SHALL give "to check", never "not affected".

#### Scenario: AC1 log4j

- **WHEN** an application lists log4j-core 2.14.1
- **THEN** it has an open exposure to CVE-2021-44228; with 2.17.1 it has
  none

#### Scenario: AC4 to check

- **WHEN** an item has a version Cairn cannot read
- **THEN** its exposure is "to check"

### Requirement: Exposure periods

An exposure SHALL be one period per item and CVE, with an open date and a
close date and reason (`fixed`, `removed`, `item_gone`, `feed`,
`list_gone`). A daily snapshot SHALL count open exposures per
organization, severity and KEV.

#### Scenario: AC2 fixed then back

- **WHEN** a new SBOM brings the fixed version, then the old version again
- **THEN** the first period is closed with `fixed`, and a new period opens

#### Scenario: AC3 new advisory

- **WHEN** a new advisory names a package already in the estate
- **THEN** exposures open after the import, with no upload

#### Scenario: AC5 retired item

- **WHEN** an item is retired
- **THEN** it has no open exposure after the next match

### Requirement: Matching is queued

A feed import or a change of a software list SHALL queue at most one
`vuln.match` job at a time. An hourly sweep and a weekly full check SHALL
catch what was missed.

#### Scenario: One job

- **WHEN** several lists change before the worker runs
- **THEN** one `vuln.match` job is waiting

### Requirement: Vulnerabilities of an item

`GET /cis/{ci_id}/vulnerabilities` SHALL list the exposures of the item,
and with `include=dependencies` those of what it depends on that the user
can read, and the number of hidden ones.

#### Scenario: AC6 image by digest

- **WHEN** an image SBOM is pushed by digest and an application instance
  uses the image
- **THEN** the instance shows the exposure with `include=dependencies`

#### Scenario: AC7 isolation

- **WHEN** a user of unit A reads exposures
- **THEN** no exposure of unit B is there; an overseer sees both

#### Scenario: AC8 scale

- **WHEN** 100,000 installs and more than 2 million ranges are matched
- **THEN** the full match, the exposure update and the read stay within
  the time limits of the scale test
