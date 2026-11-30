# ADR 0005: Red Hat hardened base images

- Status: accepted
- Date: 2026-11-30

## Context

Cairn ranks vulnerable software, so the images we ship must carry as little
attack surface as possible. Red Hat publishes hardened, minimal images
(Project Hummingbird, <https://images.redhat.com/>) that fit OpenShift.

## Decision

Every image we build starts from a Red Hat hardened image, from `scratch`,
or from an earlier stage of the same Dockerfile. The allowed registry
prefixes live in `ci/allowed-base-images.txt`; `tests/test_base_images.py`
fails `make check` on any other `FROM`. Images are pinned by digest where
possible, in line with [ADR 0004](0004-dependency-policy.md).

The factory kit's check image under `.factory/` is the kit's own and is
not covered.

## Consequences

- Adding a registry prefix to the list needs the owner's approval.
- On-prem builds pull these images through the internal mirror.
- The prefixes are our best reading of the Hummingbird catalogue; the owner
  corrects the list if the registry differs.
