# Delta for cmdb-core

## ADDED Requirements

### Requirement: Software licence contracts

Cairn SHALL have a class `software_licence` for licence contracts, with a
publisher, a kind and a metric (lookup lists), a quantity, a start and an
end date and a contract reference, and a relationship type `licensed_for`
("covers" / "is covered by licence") from a licence to the items it covers,
with no impact. Cairn SHALL refuse an end before the start and a quantity
below 1. Cairn SHALL NOT store licence keys or secrets, and SHALL NOT count
compliance.

#### Scenario: AC1 a licence covers items

- **WHEN** a person creates a licence contract and links it to a VM and an
  application
- **THEN** the page of each item lists the licence under "is covered by
  licence", the page of the licence lists both items under "covers", and
  the impact of the VM does not reach the licence

#### Scenario: dates and quantity

- **WHEN** a licence ends before it starts, or counts 0 units
- **THEN** the write is refused with 422 and a plain message

#### Scenario: no rule

- **WHEN** a person links a licence to a business service, or an item to a
  licence
- **THEN** the link is refused with 422
