# Delta for cmdb-core

## ADDED Requirements

### Requirement: Typed attributes of relationship types

A relationship type SHALL declare attributes in `cmdb.rel_attr_def`: a code, a label, a type, the values of an `enum`,
the list of a `lookup`, whether it is required, and a help text. The types SHALL be those of the attributes of
classes except `ci_ref`. The codes of the columns of the CSV import of relationships SHALL be reserved. Only an
administrator SHALL add or change a definition (CMD03, 403); the code and the relationship type SHALL never change; a
new type SHALL fit every live value, and an attribute SHALL become required only when every live relationship of the
type has a value (CMD01, 422, naming up to 3 relationships). Every change SHALL be kept in `metamodel.history` with
the kind `rel_attribute`. A lookup list that a relationship attribute uses SHALL NOT be deleted.

#### Scenario: AC1 seed and definitions

- **WHEN** a client reads `GET /metamodel` and `GET /classes/application_instance/relationship-rules` after the
  migrations
- **THEN** the type `data_flow` has the attributes `direction`, `port` and `protocol` (a lookup of the list
  `protocol`), the type `cabled_to` has `source_port`, `target_port` and `cable`, a rule of `data_flow` gives its
  attributes with the values of the list, a type without attributes has no `attributes` key in the metamodel, and the
  version of the metamodel is still 0

#### Scenario: AC2 administrators define, the rules keep the values valid

- **WHEN** a product owner and an administrator add an attribute `port` to `runs_on`, and the administrator then adds
  it again, adds a `ci_ref` attribute, a reserved code, a lookup without a list, makes `port` required while a
  relationship has no port, then after giving it one, changes its type to `bool`
- **THEN** the product owner gets 403; the administrator gets 201, then 409, 422, 422, 422, 422 naming the
  relationship, then 200, then 422; a new relationship without a port is refused; the history has the changes of
  `runs_on.port` with their change set; deleting the list `protocol` is refused naming `data_flow.protocol`

### Requirement: Values of the attributes of a relationship

The database SHALL check the attributes of a relationship on every write that changes them: no attribute its type
does not define, every value of its type (as `cmdb.attr_value_ok`), every required attribute present (CMD01, 422). A
change of the attributes SHALL be an update of the relationship: the `link` right on the class of either end and the
write scope of the relationship (CMD03, 403), a version in its history with the diff `attrs.<code>`, and a new
`row_version`. `PATCH /relationships/{rel_id}` SHALL take a merge patch of the attributes (null removes a key) and an
optional `row_version` (409 when it is not the current one); a deleted or hidden relationship SHALL be 404.
`GET /cis/{id}/relationships` SHALL give the attributes and the `row_version` of each relationship, and the edges of
`GET /cis/{id}/graph` between two items the caller may read SHALL give the attributes of their relationship when it has
some.

#### Scenario: AC3 values, merge patch and history

- **WHEN** a client creates data flows with an unknown attribute, a port as text, an unknown protocol and an unknown
  direction, then a valid one; changes its port and removes its direction with `row_version` 1; sends `row_version` 1
  again; sends the same port again; deletes it and changes it
- **THEN** the four first are refused with 422; the valid one keeps its values; the change gives `row_version` 2 and
  the history of the item shows `attrs.port` and `attrs.direction`; the stale one gets 409; the same value writes no
  version; the deleted one gets 404

#### Scenario: AC4 rights and tenancy

- **WHEN** a caller with the `rssi` role changes the attributes of a data flow; a product owner of unit A changes a
  relationship between an item of unit A and the shared infrastructure, then one of unit B and one between units A
  and B; a product owner of unit B writes a value on a relationship of unit B
- **THEN** the first is refused with 403; the product owner of unit A changes the first, gets 404 for the others, and
  never reads the value of unit B in the relationships, history or graph of a shared item

#### Scenario: AC5 graph

- **WHEN** a `depends_on` type has an attribute `port` and an application instance depends on a database instance with
  the port 5432, another one without a port
- **THEN** the impact graph of the database gives the edge to the first with `attrs` `{"port": 5432}` and the edge to
  the second without `attrs`

### Requirement: Attributes in the CSV import of relationships

The CSV import of relationships SHALL read the columns after the five fixed ones as attribute codes of the type of
each row, as cells are read for items (a lookup by its code or its label, a decimal comma in files separated by `;` or
tab). An unknown attribute, a value that does not fit or a missing required attribute SHALL be an error of the row. A
live relationship SHALL get the values of its row (an empty cell changes nothing): `update` when one changes, with
the rights of a new relationship, else `unchanged`.

#### Scenario: AC6 CSV import

- **WHEN** a file gives a data flow with an unknown protocol and one with a port `many`, then a file with valid values
  (the protocol by its label), then the same file with a new port and an empty protocol, then a file with a column
  `colour`
- **THEN** the first has 2 errors; the second creates 2 relationships with their values; the third updates 1 (the
  protocol kept) and leaves 1 unchanged; the fourth is refused with 422
