# vCenter connector

## Why

Roadmap item 4.6 (step 11 of phase 4). Most servers are VMs in vCenter:
Cairn must know the clusters, hosts and VMs, which VM runs where, and find
the VMs that exist already. Decisions in
[ADR 0041](../../../docs/adr/0041-reconciliation-vcenter-connector.md). The
owner approved `pyvmomi` and `vcsim` in the check image on 2026-12-10.

## What changes

- `cairn.recon.vcenter`: the connector `vcenter`, registered in
  `CONNECTOR_MODULES`. pyVmomi (property collector, in pages) for the
  inventory, plain HTTPS for the tags; TLS checked; password by its secret
  name.
- Record types `cluster`, `host`, `vm` with identifiers and links, a
  default mapping, and template "which source wins" rules (vCenter before
  edits by hand for CPU, memory and power state) that the job
  `recon.collect` gives to a source on its first collect.
- Migration 0045: the attribute `power_state` of hosts.
- New runtime dependency `pyvmomi` (Apache-2.0); `vcsim` (Apache-2.0) in the
  check image, built from the pinned and checked source of govmomi
  v0.56.2.
- `docs/connectors.md`: a section on the vCenter connector.

## Out of scope

- Datastores, networks, vApps as items.
- Seeded owner rules.
