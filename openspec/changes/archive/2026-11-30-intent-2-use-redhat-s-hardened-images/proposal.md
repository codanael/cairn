# Proposal: build every image from Red Hat hardened images

Intent: #2 (chore).

## Why

Cairn tracks vulnerable software, so its own images must start from a
minimal, hardened base. Red Hat's hardened images (Project Hummingbird,
<https://images.redhat.com/>) are that base.

## What changes

- ADR 0005 records the decision and the allowed registries.
- `ci/allowed-base-images.txt` lists the allowed image name prefixes.
- A test fails when any project Dockerfile or Containerfile has a `FROM`
  outside that list. Scratch and earlier build stages are allowed.

## Out of scope

- The factory kit's own check image in `.factory/` (protected, owned by the
  kit). The test skips it.
- Creating application images: no exist yet. The first code intent does.
