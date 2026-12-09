# Class pack: racks and power

## Why

Roadmap item 3.5, fifth class pack. It closes the gap "Datacenters, racks,
enclosures, power (PDU, power source)" of the iTop comparison: Cairn had
datacenters and rooms, but no racks or power. A PDU or a UPS that fails
impacts what it powers. Decisions in
[ADR 0025](../../../docs/adr/0025-class-packs.md), section "Racks and
power".

## What changes

- Migration 0028:
  - `rack` and `enclosure` under `location`; an abstract `power_device` with
    `power_source` and `pdu`; their attributes; a lookup list
    `power_source_kind`
  - the attributes `position_u` and `height_units` of `located_in`
  - a relationship type `powered_by` (with the outlet), providers as
    alternatives; rules for racks, enclosures and power
  - triggers that keep the units of a rack inside it and free, with a key
    table `cmdb.rack_unit` so that hidden items of other organizations
    count too
- Web UI: a "Units" section on the page of a rack.
- Large seed: a rack per room with a blade enclosure and two PDUs, a UPS per
  datacenter.

## Out of scope

- Front and back of a rack, half units, power consumption and capacity
  reports.
