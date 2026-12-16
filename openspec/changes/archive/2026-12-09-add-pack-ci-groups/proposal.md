# Class pack: CI groups

## Why

Roadmap item 3.5, seventh and last class pack. People want to see some CIs
together: an application landscape, a patch group, the items of a
maintenance window or a project. Cairn had no way to name such a set. Being
in the same group says nothing about what fails with what, so membership must
not change impact. Decisions in
[ADR 0026](../../../docs/adr/0026-class-packs.md), section "CI groups".

## What changes

- Migration 0030:
  - a class `ci_group` with a kind (lookup list `group_kind`) and a purpose
  - a relationship type `in_group` with no impact, and a rule: any CI to a
    group, no limit
  - the right of product owners to delete groups
- API: a link from a CI to itself is refused with 422 (it was a 500).
- Web UI: a "Members" section on the page of a group.
- Large seed: four patch groups of 100 VMs each and a billing landscape.

## Out of scope

- Members of nested groups, dynamic groups (a saved search), and actions on
  all members at once.
