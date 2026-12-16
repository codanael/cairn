# Delta for vulnerabilities

## ADDED Requirements

### Requirement: Filters of the triage list

`GET /vulnerabilities` SHALL accept, each optional and combined with AND:
`service` (reaches a business service of at least this criticality),
`undecided` (exposures with no decision in force), `opened_since` (exposures
found on or after this UTC day), `epss_min` and `epss_max` (the EPSS score
in this range) and `feed` (named by this feed: a statement of the feed that
the vulnerability affects a package, not one that it does not). The counts
`total` and `items_exposed` SHALL follow every filter. A value out of range,
or `epss_min` above `epss_max`, SHALL answer 422.

#### Scenario: AC1 the quick filters

- **WHEN** a person asks for `service=critical`, `undecided=true` or
  `opened_since` a week ago
- **THEN** only the vulnerabilities that reach a critical business service,
  only the exposures with no decision, or only the exposures of the last 7
  days are listed and counted

### Requirement: My items in the ranked list

With `mine=true`, `GET /vulnerabilities` SHALL list only the items where the
caller's person or one of their teams is the owner, business owner,
technical owner or support team, in the same statement read as the caller.
It SHALL never bring an item of an organization the caller may not read,
and SHALL give an empty list to a caller who is no person of Cairn or with
sign-in off.

#### Scenario: AC2 my items only

- **WHEN** an editor of unit A asks for `mine=true`
- **THEN** only their items and those of their teams are listed
- **AND** an item of unit B is never listed, even when a team of the editor
  is its contact
