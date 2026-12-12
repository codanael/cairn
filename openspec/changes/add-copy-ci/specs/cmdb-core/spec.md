# Delta for cmdb-core

## ADDED Requirements

### Requirement: Copy an item

`POST /cis/{ci_id}/copy` SHALL make, in one statement, a new item with the
class, attributes, business criticality, product model and operating
system model of the item, the name given, the lifecycle `planned`, and the
organization given or else the one of the item. It SHALL NOT copy the
identifiers, the attributes that a uniqueness rule of the class or of a
parent class covers, the claims of the sources, the software lists, the
exposures, the linked records, `last_seen_at` or the history. The answer
SHALL give the id of the copy, the number of contacts and relationships
copied, and the attributes left out. Every write SHALL be checked by the
triggers as a normal create; one refusal SHALL cancel the whole copy. The
reason of the change set SHALL be the one given, else
`Copy of item <id>`.

#### Scenario: AC1 a server with links, contacts and a serial number

- **WHEN** a server with a serial number, an FQDN that a uniqueness rule
  covers, a criticality, a product model, a place in a datacenter, a
  symmetric link stored with the server as the target, a virtual machine
  running on it, and three contacts (one of an inactive person) is copied
  with its contacts and the types `located_in`, `connected_to` and
  `runs_on`
- **THEN** the copy has the class, criticality, product model and the
  other attributes, the lifecycle `planned`, no identifier and no FQDN
  (named in `left_out_attributes`), its own place and symmetric link but
  not the virtual machine, the two contacts of active people, and one
  version whose reason is `Copy of item <id>`; the server does not change

#### Scenario: AC1 without choices, and a place in a rack

- **WHEN** an item is copied without contacts and without types, and an
  enclosure placed at units 10 and 11 of a rack is copied with
  `located_in`
- **THEN** the first copy has no contact and no relationship and the
  reason given; the enclosure copy is in the rack, without a position

#### Scenario: AC2 errors cancel the whole copy

- **WHEN** the item does not exist, a relationship type is unknown, the
  name is empty, the name is taken under a uniqueness rule, or the item is
  deleted
- **THEN** the answer is 404, 422, 422, 409 and 422, and nothing is
  written

### Requirement: A copy follows the read and write scope

A copy SHALL read the item, its relationships and its contacts as the
caller: a hidden item SHALL be 404, a relationship to a hidden item SHALL
NOT be copied, and the copy SHALL go only to an organization the caller
may write.

#### Scenario: AC3 a user of one unit

- **WHEN** a user who writes unit A copies an item of unit B, copies an
  item of unit A that depends on an item of unit B, and copies an item into
  a shared organization they may only read and into unit B; and a
  read-only user copies an item
- **THEN** the answers are 404, 201 with no relationship copied, 403, 422
  and 403, and only the second copy exists
