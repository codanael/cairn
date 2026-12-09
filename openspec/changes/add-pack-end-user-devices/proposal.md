# Class pack: end-user devices

## Why

Roadmap item 3.5, sixth class pack. It closes the gap "End-user devices
(PCs, phones, tablets, printers)" of the iTop comparison. Laptops are in the
estate; software on them is part of the CVE question. Decisions in
[ADR 0025](../../../docs/adr/0025-class-packs.md), section "End-user
devices".

## What changes

- Migration 0029 (data only):
  - an abstract `end_user_device` with `pc`, `mobile_phone`, `tablet` and
    `peripheral`; their attributes; lookup lists `pc_form_factor` and
    `peripheral_kind`
  - an identifier kind `imei` (the rule "one IMEI over all organizations" is
    suggested, not seeded: ADR 0025)
  - a contact role `device_user` for the person who uses a device
  - rules: located in a place, cabled to peripherals and network devices, an
    IP address assigned to a device, software running on a PC; product model
    rules
- Large seed: 20 PCs, 10 phones, 4 printers.
- No API or UI change: the contacts section shows the new role.

## Out of scope

- Mobile device management data, loans and stock of devices.
