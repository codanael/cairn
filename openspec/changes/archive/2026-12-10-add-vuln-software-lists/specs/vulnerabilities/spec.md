# Delta for vulnerabilities

## ADDED Requirements

### Requirement: SBOM upload

An item SHALL take a CycloneDX JSON file (versions 1.4, 1.5 and 1.6) as its
software list. Nested components SHALL be found. A component without a
readable purl SHALL be kept and counted as not identified.

#### Scenario: AC1 CycloneDX 1.4, 1.5 and 1.6

- **WHEN** a CycloneDX file of version 1.4, 1.5 or 1.6, with nested
  components and components without purl, is uploaded on an item
- **THEN** every component is listed on the item, the nested ones too, and
  the components without purl are counted as not identified

### Requirement: A new list replaces the old one

A new delivery of a source for the same subject SHALL replace its list. The
same file again SHALL change nothing.

#### Scenario: AC2 second upload and same file

- **WHEN** a second SBOM is uploaded on the same item, then the same file
  again
- **THEN** the item has the components of the second file only, and the
  last upload answers that nothing changed

### Requirement: Untrusted files are refused in plain words

A file that is not CycloneDX JSON, of another version, larger than 10 MiB,
with more than 50,000 components or nested too deep SHALL be refused with a
plain message, and SHALL write nothing.

#### Scenario: AC3 refusals

- **WHEN** an SPDX file, a CycloneDX 1.2 file, a file of 11 MiB, a file with
  50,001 components or a file nested too deep is uploaded
- **THEN** the answer is 422 (413 for the size) with a message that says
  why, and no list or run is written

### Requirement: Pushed lists reach the items that hold the hash

A source SHALL send records of the type `sbom` (or `packages`) whose subject
is an item (by identifiers) or an artifact hash. The list SHALL reach every
item that holds the hash. A record that no item matches SHALL wait in the
review queue and SHALL create no item.

#### Scenario: AC4 push source

- **WHEN** a push source sends an `sbom` record with an image digest that an
  item holds, and one with a digest that no item holds
- **THEN** the first item gets the list, the second record waits in the
  review queue as unmatched, and no item is created; when an item gets the
  digest later, the next run gives it the list

### Requirement: Writes and reads follow the rights and the scope

An upload SHALL need the class right `update` on the item and the write
scope of its organization. A unit SHALL see no list, component or package
count of another unit.

#### Scenario: AC5 rights and tenancy

- **WHEN** a read-only user or a user without write scope uploads, and a
  user of unit A reads the software of unit B
- **THEN** the upload gets 403, and unit A sees no list, no package and no
  count of unit B

### Requirement: Below version

`GET /software/installs` with `below` SHALL list the items that have a
version lower than `below` in the order of the scheme, and the versions
that cannot be compared as "to check".

#### Scenario: AC6 log4j-core below 2.15.0

- **WHEN** one item has log4j-core 2.14.1, another 2.17.1, and the installs
  below 2.15.0 are asked
- **THEN** the first item is listed and the second is not
