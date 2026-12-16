# Delta for cmdb-core

## ADDED Requirements

### Requirement: Rack and power classes

The metamodel SHALL have, as data, the places `rack` (with a required height in units) and `enclosure`, under
`location`, and an abstract `power_device` with `power_source` (kind from the lookup list `power_source_kind`) and
`pdu`. The type `located_in` SHALL have the attributes `position_u` and `height_units`; a type `powered_by` SHALL have
the attribute `outlet`, flow impact to its source, and combine its providers as alternatives (`any_of`).

#### Scenario: AC1 classes and types

- **WHEN** a client reads the classes and the metamodel, and creates a rack without a height and a UPS
- **THEN** the paths are `ci.location.rack`, `ci.location.enclosure` and under `ci.power_device`, the rack is refused
  (422), the UPS is created, and the types have their attributes

### Requirement: Units of a rack

A rack SHALL be located in a room, a floor, a building or a datacenter, and an enclosure in a rack. An item located in
a rack MAY have a position: the units it takes (`position_u` to `position_u + height_units - 1`) SHALL be inside the
rack and taken by no other live item of it; a position in a place that is not a rack, a height without a position and
a unit below 1 SHALL be refused (CMD01, 422), naming the item that takes the units. A rack SHALL NOT get lower than
the items it holds.

#### Scenario: AC2 units

- **WHEN** a client places a server in units 10-11 of a 42-unit rack, then a switch in unit 11, in units 42-43, in unit
  0, with a height only, then in unit 12; a PDU with no position; moves the server to unit 20 and back to 11; lowers
  the rack to 20 then 21; puts an enclosure in units 1-8 with a blade in it
- **THEN** unit 11, units 42-43, unit 0, the height only, the move back and the height 20 are refused; the others
  succeed; the blade reads the location path room, rack, enclosure

### Requirement: Units kept over every organization

The units taken SHALL be kept by the key table `cmdb.rack_unit` (primary key rack and unit), written by triggers only,
with no SECURITY DEFINER function, so that a caller who may not read an item SHALL NOT take its units, nor make the
rack lower than it; the message SHALL NOT name a hidden item. A placement and a change of the height of one rack SHALL
take turns (an advisory lock per rack, taken before the height is read).

#### Scenario: AC6 two transactions at the same time

- **WHEN** one transaction makes a rack lower and, before it commits, another places an item above the new height; two
  transactions place items in the same unit; one places an item and another makes the rack lower under it
- **THEN** each second transaction waits for the first and is then refused (CMD01)

#### Scenario: AC7 a hidden item

- **WHEN** a product owner of unit A places an item in units a hidden item of unit B takes, and makes the rack lower
  than it, then uses free units and a height that keeps it
- **THEN** the first two are refused (422) without naming the item of unit B, and the others succeed; an administrator
  is told the names of both items

#### Scenario: AC8 keys follow the relationships

- **WHEN** an item is moved in its rack, its link is deleted, an item is deleted, and an item goes to another rack
- **THEN** the units it left are free and only the units taken are kept

### Requirement: Impact of power and places

A failed power provider SHALL impact what it powers; with two providers, the item SHALL be degraded while one works
and down when both fail. A failed room SHALL impact the items in its racks, and the HA outcome SHALL take them into
account.

#### Scenario: AC3 power and impact

- **WHEN** a server in a rack of a room is powered by two PDUs fed by one UPS and runs an instance with HA mode `none`
- **THEN** the impact of one PDU gives the server as degraded, of the UPS as down, and of the room as down via two
  `located_in` steps, with the instance stopping

### Requirement: Large seed (pack racks power)

The large seed SHALL hold 4 racks, 4 enclosures placed in units, 8 PDUs and 2 UPS, and SHALL add nothing when loaded
again.

#### Scenario: AC4 large seed

- **WHEN** the large seed is loaded twice
- **THEN** the counts are as above, 4 items have a position, and the second load adds nothing
