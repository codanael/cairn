# Delta for vulnerabilities

## ADDED Requirements

### Requirement: Licences of SBOM components

When an SBOM is loaded, Cairn SHALL keep, per component, what its
`licenses` say: the SPDX id, else the SPDX expression, else the licence
name, at most 20 per item, each at most 200 characters. The licences SHALL
be data of the list: a caller SHALL see only the licences of the lists they
may read. The Software page SHALL show the licences of each package and
version, and SHALL filter the packages by a licence, also when it is an id
inside an expression, case not counted. The SBOMs loaded before this change
SHALL get their licences without a new upload.

#### Scenario: AC2 licences on the packages

- **WHEN** an SBOM gives log4j-core with the licence `Apache-2.0` and a
  component with the expression `MIT OR Apache-2.0`
- **THEN** the components of the item and the packages of the Software page
  show these licences, and the filter `MIT` finds only the second package

#### Scenario: a unit sees only its licences

- **WHEN** unit B uploads an SBOM that gives a package a licence, and unit A
  has the same package with another licence
- **THEN** unit A sees only its own licence on the package, in the filter
  and in the list of licences; an overseer sees both

#### Scenario: SBOMs loaded before

- **WHEN** the migration runs on lists loaded before it
- **THEN** their items get the licences of the same document, and the time
  and the person of the delivery do not change
