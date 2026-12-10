# ADR 0037: Software inventory outside the CI table, purl identity and version keys

- Status: proposed
- Date: 2026-12-10

## Context

Phase 5, step 1 (roadmap 5.1, part 1). To say which items a CVE affects,
Cairn must know which software versions the estate has, name each package
the way the feeds name it, and compare a version with the ranges of a feed
(ADR 0006). A host has hundreds of packages: 100,000 to 1,000,000 installs
that have no owner, no lifecycle and no impact of their own. A wrong
version order gives a wrong CVE answer, so the order is the main risk of
the phase. No new dependency (ADR 0004), no new extension, no new SECURITY
DEFINER function.

## Decision

- **A module `vuln` with its own schema.** Packages and versions are not
  CIs. They live in `vuln.package` and `vuln.package_version`. What stays a
  CI is the thing that has software (a host, an image, an application), and
  the class `software` for a product a person wants as an item. Later steps
  add software lists, feeds, matches and exposures in the same schema.
- **The identity of a package is its purl without version**
  (`purl_base`, for example `pkg:maven/org.apache.logging.log4j/log4j-core`).
  One function, `vuln.parse_purl`, writes it in one normal form, and every
  loader (SBOMs, feeds) uses it, so both sides of a match name a package
  the same way:
  - PyPI names in lower case, every run of `-`, `_`, `.` as one `-`
    (PEP 503, as PyPI itself does; the purl specification only asks for
    `_`);
  - npm, Go, GitHub, Bitbucket, Composer, Hex, Pub and NuGet in lower
    case (Go module paths too: fewer silent misses between feeds and SBOM
    tools that write them differently);
  - Maven and other types as given;
  - for `rpm`, `deb` and `apk`, the qualifier `distro` (the product
    stream) is part of the identity;
  - for `rpm`, the qualifier `epoch` goes in front of the version
    (`1:3.0.7-27.el9`), so that the key orders it with the feeds.
  CPE (`vuln.parse_cpe`) is a second key for products with no purl.
- **Versions become sort keys in SQL.** `vuln.version_key(scheme,
  version)` gives a `bytea` whose byte order is the version order. One
  function per scheme: `semver` (npm, Go, Cargo), `maven` (ComparableVersion
  of Maven 3.9), `pep440` (PyPI), `rpm` (rpmvercmp, epoch and release, `~`
  and `^`), `generic` (CPE versions, other ecosystems; "less exact"). The
  key is stored in `package_version.version_key`, computed by a trigger, so
  no writer stores its own. Neither a key nor a purl depends on the
  collation of the database: case is folded for ASCII only. Matching (step 4) is then a join on an index
  with `<` and `>=`; Python never compares versions. Each part of a key has
  a tag byte, numbers carry their length, and the tags put "the end of the
  version" at the right place (`1.0-rc1 < 1.0 < 1.0-sp1` in Maven,
  `1.0~rc1 < 1.0 < 1.0^git1` in RPM).
- **Unreadable is never safe.** A version that its scheme cannot read gives
  a null key, never an error. A null key is neither inside nor outside a
  range: matching will say "to check". The `generic` scheme refuses the
  epoch and the tilde of Debian versions rather than order them wrongly.
- **A revision per key function.** `package_version.key_rev` holds the
  revision that made the key (`vuln.version_key_rev`). A fix of a key
  function raises the revision of its scheme in a new migration, which
  calls `vuln.refresh_version_keys()`.
- **Maven has no total order.** A few odd shapes form a cycle in Maven
  itself (`1-alpha < 1 < 1.foo-1 < 1-alpha`). The key follows Maven for
  every version where the order is total, and for the others keeps the
  order against the end of the version. Over 62,000 pairs of generated and
  real versions, every pair where the key and Maven differ is part of such
  a cycle.
- **Nobody but the owner reads packages yet.** Both tables have row level
  security and no grant for `cairn_scoped`: a row says "somebody has this
  version", so step 2 decides which packages a unit may see, from the
  software lists it reads.

## Consequences

- A new scheme (`deb`, `apk`) is one function, one test set and one line
  in `vuln.ecosystem_scheme`.
- About 20 to 40 microseconds per key on PostgreSQL 16; 100,000 keys take
  a few seconds, paid once per new version.
- The test sets of `tests/test_vuln_packages.py` are the review of the
  order. They were checked against the `packaging` library (PEP 440) and
  against ports of ComparableVersion and rpmvercmp.
- `pkg:pypi/zope.interface` and `pkg:pypi/zope-interface` are one package,
  as on PyPI.
- Undo: `drop schema vuln cascade;` (nothing else refers to it yet).
