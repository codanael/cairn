# Class pack: storage

## Why

Roadmap item 3.5, fourth class pack. It closes the gap "Storage (SAN, NAS,
volumes, file systems, tape)" of the iTop comparison. A failed array stops
the databases whose servers use its volumes; Cairn should show that in the
impact. Decisions in [ADR 0025](../../../docs/adr/0025-class-packs.md),
section "Storage".

## What changes

- Migration 0027 (metamodel data only):
  - an abstract `storage_device` with `storage_array`, `nas` and
    `tape_library`; `logical_volume`; `file_share`; their attributes; lookup
    lists `raid_level` and `share_protocol`
  - an identifier kind `wwn` (a global rule on volumes is suggested, not
    seeded: ADR 0025)
  - a relationship type `mounts` (host to volume or share) with a mount
    point and an access; rules for `contains`, `mounts`, `located_in` and
    `cabled_to`; product model rules
- Large seed: an array and a NAS per datacenter, 40 volumes mounted by
  database servers, 10 shares mounted by VMs.
- No API or UI change.

## Out of scope

- File systems inside a host, capacity reports, the HA evaluation through
  storage.
