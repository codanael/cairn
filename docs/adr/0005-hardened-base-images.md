# ADR 0005: Hardened base images

- Status: accepted
- Date: 2026-11-30

## Context

Cairn helps us reduce exposure to vulnerable software, so its own images
must carry as little as possible. Red Hat publishes hardened, minimal images
built from Project Hummingbird (<https://images.redhat.com/>), pulled from `registry.access.redhat.com/hi/`.

## Decision

Every image we build starts from a Red Hat hardened image. The approved
registry prefixes live in `ci/approved-base-images.txt`. Per ADR 0002, the
images are pulled through our internal mirror, which must mirror these
prefixes. `ci/check_base_images.py` fails on any `FROM` that is not an
approved prefix, an earlier build stage, or `scratch`; `make test` runs it.

## Consequences

- Adding a base image from another vendor needs a new ADR.
- The prefix list must be corrected by the owner if the registry host
  differs from `registry.access.redhat.com/hi/` (confirmed by the owner).
- The factory kit's own check image (`.factory/`) is protected and not
  covered by this policy.
