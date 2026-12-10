# OpenShift connector

## Why

Roadmap item 4.7 (step 12 of phase 4). Cairn must know the container
platforms, their nodes, namespaces, workloads and images, and who owns
them, to rank the impact of a CVE in an image. Decisions in
[ADR 0036](../../../docs/adr/0036-reconciliation-openshift-connector.md).

## What changes

- `cairn.recon.openshift`: the connector `openshift`, registered in
  `CONNECTOR_MODULES`. Plain HTTPS calls to the API server (standard
  library), read-only service account token by its secret name, lists in
  pages.
- Record types `platform`, `node`, `namespace`, `workload`, `image`, with
  a default mapping to the classes of the container pack (migration 0024).
- `docs/connectors.md`: a section on the OpenShift connector.

## Out of scope

- A migration, new API endpoints or screens.
- Jobs, CronJobs and bare pods as workloads.
- Seeded owner rules or identification rules.
