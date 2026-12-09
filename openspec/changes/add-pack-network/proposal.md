# Class pack: network devices, subnets and IP addresses

## Why

Roadmap item 3.5, third class pack. It closes the gaps "Network devices,
interfaces, VLANs, subnets" and "IP address management", inventory only, of
the iTop comparison: Cairn had only `connected_to` between hosts. DNS and
DHCP stay out ("Not planned" in the roadmap). Decisions in
[ADR 0026](../../../docs/adr/0026-class-packs.md), section "Network devices,
subnets and IP addresses".

## What changes

- Migration 0026:
  - an abstract `network_device` with `network_switch`, `network_router`,
    `network_firewall` and `load_balancer`; `subnet`; `ip_address`; their
    attributes; lookup lists `network_role` and `ip_allocation`
  - relationship types `in_subnet` and `assigned_to`; rules for them, for
    `located_in` and for `cabled_to`; product model rules for devices
  - no uniqueness rule (ADR 0026); suggested: a network and an address once
    per organization
  - triggers that keep an address inside the network of its subnet
- API: `GET /cis/{ci_id}/addresses`, the addresses of a subnet by address,
  with the item each one is assigned to, read as the caller.
- Web UI: an "Addresses" section on the page of a subnet.
- Large seed: 8 devices in rooms, cabled together; 2 subnets of 200
  addresses assigned to VMs.

## Out of scope

- DNS, DHCP, finding a free address, interfaces and VLANs as items.
