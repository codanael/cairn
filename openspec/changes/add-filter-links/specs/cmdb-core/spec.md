# Delta for cmdb-core

## ADDED Requirements

### Requirement: Link tests in filters

A condition of a query SHALL be able to be a link test
`{"rel", "direction", "where", "link", "count"}`: true when the item has
relationships of the type `rel` in the direction (`out`: the item is the
source; `in`: the target; both ends for a symmetric type) whose item at the
other end matches `where` and whose attributes match `link`. Without
`count`, at least one; with `count`, their number compared with a whole
number from 0 to 10,000. Link tests SHALL nest 3 levels deep at most, and a
`link` filter SHALL hold only groups and attributes of the relationship.

#### Scenario: AC1 servers that run an application owned by team X

- **WHEN** a client searches servers with a link test `runs_on` in, whose
  VM runs an instance (`runs_on` in) contained in an application
  (`contains` in) with the contact test owner of team X with `members`
- **THEN** the answer is the servers that host the applications owned by
  team X or by one of its people on the demo estate, and nothing else

#### Scenario: AC2 applications with no instance

- **WHEN** a client searches applications with `not` of the link test
  `contains` out, or with `count` equal to 0
- **THEN** the answer is the applications without an instance; other
  counts (`ge 2`, `lt 1`...) and a filter on the attributes of the
  relationship (`link`) find the right items

### Requirement: Contact tests and identifier fields

A contact test `{"contact": <role>, "party": <id>, "members": true}` SHALL
be true when that person or team has that role on the item; without
`party`, any contact with the role; with `members`, also a person of the
team. A field `identifier:<kind>` SHALL compare the normalized value for
`eq`, `ne` and `in`, and parts without case for `contains`, `starts_with`
and `ends_with`; as a column it SHALL give the values as written, and it
SHALL sort.

#### Scenario: AC3 contacts and identifiers

- **WHEN** a client searches by a role and a team, and by a host name or a
  serial number written in another case or form
- **THEN** the items found are those with the contact, or with the
  identifier once normalized, and the fields of a class list the kinds of
  identifier

### Requirement: Links under tenancy and hostile input

A link, a contact or an identifier of an item that the caller may not read
SHALL NOT match, SHALL NOT be counted, and SHALL NOT show in the items, the
total, the sort order, the cells or the errors. Relationship type codes,
directions, counts, contact roles, parties, kinds of identifier and nested
link groups SHALL follow the safety rules of ADR 0052.

#### Scenario: AC4 another unit

- **WHEN** a caller of unit A searches by a link to an item of unit B, a
  count of such links, a contact of unit B, an identifier of an item of
  unit B, or sorts by an identifier
- **THEN** nothing of unit B matches or shows, and an administrator finds
  the same items with the same queries

#### Scenario: AC5 hostile input and cost guards

- **WHEN** quotes, comment signs, `$1`, long strings and wrong types are
  sent in every new position, and a query nests link tests 4 levels deep,
  puts a link test inside `link`, or passes 50 conditions
- **THEN** the answer is 422 (CMD01 in the database) or a normal result,
  never 500, the statement holds nothing of the input, a 3-level link test
  runs, and on the large seed each page stays under the time limit as the
  owner and as a scoped caller
