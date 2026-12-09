# Delta for web-ui

## ADDED Requirements

### Requirement: Addresses on the page of a subnet

The page of a subnet SHALL have an "Addresses" section: how many addresses are recorded, out of the size of the
network when it is known, and a table of the addresses by address with their name, DNS name, the item they are
assigned to (a link), their allocation and lifecycle. It SHALL be read again after a relationship of the subnet is
added or removed. Other items SHALL NOT show it.

#### Scenario: AC8 addresses

- **WHEN** a user opens a subnet with two addresses, follows the item of one, then links an address outside the
  network and one inside it from their pages
- **THEN** the page says "2 of 256 addresses recorded" with the addresses in numeric order; the item page lists the
  address; the outside address is refused with a message that names it and the network; the subnet then shows 3
  addresses in order
