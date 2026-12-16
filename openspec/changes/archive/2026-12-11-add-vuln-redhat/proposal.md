# The Red Hat CSAF VEX feed and RPM versions

## Why

Roadmap phase 5, item 5.2 (part 3, step 8 of the phase 5 design). Red Hat
backports fixes without changing the upstream version, so NVD ranges are
wrong for RHEL packages (ADR 0006). The Red Hat CSAF VEX documents say,
per product stream, which rpm versions fix a CVE and which packages are not
affected. Decisions in
[ADR 0046](../../../docs/adr/0046-red-hat-csaf-vex-and-the-vendor-feed-rule.md).

## What changes

- Migration 0050, in the schema `vuln`:
  - the feed `redhat-vex` (kind `redhat`, off until an administrator turns
    it on), with the option `streams` (default `rhel-8`, `rhel-9`,
    `rhel-10`);
  - `vuln.load_redhat` and its helpers: one statement per CVE, rpm name and
    product stream (fixed versions, no fix, not affected, under
    investigation);
  - `vuln.patch` and `vuln.patch_fix`: the advisories that deliver fixes;
  - matching: for an rpm of Red Hat only the Red Hat feed counts; the
    distro of a package is read as a product stream; an rpm version with
    no epoch takes the epoch of the bound.
- Mirror job: the archive (`tar.zst`, read as a stream), then
  `changes.csv` and `deletions.csv` at each run (`--redhat-full` for a full
  set).
- Import job: the kind `redhat`.
- API: the feed kind `redhat` (OpenAPI and the UI client regenerated). No
  new endpoint and no screen: the CVE page already shows what each feed
  says, with "Not affected, says the vendor".

## Out of scope

- Matching an installed binary rpm with the source package of an unfixed
  CVE (the purl qualifier `upstream`).
- Choosing the streams on a screen (the option is set in the database).
- Missing patches per host (step 9).
