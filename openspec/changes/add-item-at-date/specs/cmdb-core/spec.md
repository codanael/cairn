# Delta for cmdb-core

## ADDED Requirements

### Requirement: An item at a past date

`GET /cis/{ci_id}/state` SHALL give the item as it was at the time `at`,
read from its history in one statement as the caller: the version of the
item whose period holds `at` (its fields and attributes, with the names of
today for classes, organizations and product models), its relationships
at that time with the other item as it was then, and its identifiers at
that time. It SHALL give the version (`version`, `valid_from`, `valid_to`,
null for the current one) and its change set. When the item was deleted at
that time, it SHALL say so (`deleted_at`) and give no relationships. It
SHALL be 404 when the item did not exist at that time, or when the caller
could not read it at that time.

#### Scenario: AC1 three changes and a delete

- **WHEN** an item is created with a serial number and a relationship,
  renamed with one more identifier, given a criticality and another
  relationship, renamed with the serial number removed, then deleted
- **THEN** each time between these changes gives the name, criticality,
  relationships (with the name the other item had then) and identifiers of
  that time, the time of each line of the history gives the version of
  that line, and a time before the item is 404

#### Scenario: AC2 now and the future

- **WHEN** a caller asks for an item with no `at`, with today's date or
  with a time in the future
- **THEN** the answer has the fields, identifiers and relationships of
  `GET /cis/{ci_id}` and `GET /cis/{ci_id}/relationships`

### Requirement: The time of a past state

`at` SHALL be ISO 8601 with an offset or `Z`. A time without an offset
SHALL be UTC. A date alone SHALL be the end of that day in UTC
(23:59:59.999999). A `+` of an offset sent unencoded (a space) SHALL be
read as `+`. Anything else SHALL be 422.

#### Scenario: AC3 the same instant in any form

- **WHEN** a caller sends the same instant in UTC, with an offset of
  `+02:00`, with the `+` as a space, and without an offset in UTC
- **THEN** each answer is the same version, and `at` in the answer is that
  instant

### Requirement: The past follows the read scope of that time

The past state SHALL follow the history policies: a scoped caller SHALL
see an item only in the periods when it belonged to one of their
organizations, identifiers only as written while it did, and a
relationship only when its version was written while both ends did and
the other item belonged to one of their organizations at that time.

#### Scenario: AC4 an item that moved between units

- **WHEN** an item created in unit B moves to unit A, gets an identifier
  and a relationship to another item of unit A, that other item moves to
  unit B, and the item goes back to unit B
- **THEN** a product owner of unit A gets 404 for the times in unit B,
  sees the item for the times in unit A without the identifier written in
  unit B, sees the relationship only while the other item was in unit A,
  and no answer holds a name or an id of unit B; an administrator sees all
  of it

### Requirement: The cost of the period indexes

The state of one item SHALL read indexes only (no scan of a history
table), as the owner and as a scoped caller. The period indexes SHALL keep
an update of 2,000 items within 30 % (plus 1 second) of the same update
without them, on the large seed.

#### Scenario: AC5 plans and writes on the large seed

- **WHEN** the large seed gets ten versions per item
- **THEN** the plan of the state of one item reads the primary key of
  `ci_history` and an index of `ci_rel_history`, "every version valid at a
  time" reads `ci_history_period`, and the update of 2,000 items stays
  within the margin
