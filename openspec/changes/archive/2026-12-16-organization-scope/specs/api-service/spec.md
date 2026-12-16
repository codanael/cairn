# Delta for api-service

## ADDED Requirements

### Requirement: The organization scope on the lists

The list operations that have the filter `organization` (`GET /cis`,
`GET /vulnerabilities` and its detail, exposed items, decisions and trend,
`GET /patches`, `GET /patches/items` and the data quality reads) SHALL take
`scope`, a list of organization ids. They SHALL then keep only the items of
these organizations, of the organizations under them, and of the shared
organizations (`shared_read`). With `organization` too, both SHALL hold.

#### Scenario: AC1 the scope narrows and keeps the shared items

- **WHEN** an overseer of two units calls `GET /cis?scope=<unit A>`
- **THEN** the items of unit A and of the shared organization are listed,
  and not those of unit B
- **AND** `GET /vulnerabilities?scope=<unit A>` lists only the
  vulnerabilities of these items

#### Scenario: AC2 the filter of a page narrows the scope

- **WHEN** the caller gives `organization=<unit B>&scope=<unit A>`
- **THEN** the list is empty

### Requirement: The scope only narrows

The scope SHALL only narrow what the caller may read: it SHALL be read as
the caller, and an id that names no organization the caller reads SHALL keep
nothing more than the shared items.

#### Scenario: AC3 a unit never widens its reads

- **WHEN** a person of unit A calls `GET /cis?scope=<unit B>`
- **THEN** only the shared items are listed

### Requirement: The item list with a scope stays cheap

The item list with a scope SHALL cost less than `jit_above_cost` on the
large seed.

#### Scenario: AC4 the list with a scope stays cheap

- **WHEN** the item list with a scope of two organizations runs on the
  large seed
- **THEN** its estimated cost stays under `jit_above_cost`, as the owner
  and as a scoped caller
