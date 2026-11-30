# Use Red Hat hardened images

## Why

Cairn exists to reduce exposure to vulnerable software, so its own images
must start from minimal, hardened bases. Intent #2 asks for Red Hat's
hardened images (Project Hummingbird, <https://images.redhat.com/>).

## What Changes

- ADR 0005 records the policy: every image Cairn builds starts from an
  approved hardened base.
- `ci/approved-base-images.txt` lists the approved registry prefixes.
- `ci/check_base_images.py` checks every project Dockerfile/Containerfile.
- A test runs the check as part of `make test`.

## Impact

- New: `docs/adr/0005-hardened-base-images.md`, `ci/`, `tests/`.
- No Dockerfile exists yet; the policy binds the ones the first code intent adds.
- The kit's own `.factory/` image is protected and out of scope.
