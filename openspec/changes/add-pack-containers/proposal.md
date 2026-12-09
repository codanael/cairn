# Class pack: containers and images

## Why

Roadmap item 3.5 adds small class packs, one pull request each. This is the
first one and closes the gap "Containers (container hosts, clusters,
applications, images)" of the iTop comparison: Cairn had OpenShift workloads
only, with no platform, namespace or image. Images matter for the main use
case: a CVE in an image reaches the workloads, the applications and the
business services that use it. Decisions in
[ADR 0025](../../../docs/adr/0025-class-packs.md), section "Containers and
images".

## What changes

- Migration 0024 (metamodel data only, no table, no function):
  - classes `container_platform`, `namespace` and
    `container_image`, with their attributes; a lookup list
    `container_distribution`
  - an identifier kind `image_digest` (the rule "one image per digest over
    all organizations" is suggested, not seeded: ADR 0025)
  - a relationship type `uses_image` (impact flows to who uses the image)
    with an attribute `container`
  - rules: a namespace runs on one platform, a workload runs in one
    namespace, a workload or an application instance uses images; nodes are
    members of the platform (`member_of`)
  - an image may have a software product model
- Large seed: 2 platforms, 20 namespaces, 40 images with digests; every
  workload is in a namespace and uses an image.
- No API or UI change: the item page, the forms, the CSV import and the
  graph already show what the metamodel says.

## Out of scope

- Pods and containers as items (too many, they change every minute).
- Reading images from a registry or OpenShift (phase 4 connectors).
