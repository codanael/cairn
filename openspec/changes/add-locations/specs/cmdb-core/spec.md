# Delta for cmdb-core

## ADDED Requirements

### Requirement: Location classes

The metamodel SHALL have an abstract class `location` with the concrete classes `site`, `building`, `floor`, `room`
and `datacenter` under it, as data. A site SHALL have optional address, postal code, city, country, latitude and
longitude attributes; a building and a datacenter the address attributes; a floor a level.

#### Scenario: AC1 classes and attributes

- **WHEN** a client reads the classes and the attributes of `site`
- **THEN** `datacenter` has the parent `location`, `location` is abstract, and a site has the address and GPS
  attributes; a CI of class `location` is refused (422)

### Requirement: Places nest with located_in

A room SHALL be located in a floor, a building or a datacenter, a floor in a building, a building in a site, a
datacenter in a site or a building, and a host in any place. A CI SHALL be in one place at most. Other pairs SHALL be
refused (422).

#### Scenario: AC2 rules

- **WHEN** a client places a server in a room, then in a second place, and a site in a room
- **THEN** the first link is created, and the two others are refused

### Requirement: Impact of a place

A place that fails SHALL impact the places and CIs located in it, at every level, and the HA outcome of the
applications SHALL take the hosts lost through every level into account.

#### Scenario: AC3 a site fails

- **WHEN** a site fails, with a building, a room in it and a server in the room that runs an instance with HA mode
  `none` and one half of an `active_active` instance (the other half in another site)
- **THEN** the impact lists the building, the room, the server (depth 3) and both instances; the first stops, the
  second keeps working; with both sites failing it stops

### Requirement: Location tree and location path

`GET /locations/tree` SHALL list every place depth first, places by name under the place they are located in, with
the class, the lifecycle, the depth, the number of places and of other CIs directly in it. A CI read SHALL give its
`location_path`, the places it is in from the outermost to the one it is located in directly. Both SHALL follow read
isolation: a place of an organization the caller may not read is left out, a place under it is a root, and a path
stops below it.

#### Scenario: AC4 tree and path

- **WHEN** a site holds two buildings, one with a room that holds a server and a VM
- **THEN** the tree lists the site, its buildings by name and the room under its building with 2 items, and the server
  reads the path site, building, room

#### Scenario: AC5 read isolation

- **WHEN** a product owner of unit A reads the tree, where the shared site and building hold a room of unit B, and a
  shared room is in a building of unit B
- **THEN** no place or item of unit B is in the answer, the shared room is a root, and the counts leave out the items
  of unit B; an administrator sees everything
