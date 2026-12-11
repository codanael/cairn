# Delta for web-ui

## ADDED Requirements

### Requirement: Licences on the software screens

The Software section of the item page and the Software page SHALL show a
"Licences" column when a row names a licence. The page of a package SHALL
say its licences, or that no SBOM gives one. The Software page SHALL have a
licence filter that offers the licences seen.

#### Scenario: filter by licence

- **WHEN** a user writes `MIT` in the licence filter
- **THEN** only the packages whose components name MIT stay, and the page
  says which licence it filters on

### Requirement: Clear texts in the Fixes section

When the feeds give fixed versions for the vulnerabilities of a package but
no upgrade is recommended, the Fixes section SHALL say that each known fixed
version brings another known vulnerability or is still affected, and that
no single version fixes them. When open vulnerabilities come only from
packages listed without a version, it SHALL NOT say that no package has an
open vulnerability: it SHALL say that they come from packages without a
version and that no upgrade can be computed.

#### Scenario: open vulnerabilities from packages without a version

- **WHEN** an item has 1 open vulnerability, from a package listed without a
  version
- **THEN** the Fixes section says "This item has 1 vulnerability open, but
  none comes from a package with a known version"
