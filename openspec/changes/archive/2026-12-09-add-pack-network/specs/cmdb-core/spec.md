# Delta for cmdb-core

## ADDED Requirements

### Requirement: Network classes

The metamodel SHALL have, as data, an abstract class `network_device` with `network_switch`, `network_router`,
`network_firewall` and `load_balancer`, and the classes `subnet` and `ip_address`. A device SHALL have a management
address, a firmware version, a role (lookup list `network_role`) and a number of ports; a subnet a required network
(`cidr`), a gateway and a VLAN number; an address a required address (`ip`), a DNS name and an allocation (lookup list
`ip_allocation`).

#### Scenario: AC1 classes and attributes

- **WHEN** a client reads the classes and attributes, creates a switch with a role, a subnet without a network, an
  address given as a network, and a `network_device`
- **THEN** the paths are under `ci.network_device`, `ci.subnet` and `ci.ip_address`; the switch is created; the
  three others are refused (422); the metamodel history is empty

### Requirement: Network rules

An address SHALL be `in_subnet` one subnet at most and `assigned_to` one host or network device at most. A device
SHALL be `located_in` one place and `cabled_to` hosts and devices. Other pairs SHALL be refused (422).

#### Scenario: AC2 rules

- **WHEN** a client places a switch in a room, cables a server to it, puts an address in two subnets, assigns it to a
  server and to a switch, and puts a server in a subnet
- **THEN** the second subnet, the second item and the server in a subnet are refused; the others are created

### Requirement: An address inside its subnet

The address of an IP address SHALL be inside the network of its subnet: a link to a subnet that does not hold it, a
new address outside the network and a smaller network that leaves addresses outside SHALL be refused (CMD01, 422),
naming the address and the network (up to 3 addresses).

#### Scenario: AC3 address check

- **WHEN** a client links 10.1.2.15, 10.1.3.15 and fd00::1 to 10.1.2.0/24, moves the first to 10.1.9.1 then 10.1.2.200,
  shrinks the network to /25, then widens it to 10.1.0.0/16 and links 10.1.3.15 again
- **THEN** the second and third links, the move to 10.1.9.1 and the shrink are refused; the others succeed; a site
  that changes its postal address is not concerned

### Requirement: Checks that take turns and see every address

The link, a change of an address and a change of a network of one subnet SHALL take turns (advisory locks), so that two
transactions at the same time cannot leave an address outside its network. A caller with read isolation on (ADR 0017)
SHALL only make the network of a subnet larger (the old network inside the new one); a smaller or another network SHALL
be refused for them (CMD03, 403) without naming any hidden address. A caller who reads every organization keeps the
check of AC3.

#### Scenario: AC9 two transactions at the same time

- **WHEN** one transaction makes the network of a subnet smaller and, before it commits, another links an address that
  only the old network holds
- **THEN** the link waits for the first transaction and is then refused (CMD01)

#### Scenario: AC10 a scoped caller widens only

- **WHEN** a product owner of unit A changes the network of a subnet of unit A that also holds an address of unit B,
  first to a smaller network, then to a larger one
- **THEN** the smaller one is refused (403) without naming the address of unit B, and the larger one is saved

### Requirement: One form for addresses and networks

The attributes `address`, `network`, `gateway` and `management_ip` of type `ip` or `cidr` SHALL be stored in one form:
`host(v::inet)` for an address and `v::cidr::text` for a network. A postal `address` of type string SHALL NOT change.

#### Scenario: AC11 IPv6 forms compare equal

- **WHEN** a client writes the address `FD00:0:0::1` and the network `FD00:0::/64`, and the suggested rule on addresses
  per organization exists
- **THEN** they are stored as `fd00::1` and `fd00::/64`, and a second address `fd00::1` in the same organization is
  refused (409)

### Requirement: Unique networks and addresses

No uniqueness rule SHALL be seeded. Once an administrator adds the suggested rules (per organization, on the network
of a subnet and on the address of an IP address), a network and an address SHALL be unique per organization (CMD05,
409), and the same value SHALL be allowed in another organization.

#### Scenario: AC4 uniqueness

- **WHEN** a client reads the rules, adds the two suggested rules, creates a subnet and an address twice in one
  organization, then the address in another one
- **THEN** no rule was listed before, the second ones are refused (409) and the third is created

### Requirement: The addresses of a subnet

`GET /cis/{ci_id}/addresses` SHALL give the network of the subnet, the number of addresses of an IPv4 network (null
for IPv6 and for an item that is not a subnet), the number recorded, and the live addresses by address, each with its
name, lifecycle, address, DNS name, allocation label and the item it is assigned to. An unknown item SHALL be 404. It
SHALL be read as the caller: addresses and items of other organizations are left out and not counted.

#### Scenario: AC5 list

- **WHEN** a /28 holds 10.1.2.10, 10.1.2.9 (assigned to a server) and 10.1.2.1
- **THEN** the list gives size 16, used 3, the addresses in the order .1, .9, .10, and the server on .9; a server gives
  an empty list, an IPv6 subnet no size, an unknown id 404

#### Scenario: AC6 read isolation

- **WHEN** a product owner of unit A reads a shared subnet that holds an address of unit A and one of unit B
- **THEN** only the address of unit A is listed and counted, nothing of unit B is in the answer, an administrator sees
  both, and the address of unit B gives 404

### Requirement: Large seed (pack network)

The large seed SHALL hold 8 network devices, 2 subnets and 400 addresses; the list of a subnet of 200 addresses SHALL
take less than 500 ms.

#### Scenario: AC7 large seed

- **WHEN** the large seed is loaded twice and the list of `demo-big-net-1` is read
- **THEN** the counts are as above, the list has 200 addresses out of 256 in time, and the second load adds nothing
