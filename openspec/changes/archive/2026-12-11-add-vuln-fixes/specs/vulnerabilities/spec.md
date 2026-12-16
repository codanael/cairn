# Delta for vulnerabilities

## ADDED Requirements

### Requirement: Recommended upgrade

For each package version of an item with open vulnerabilities (not decided
not affected or false positive), Cairn SHALL give the version that fixes
the most of them, among the fixed versions the feeds give, the lowest
first. A version SHALL count as a fix of a vulnerability only when no range
of the feeds that count for the package holds it. Cairn SHALL never give
a version that a range of another vulnerability holds (one the feeds do
not name on the installed version). When the feeds give no fixed version,
the answer SHALL say so.

#### Scenario: AC1 upgrade

- **WHEN** an application has log4j-core 2.14.1 and the feeds give fixed
  versions for its four Log4Shell vulnerabilities
- **THEN** its page says "Upgrade to 2.17.1 fixes 4 vulnerabilities"

#### Scenario: AC1 no fixed version

- **WHEN** the feeds give no fixed version for the vulnerability of a
  package
- **THEN** no upgrade is given, and the page says no fixed version is known

#### Scenario: a fix broken again

- **WHEN** a later range of a vulnerability holds the fixed version of
  another one
- **THEN** that version is not given as the fix of both

#### Scenario: an upgrade that brings another vulnerability

- **WHEN** the first fixed version of a vulnerability is in a range of
  another vulnerability that the installed version does not have
- **THEN** that version is never given; the lowest version that no range
  of them holds is

### Requirement: Missing patches

An item SHALL miss an advisory of a vendor when the advisory delivers the
first fixed version above a version the item holds, for an open
vulnerability. `GET /patches` SHALL list the advisories with the number of
items that miss each; `GET /patches/items` the items that miss one.

#### Scenario: AC2 RHSA

- **WHEN** a RHEL 9 host has openssl-libs below the fixed version of
  CVE-2023-0286
- **THEN** its missing patches list RHSA-2023:0946
- **AND** a host at the fixed version misses none

#### Scenario: decided not affected

- **WHEN** a person decides the host is not affected by the vulnerability
- **THEN** the host no longer misses the advisory, and the count drops

### Requirement: Fixes follow the read scope

The fixes, the missing patches and every count SHALL cover only the items
the caller may read.

#### Scenario: AC3 read scope

- **WHEN** unit A and unit B both miss an advisory
- **THEN** a user of unit A sees one item and nothing of unit B
- **AND** an overseer of both sees both items
