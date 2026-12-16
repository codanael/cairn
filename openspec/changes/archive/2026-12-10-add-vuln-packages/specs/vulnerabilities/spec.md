# Delta for vulnerabilities

## ADDED Requirements

### Requirement: Version keys

`vuln.version_key(scheme, version)` SHALL give a `bytea` whose order is the
version order of the scheme: `semver` (Semantic Versioning 2.0.0), `maven`
(ComparableVersion of Maven 3.9), `pep440` (PEP 440), `rpm` (rpmvercmp,
with epoch and release) and `generic`. Equal versions SHALL give equal keys.

#### Scenario: AC1 ordered lists per scheme

- **WHEN** the keys of an ordered list of versions of a scheme are computed,
  with pre-releases, epochs, tildes, qualifiers and real releases
- **THEN** for every pair, the keys compare as the specification says, and
  `1`, `1.0` and `1.0.0` give equal keys in Maven, as `1.0` and `1.0.0` in
  PEP 440

### Requirement: An unreadable version is never safe

A version that the scheme cannot read SHALL give a null key, not an error.
A null key SHALL be neither inside nor outside a range.

#### Scenario: AC2 unreadable versions

- **WHEN** a key is asked for `latest`, `1.2` in semver, `3.0.7` in rpm, a
  Debian epoch in generic, an unknown scheme or a text of 300 characters
- **THEN** the key is null, and comparing it with a key gives null

### Requirement: One package per purl

Purls SHALL be read into one normal form per type, and the identity of a
package SHALL be its purl without version, qualifiers and subpath.

#### Scenario: AC3 the same package written two ways

- **WHEN** `pkg:pypi/Django@4.2.1` and `pkg:PYPI/django@4.2.1`, or
  `pkg:npm/%40vue/reactivity` and `pkg:npm/@Vue/Reactivity`, are added
- **THEN** each pair gives one package, a second call adds nothing, and a
  text that is not a purl is left out

### Requirement: Keys are cheap

Computing 100,000 version keys SHALL take less than 60 seconds.

#### Scenario: AC4 100,000 keys

- **WHEN** 100,000 keys of the five schemes are computed in one statement
- **THEN** the statement ends within the time limit of the test (60 seconds)
