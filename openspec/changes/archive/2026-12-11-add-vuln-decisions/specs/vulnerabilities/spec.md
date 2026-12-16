# Delta for vulnerabilities

## ADDED Requirements

### Requirement: Decisions on a vulnerability

A person who may update an item (the class right `update` and write access
to its organization) SHALL be able to record a decision on a vulnerability
for that item: `not_affected` (with a justification of the CycloneDX VEX
list), `false_positive`, `mitigated`, `risk_accepted` or `confirmed`, with a
note. The decision in force for an item and a vulnerability SHALL be the
newest one that is not revoked and not expired, made while the item was in
its organization of now. A decision SHALL never be changed or deleted, only
revoked.

#### Scenario: AC1 not affected

- **WHEN** a person records "not affected" with a justification on an item
- **THEN** the item leaves the open lists (item page, CVE page, exposed
  items, ranked list) and the rank and counts; the filter `decision`
  (`dismissed` or `all`) shows it again; the exposure period does not
  change

#### Scenario: AC2 accepted risk

- **WHEN** a person records "risk accepted" without an end date, or with
  one in the past or more than one year away
- **THEN** it is refused with a plain message
- **WHEN** it has an end date
- **THEN** the item stays in the lists, after the others; after the end
  date the exposure counts as open again

#### Scenario: AC3 only revoked

- **WHEN** anyone (also the owner of the database) changes or deletes a
  decision
- **THEN** it is refused; a decision is revoked once, and the history lists
  every decision with who made it and when, who revoked it and when, and
  its state (in force, replaced, expired, revoked)

#### Scenario: AC4 rights

- **WHEN** a user without write access to the organization of an item, or
  without the right to update it, records or revokes a decision
- **THEN** the answer is 403 and nothing is written, also when the other
  items of the same call pass; an item the user may not read is 404

### Requirement: Exposure over time

`GET /vulnerabilities/trend` SHALL give, per day, the open exposures of the
organizations the caller reads (or of the one chosen), by severity, with
the known exploited ones, the ones decided "not affected" or "false
positive" apart, and those opened and closed that day.

#### Scenario: AC5 trend per unit

- **WHEN** a unit user reads the trend
- **THEN** it counts only the exposures of the organizations the unit reads;
  an overseer counts every organization it reads

### Requirement: Matching by CPE from the lists

The CPE name of a component in a software list SHALL be matched only for
the items that list reaches. The CPE product kept on a package with a purl
SHALL NOT be matched.

#### Scenario: one unit's CPE name

- **WHEN** unit A uploads an SBOM that gives a package a wrong CPE name,
  then unit B uploads the same package with no CPE name
- **THEN** unit A's item is matched by its CPE name (less exact), and unit
  B's item is not
