# ADR 0004: Dependency policy

- Status: accepted
- Date: 2026-11-30

## Context

Cairn exists to reduce our exposure to vulnerable software, so its own
supply chain must set the example. Every dependency is code we run on-prem
with access to the whole inventory of our estate.

## Decision

**Latest versions, always.** We target the latest stable release of
Python, PostgreSQL, Angular and every library. Renovate opens update pull
requests (`renovate.json`); they pass the same `make check` as any change.
Dependencies are pinned with a lock file, so builds are reproducible
between updates.

**Few dependencies, each one chosen.** Before adding a dependency, the pull
request that adds it records in `docs/dependencies.md`:

1. What it is for, and why the standard library or an existing dependency
   is not enough.
2. Its licence. Allowed: permissive licences (MIT, BSD, Apache 2.0, ISC,
   PSF, PostgreSQL). Anything else, including LGPL, MPL, GPL, AGPL or no
   licence, needs the owner's approval.
3. A CVE scan of the exact version and its transitive dependencies with
   Trivy (`trivy fs` on the lock file). No known high or critical
   vulnerability without a fix.
4. Health: maintained (a release or commit in the last year), more than
   one maintainer where possible, and its own dependency count.

**Vendor when we need little.** If we need only a few features of a
library, we prefer to vendor those parts into `vendor/<name>/` with their
licence file and a note of the upstream version, or to write them
ourselves, rather than take the whole dependency.

**Continuous checks.** The `cve` CI job runs the Trivy vulnerability scan
on every change and every day, so a new CVE in an existing dependency turns
the build red ([ADR 0056](0056-cve-check-and-automated-updates.md)).

## Consequences

- Agents must not add a dependency silently: the entry in
  `docs/dependencies.md` and the green scans are part of the definition of
  done.
- Trivy's vulnerability database and Renovate's registries must be reachable
  on-prem, through internal mirrors.
- Vendored code is ours to patch and to scan.
