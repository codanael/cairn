# Brief p9s1, part 3: CycloneDX 1.7

Cairn refuses the SBOMs that Trivy 0.77.0 writes: they are CycloneDX 1.7, and
Cairn reads 1.4 to 1.6.

## To build (migration 0091)

- Accept 1.7 everywhere the version is checked: `src/cairn/vuln/sbom.py`, the
  check and the loader in the database, the messages, the API text and its
  generated client, `docs/connectors.md`, ADR 0038, the living spec.
- `isExternal: true` (new in 1.7): the component is not part of the product. It
  is not installed software, and gives no exposure. Its nested components: read
  the specification.
- `versionRange` (new in 1.7) stands for a version that is not known. Never
  match it as a version.
- Licences in 1.7 can mix names and expressions in one list. Read them all.
- The version is named in one place in each language if that is simple, so that
  1.8 is a small change.

## Done when

- Tests for each point above, and a test with a real SBOM of Trivy 0.77.0 from
  a pinned image, small enough for the repository, loaded end to end.
- `make check` passes. No change for 1.4 to 1.6.
