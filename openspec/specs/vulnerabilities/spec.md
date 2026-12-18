# vulnerabilities Specification

## Purpose

Software inventory and vulnerabilities: packages and versions per item, CVE feeds (OSV, NVD, Red Hat), matches, decisions, fixes and the ranking by business impact.

## Requirements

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

### Requirement: SBOM upload

An item SHALL take a CycloneDX JSON file (versions 1.4, 1.5, 1.6 and 1.7) as its
software list. Nested components SHALL be found. A component without a
readable purl SHALL be kept and counted as not identified.

#### Scenario: AC1 CycloneDX 1.4, 1.5, 1.6 and 1.7

- **WHEN** a CycloneDX file of version 1.4, 1.5, 1.6 or 1.7, with nested
  components and components without purl, is uploaded on an item
- **THEN** every component is listed on the item, the nested ones too, and
  the components without purl are counted as not identified

### Requirement: CycloneDX 1.7 components

A component with `isExternal: true` SHALL not be part of the software list:
the environment provides it, so it is not installed software and gives no
exposure. This applies to a file of version 1.7 only. The components nested
in it SHALL not be read either, except one that says `isExternal: false`
itself or gives a value that is not a boolean. The list SHALL keep how many
components it left out (`external_count`, nested ones included), and the
list and the upload result SHALL say it when it is not 0. A `versionRange`
SHALL never be read as a version. The entries of `licenses` SHALL be read,
names and expressions mixed (at most 20, each cut at 200 characters).

#### Scenario: AC1b external components and ranges

- **WHEN** a CycloneDX 1.7 file with an external component (and a component
  nested in it), a component with a `versionRange` and a list of licences
  that mixes a name and an expression is uploaded
- **THEN** the external component and its nested components are not listed,
  their number is kept, no version comes from the range, and every licence
  is read

### Requirement: A new list replaces the old one

A new delivery of a source for the same subject SHALL replace its list. The
same file again SHALL change nothing.

#### Scenario: AC2 second upload and same file

- **WHEN** a second SBOM is uploaded on the same item, then the same file
  again
- **THEN** the item has the components of the second file only, and the
  last upload answers that nothing changed

### Requirement: Untrusted files are refused in plain words

A file that is not CycloneDX JSON, of another version, larger than 10 MiB,
with more than 50,000 components or nested too deep SHALL be refused with a
plain message, and SHALL write nothing.

#### Scenario: AC3 refusals

- **WHEN** an SPDX file, a CycloneDX 1.2 file, a file of 11 MiB, a file with
  50,001 components or a file nested too deep is uploaded
- **THEN** the answer is 422 (413 for the size) with a message that says
  why, and no list or run is written

### Requirement: Pushed lists reach the items that hold the hash

A source SHALL send records of the type `sbom` (or `packages`) whose subject
is an item (by identifiers) or an artifact hash. The list SHALL reach every
item that holds the hash. A record that no item matches SHALL wait in the
review queue and SHALL create no item.

#### Scenario: AC4 push source

- **WHEN** a push source sends an `sbom` record with an image digest that an
  item holds, and one with a digest that no item holds
- **THEN** the first item gets the list, the second record waits in the
  review queue as unmatched, and no item is created; when an item gets the
  digest later, the next run gives it the list

### Requirement: Writes and reads follow the rights and the scope

An upload SHALL need the class right `update` on the item and the write
scope of its organization. A unit SHALL see no list, component or package
count of another unit.

#### Scenario: AC5 rights and tenancy

- **WHEN** a read-only user or a user without write scope uploads, and a
  user of unit A reads the software of unit B
- **THEN** the upload gets 403, and unit A sees no list, no package and no
  count of unit B

### Requirement: Below version

`GET /software/installs` with `below` SHALL list the items that have a
version lower than `below` in the order of the scheme, and the versions
that cannot be compared as "to check".

#### Scenario: AC6 log4j-core below 2.15.0

- **WHEN** one item has log4j-core 2.14.1, another 2.17.1, and the installs
  below 2.15.0 are asked
- **THEN** the first item is listed and the second is not

### Requirement: Import from the mirror

An import SHALL read the manifest of a feed folder in the mirror and apply
the files it has not applied yet, in order, each checked against its size
and sha256. It SHALL create vulnerabilities, aliases and ranges of affected
versions. The same import again SHALL write nothing.

#### Scenario: AC1 sample files

- **WHEN** the feeds are imported from a folder of sample files (OSV JSON,
  the CISA KEV JSON file, an EPSS CSV file), then imported again
- **THEN** the CVEs, their aliases and their ranges are there, and the
  second import applies no file and changes no row; reading the files again
  changes no row either (same hashes)

### Requirement: Changed and withdrawn advisories

A changed advisory SHALL replace its ranges. A withdrawn advisory SHALL lose
its statements, and a vulnerability that only withdrawn documents name SHALL
be marked withdrawn.

#### Scenario: AC2 change and withdrawal

- **WHEN** an advisory comes again with other ranges, then another one comes
  withdrawn
- **THEN** the first has only its new ranges, and the CVE of the second is
  marked withdrawn and has no range

### Requirement: Advisories join the CVE

An OSV advisory with a CVE alias SHALL write its statements on the CVE
row, and its own id SHALL be an alias of that row.

#### Scenario: AC3 alias

- **WHEN** KEV adds CVE-2021-44228, then OSV brings GHSA-jfh8-c2jp-5v3q
  with the alias CVE-2021-44228
- **THEN** there is one row CVE-2021-44228, with the KEV dates and the
  ranges of the advisory, and GHSA-jfh8-c2jp-5v3q is its alias

### Requirement: KEV and EPSS

KEV SHALL set the date added, the due date and the ransomware flag of a
CVE, and clear them when the CVE leaves the list. EPSS SHALL write a score
only when it changed.

#### Scenario: AC4 KEV and EPSS

- **WHEN** a KEV file without one of the CVEs, and an EPSS file of the next
  day with one changed score and one new CVE, are imported
- **THEN** the CVE that left KEV has no KEV dates, and only the changed and
  the new EPSS rows are written

### Requirement: A stopped import goes on

An import that stops SHALL leave the files it applied noted, and the next
import SHALL go on from the next file.

#### Scenario: AC5 killed import

- **WHEN** the worker is killed while it reads the second file of a feed,
  and its job is taken back
- **THEN** the next import does not read the first file again and applies
  the second

### Requirement: Only the mirror

The import SHALL call no host but the mirror. The mirror job SHALL call no
host but the feeds and the mirror, and send the token of the mirror only to
the mirror. A redirect SHALL not be followed.

#### Scenario: AC6 hosts

- **WHEN** the feeds are mirrored to an HTTP repository and imported from it
- **THEN** every connection goes to the configured hosts only

### Requirement: Untrusted feed files

A document that cannot be read (not JSON, too deep, too large, no id, no
modified time, a value the database refuses) SHALL be counted as failed and
reported with its reason, and the import SHALL go on. Unknown fields SHALL
be ignored.

#### Scenario: Bad documents

- **WHEN** a zip of OSV documents holds broken, too deep and incomplete
  documents next to good ones
- **THEN** the good ones load, the others are counted and listed with their
  reason, and the import ends as done

### Requirement: Feeds page

Every role SHALL read the feeds (state, date of the data, last import) and
their imports. Only an administrator SHALL turn a feed on or off.

#### Scenario: Feeds page

- **WHEN** a reader opens the Feeds page, and a product owner tries to turn
  a feed off
- **THEN** the reader sees the feeds and their imports, and the product
  owner gets 403; an administrator turns it off

### Requirement: CVSS 3 base score

The import SHALL compute the base score of a CVSS 3.0 or 3.1 vector as
the FIRST specification says, Roundup included. A broken vector SHALL give
no score. A CVSS 4.0 vector SHALL be kept with no score.

#### Scenario: Official examples

- **WHEN** an advisory has the vector
  `CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H`
- **THEN** its score is 10.0 and its severity is critical

### Requirement: Only the owner changes a software list

Anyone who can read a software list SHALL be able to read its items. Only
a user who can write in the list's organization (or an administrator)
SHALL add, change or remove the list, its items and its links to items.

#### Scenario: Other unit

- **WHEN** a user of unit A tries to change or remove a list of unit B
- **THEN** no row changes

### Requirement: Match per version

Cairn SHALL match each distinct package version once against the ranges
of the feeds. A version with no key, a range that cannot be read, or a
statement with no range SHALL give "to check", never "not affected".

#### Scenario: AC1 log4j

- **WHEN** an application lists log4j-core 2.14.1
- **THEN** it has an open exposure to CVE-2021-44228; with 2.17.1 it has
  none

#### Scenario: AC4 to check

- **WHEN** an item has a version Cairn cannot read
- **THEN** its exposure is "to check"

### Requirement: Exposure periods

An exposure SHALL be one period per item and CVE, with an open date and a
close date and reason (`fixed`, `removed`, `item_gone`, `feed`,
`list_gone`). A daily snapshot SHALL count open exposures per
organization, severity and KEV.

#### Scenario: AC2 fixed then back

- **WHEN** a new SBOM brings the fixed version, then the old version again
- **THEN** the first period is closed with `fixed`, and a new period opens

#### Scenario: AC3 new advisory

- **WHEN** a new advisory names a package already in the estate
- **THEN** exposures open after the import, with no upload

#### Scenario: AC5 retired item

- **WHEN** an item is retired
- **THEN** it has no open exposure after the next match

### Requirement: Matching is queued

A feed import or a change of a software list SHALL queue at most one
`vuln.match` job at a time. An hourly sweep and a weekly full check SHALL
catch what was missed.

#### Scenario: One job

- **WHEN** several lists change before the worker runs
- **THEN** one `vuln.match` job is waiting

### Requirement: Vulnerabilities of an item

`GET /cis/{ci_id}/vulnerabilities` SHALL list the exposures of the item,
and with `include=dependencies` those of what it depends on that the user
can read, and the number of hidden ones.

#### Scenario: AC6 image by digest

- **WHEN** an image SBOM is pushed by digest and an application instance
  uses the image
- **THEN** the instance shows the exposure with `include=dependencies`

#### Scenario: AC7 isolation

- **WHEN** a user of unit A reads exposures
- **THEN** no exposure of unit B is there; an overseer sees both

#### Scenario: AC8 scale

- **WHEN** 100,000 installs and more than 2 million ranges are matched
- **THEN** the full match, the exposure update and the read stay within
  the time limits of the scale test

### Requirement: Ranked by business impact

`GET /vulnerabilities` SHALL list the vulnerabilities with an open
exposure on the items the caller reads, in this order: known exploited
(CISA KEV) first, then the highest business criticality the exposed items
reach (themselves and what their failure impacts), then the EPSS score,
the CVSS score and the number of items. Each row SHALL carry the values
that give its place.

#### Scenario: AC1 critical service

- **WHEN** a CVE is on a host under a critical business service, and the
  same kind of CVE is on a host under nothing
- **THEN** the first ranks above the second

#### Scenario: AC1 known exploited

- **WHEN** a CVE is in the CISA KEV list
- **THEN** it ranks above the CVEs that are not, whatever they reach

#### Scenario: AC2 why

- **WHEN** a user reads the list
- **THEN** each row says why it has its rank ("Known exploited. Reaches a
  critical business service. 12 items.")

### Requirement: The rank follows the read scope

The reach SHALL be computed by the worker on the full graph and read
through a policy that needs both organizations. The CVE page SHALL name
only the items the caller reads and count the others.

#### Scenario: AC3 unit user

- **WHEN** a unit user reads a CVE whose items reach a critical service of
  another unit
- **THEN** the rank uses only the items they read, the CVE page shows a
  count of hidden items and names none, and an administrator sees the
  true rank

#### Scenario: AC4 organization filter

- **WHEN** an overseer chooses an organization
- **THEN** the list and its counts only hold the items of that
  organization (and of its sub-organizations)

### Requirement: The CVE page

`GET /vulnerabilities/detail?id=` SHALL give the record of a vulnerability
(named by its CVE id or an alias), what each feed says with the date of
its data, and the business services at risk, live.
`GET /vulnerabilities/exposed?id=` SHALL list the exposed items with their
owner, version and fixed version.

#### Scenario: AC6 Log4Shell end to end

- **WHEN** a user uploads an SBOM with log4j-core 2.14.1 on an application,
  the sample feed is imported and the user opens the CVE page
- **THEN** the page shows the application, its owner and the business
  service that depends on it

### Requirement: An item that comes back is matched again

The matcher SHALL take the items with a software list whose row changed
since its last run.

#### Scenario: Retired, then active again

- **WHEN** a retired or deleted item with a software list becomes active
  again
- **THEN** the next run of the matcher opens its exposures again

### Requirement: Fast on the size of the design

The ranked list of exposures SHALL answer quickly at the size of the design (about 200,000 open exposures).

#### Scenario: AC5 generated data

- **WHEN** the estate has about 200,000 open exposures
- **THEN** the ranked list answers within the time limit of the test

### Requirement: The NVD feed

Cairn SHALL import the CVE records of NVD from the mirror (pages of the NVD
API 2.0), with the same incremental import as the other feeds: a file is
read once, and a record whose hash did not change, or that is older than
the one loaded, writes nothing.

#### Scenario: AC3 full set then window

- **WHEN** a full set of sample pages is imported, then a "modified"
  window
- **THEN** the window writes only the CVEs that changed, and an older copy
  of a record does not come back

#### Scenario: AC4 scale

- **WHEN** a generated full set of 300,000 records is imported for the
  first time (in a check run: 20,000 records of the same shape, the time
  extrapolated per record)
- **THEN** it ends within the time and memory limits of the test

#### Scenario: mirror job (The NVD feed)

- **WHEN** the mirror job runs for NVD
- **THEN** it writes a full set the first time and a window of modified
  CVEs after, waits between calls as NVD asks, and sends the API key only to
  the host of the API

### Requirement: NVD over OSV

The summary, dates and links of a CVE SHALL come from NVD when NVD has the
CVE. The CVSS data SHALL come from NVD when NVD has a metric (3.x, then
4.0, then 2.0; NVD's own before the one of the numbering authority), else
from OSV. Statements stay per feed.

#### Scenario: AC1 record from NVD

- **WHEN** OSV and NVD both have a CVE
- **THEN** its summary and CVSS come from NVD
- **AND** an advisory that only OSV knows keeps its own

### Requirement: Matching by CPE

A package with a CPE product, and an item with a `cpe` or `purl`
identifier, SHALL be matched with the statements of NVD for that product.
A match by CPE SHALL be marked less exact and SHALL be left out with the
status filter `exact`.

#### Scenario: AC2 software item

- **WHEN** a `software` item has a CPE identifier with a version in an NVD
  range
- **THEN** it has an exposure, marked less exact

#### Scenario: no version

- **WHEN** the CPE identifier has no version and the item has no attribute
  `version`
- **THEN** the exposure is "to check", never "safe"

### Requirement: Decisions on a vulnerability

A person who may update an item (the class right `update` and write access
to its organization) SHALL be able to record a decision on a vulnerability
for that item: `not_affected` (with a justification of the CycloneDX VEX
list), `false_positive`, `mitigated`, `risk_accepted` or `confirmed`, with a
note. The decision in force for an item and a vulnerability SHALL be the
newest one that is not revoked and not expired, made while the item was in
its organization of now. A decision SHALL never be changed or deleted, only
revoked.

#### Scenario: AC1 not affected

- **WHEN** a person records "not affected" with a justification on an item
- **THEN** the item leaves the open lists (item page, CVE page, exposed
  items, ranked list) and the rank and counts; the filter `decision`
  (`dismissed` or `all`) shows it again; the exposure period does not
  change

#### Scenario: AC2 accepted risk

- **WHEN** a person records "risk accepted" without an end date, or with
  one in the past or more than one year away
- **THEN** it is refused with a plain message
- **WHEN** it has an end date
- **THEN** the item stays in the lists, after the others; after the end
  date the exposure counts as open again

#### Scenario: AC3 only revoked

- **WHEN** anyone (also the owner of the database) changes or deletes a
  decision
- **THEN** it is refused; a decision is revoked once, and the history lists
  every decision with who made it and when, who revoked it and when, and
  its state (in force, replaced, expired, revoked)

#### Scenario: AC4 rights

- **WHEN** a user without write access to the organization of an item, or
  without the right to update it, records or revokes a decision
- **THEN** the answer is 403 and nothing is written, also when the other
  items of the same call pass; an item the user may not read is 404

### Requirement: Exposure over time

`GET /vulnerabilities/trend` SHALL give, per day, the open exposures of the
organizations the caller reads (or of the one chosen), by severity, with
the known exploited ones, the ones decided "not affected" or "false
positive" apart, and those opened and closed that day.

#### Scenario: AC5 trend per unit

- **WHEN** a unit user reads the trend
- **THEN** it counts only the exposures of the organizations the unit reads;
  an overseer counts every organization it reads

### Requirement: Matching by CPE from the lists

The CPE name of a component in a software list SHALL be matched only for
the items that list reaches. The CPE product kept on a package with a purl
SHALL NOT be matched.

#### Scenario: one unit's CPE name

- **WHEN** unit A uploads an SBOM that gives a package a wrong CPE name,
  then unit B uploads the same package with no CPE name
- **THEN** unit A's item is matched by its CPE name (less exact), and unit
  B's item is not

### Requirement: RPM versions

RPM versions SHALL compare as rpm does: epoch, then version, then release;
`~` sorts before everything, `^` after the end; numbers beat letters. A
version with no epoch SHALL be compared with the epoch of the bound of a
range.

#### Scenario: AC1 RPM order

- **WHEN** a test set of RPM versions (epoch, `~`, `^`, release) is keyed
- **THEN** the keys order as rpm does

### Requirement: The Red Hat CSAF VEX feed

Cairn SHALL import the CSAF VEX documents of Red Hat from the mirror, with
the incremental import of the other feeds, as one statement per CVE, rpm
name and product stream. Only the product streams named in the options of
the feed SHALL be loaded.

#### Scenario: AC4 streams

- **WHEN** a document names products of streams that are not in the options
- **THEN** no statement of those streams is loaded

#### Scenario: mirror job (The Red Hat CSAF VEX feed)

- **WHEN** the mirror job runs for Red Hat
- **THEN** it writes a full set from the archive the first time, then the
  documents changed or deleted since the last run, calling only the Red Hat
  host

### Requirement: Only the vendor feed counts for its packages

For an rpm of Red Hat, only the statements of the Red Hat feed SHALL decide
whether a version is affected; NVD ranges reached through a CPE name SHALL
NOT count.

#### Scenario: AC2 fixed version

- **WHEN** a RHEL 9 package is below the fixed version of Red Hat
- **THEN** its item has an exposure
- **AND** at or above the fixed version it has none, even when the range of
  NVD holds the version

#### Scenario: AC3 not affected

- **WHEN** Red Hat says a package of a stream is not affected
- **THEN** no exposure is opened
- **AND** the CVE page shows the statement "not affected"

### Requirement: Recommended upgrade

For each package version of an item with open vulnerabilities (not decided
not affected or false positive), Cairn SHALL give the version that fixes
the most of them, among the fixed versions the feeds give, the lowest
first. A version SHALL count as a fix of a vulnerability only when no range
of the feeds that count for the package holds it. Cairn SHALL never give
a version that a range of another vulnerability holds (one the feeds do
not name on the installed version). When the feeds give no fixed version,
the answer SHALL say so.

#### Scenario: AC1 upgrade

- **WHEN** an application has log4j-core 2.14.1 and the feeds give fixed
  versions for its four Log4Shell vulnerabilities
- **THEN** its page says "Upgrade to 2.17.1 fixes 4 vulnerabilities"

#### Scenario: AC1 no fixed version

- **WHEN** the feeds give no fixed version for the vulnerability of a
  package
- **THEN** no upgrade is given, and the page says no fixed version is known

#### Scenario: a fix broken again

- **WHEN** a later range of a vulnerability holds the fixed version of
  another one
- **THEN** that version is not given as the fix of both

#### Scenario: an upgrade that brings another vulnerability

- **WHEN** the first fixed version of a vulnerability is in a range of
  another vulnerability that the installed version does not have
- **THEN** that version is never given; the lowest version that no range
  of them holds is

### Requirement: Missing patches

An item SHALL miss an advisory of a vendor when the advisory delivers the
first fixed version above a version the item holds, for an open
vulnerability. `GET /patches` SHALL list the advisories with the number of
items that miss each; `GET /patches/items` the items that miss one.

#### Scenario: AC2 RHSA

- **WHEN** a RHEL 9 host has openssl-libs below the fixed version of
  CVE-2023-0286
- **THEN** its missing patches list RHSA-2023:0946
- **AND** a host at the fixed version misses none

#### Scenario: decided not affected

- **WHEN** a person decides the host is not affected by the vulnerability
- **THEN** the host no longer misses the advisory, and the count drops

### Requirement: Fixes follow the read scope

The fixes, the missing patches and every count SHALL cover only the items
the caller may read.

#### Scenario: AC3 read scope

- **WHEN** unit A and unit B both miss an advisory
- **THEN** a user of unit A sees one item and nothing of unit B
- **AND** an overseer of both sees both items

### Requirement: Licences of SBOM components

When an SBOM is loaded, Cairn SHALL keep, per component, what its
`licenses` say: the SPDX id, else the SPDX expression, else the licence
name, at most 20 per item, each at most 200 characters. The licences SHALL
be data of the list: a caller SHALL see only the licences of the lists they
may read. The Software page SHALL show the licences of each package and
version, and SHALL filter the packages by a licence, also when it is an id
inside an expression, case not counted. The SBOMs loaded before this change
SHALL get their licences without a new upload.

#### Scenario: AC2 licences on the packages

- **WHEN** an SBOM gives log4j-core with the licence `Apache-2.0` and a
  component with the expression `MIT OR Apache-2.0`
- **THEN** the components of the item and the packages of the Software page
  show these licences, and the filter `MIT` finds only the second package

#### Scenario: a unit sees only its licences

- **WHEN** unit B uploads an SBOM that gives a package a licence, and unit A
  has the same package with another licence
- **THEN** unit A sees only its own licence on the package, in the filter
  and in the list of licences; an overseer sees both

#### Scenario: SBOMs loaded before

- **WHEN** the migration runs on lists loaded before it
- **THEN** their items get the licences of the same document, and the time
  and the person of the delivery do not change

### Requirement: Filters of the triage list

`GET /vulnerabilities` SHALL accept, each optional and combined with AND:
`service` (reaches a business service of at least this criticality),
`undecided` (exposures with no decision in force), `opened_since` (exposures
found on or after this UTC day), `epss_min` and `epss_max` (the EPSS score
in this range) and `feed` (named by this feed: a statement of the feed that
the vulnerability affects a package, not one that it does not). The counts
`total` and `items_exposed` SHALL follow every filter. A value out of range,
or `epss_min` above `epss_max`, SHALL answer 422.

#### Scenario: AC1 the quick filters

- **WHEN** a person asks for `service=critical`, `undecided=true` or
  `opened_since` a week ago
- **THEN** only the vulnerabilities that reach a critical business service,
  only the exposures with no decision, or only the exposures of the last 7
  days are listed and counted

### Requirement: My items in the ranked list

With `mine=true`, `GET /vulnerabilities` SHALL list only the items where the
caller's person or one of their teams is the owner, business owner,
technical owner or support team, in the same statement read as the caller.
It SHALL never bring an item of an organization the caller may not read,
and SHALL give an empty list to a caller who is no person of Cairn or with
sign-in off.

#### Scenario: AC2 my items only

- **WHEN** an editor of unit A asks for `mine=true`
- **THEN** only their items and those of their teams are listed
- **AND** an item of unit B is never listed, even when a team of the editor
  is its contact

### Requirement: An unknown CVE says how fresh the data is

`GET /vulnerabilities/detail?id=` for a vulnerability no feed knows SHALL
answer 404 with the usual `detail` and `feeds`: for each feed that is on,
its code, its label and the end of its last successful import, or null when
it never imported. The list SHALL be the same for every signed-in caller.

#### Scenario: AC4 an unknown CVE

- **WHEN** the CVE is unknown, once after the feeds were imported and once
  with no import at all
- **THEN** the answer is 404 with the times of the imports in the first case
  and null times in the second
