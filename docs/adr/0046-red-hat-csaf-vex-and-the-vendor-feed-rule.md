# ADR 0046: Red Hat CSAF VEX, product streams, and only the vendor feed for its packages

- Status: proposed
- Date: 2026-12-11

## Context

Phase 5, step 8 (roadmap 5.2, part 3). ADR 0006 chose the Red Hat security
data as a feed: Red Hat backports fixes without changing the upstream
version, so the version ranges of NVD are wrong for RHEL packages. Red Hat
publishes one CSAF VEX document per CVE (product tree, product status,
remediations). Version order for RPM came with step 1 (ADR 0037), with the
epoch read from the purl qualifier. Hosts and images send their packages as
purls (`pkg:rpm/redhat/openssl-libs@3.0.7-27.el9?arch=x86_64&epoch=1&distro=rhel-9.4`),
but tools do not write the stream the same way (`rhel-9.4`, `redhat-9.4`),
and `rpm -qa` gives no epoch by default. No new dependency, extension or
SECURITY DEFINER function.

## Decision

- **The mirror** (folder `redhat-vex`, ADR 0039 layout). The layout of
  `https://security.access.redhat.com/data/csaf/v2/vex/` (checked on
  2026-12-11 against the site and the Red Hat Security Data Changelog,
  <https://access.redhat.com/articles/5554431>): `archive_latest.txt` holds
  one line, the name of the weekly archive of every document
  (`csaf_vex_<day>.tar.zst`, with `.asc` and `.sha256` beside it);
  `changes.csv` and `deletions.csv` have no header and one line per file,
  `"<year>/cve-<id>.json","<time>"` (ISO 8601, `+00:00`), newest first;
  each document is at its path, in one folder per year. The
  mirror job reads the archive as a stream (`compression.zstd` and
  `tarfile` of Python 3.14, one document at a time) into at most 256 zips by
  the hash of the name, then adds the documents changed or deleted since
  the day before the archive. Each later run fetches the documents changed
  or deleted since the last run (15 minutes before it) into zips added to
  the end of the manifest. A deleted document is written as
  `{"cairn_deleted": {"id", "time"}}`, read as withdrawn. A full set again
  after 30 days, 1,000 runs, 20,000 changes, or on request. Only the host of
  `CAIRN_VULN_REDHAT_URL` is called, TLS checked, no redirect, every file
  limited in size.
- **The loader** (`vuln.load_redhat`) works like the NVD loader (hash and
  time per document). A product status names a product `<stream product>:<component>`;
  the component is an rpm (its purl: name, version with epoch; the
  architecture is dropped), the stream comes from the CPE name of the
  product: `enterprise_linux:9` is `rhel-9`, `rhel_eus:9.2` is
  `rhel-9.2-eus`, `openshift:4.14` is `openshift-4.14`. One statement per
  CVE, rpm name and stream:
  - `fixed`: affected before the fixed version (one range per fixed
    version); `known_affected`: every version (no fix);
  - `under_investigation` alone: affected with no range, so "to check";
  - `known_not_affected` alone: `not_affected`, shown on the CVE page.
- **Product streams are an option** of the feed (`options.streams`, default
  `rhel-8`, `rhel-9`, `rhel-10`). Other streams are not loaded. The streams
  are part of the hash of a document, so after a change the files of the
  feed are applied again once `vuln.feed_file` forgets them.
- **Advisories**: `vuln.patch` (RHSA, RHBA, RHEA of the remediations
  `vendor_fix`) and `vuln.patch_fix` (the statement and the fixed version it
  delivers), for step 9.
- **Only the vendor feed counts for its packages.** For an rpm of the
  namespace `redhat` (`vuln.vendor_kind`), matching keeps only the
  statements of a feed of kind `redhat`, and the CPE name of an SBOM
  component that is such an rpm is not matched (NVD would match it with its
  upstream ranges). A new vendor is one line in `vuln.vendor_kind`.
- **Streams of packages.** `vuln.package_stream` reads the distro of a Red
  Hat rpm as its main stream (`rhel-9.4`, `redhat-9.4`, `el9`: `rhel-9`). A
  Red Hat rpm with no distro is matched with the stream its release names
  (`.el9`), else with every stream: the safe side.
- **No epoch.** An rpm version that gives no epoch takes the epoch of the
  bound it is compared with (`3.0.7-27.el9` against `1:3.0.7-27.el9`), as
  scanners do when the epoch is unknown. Else every package with an epoch
  (openssl has 1) would stay affected for ever.
- **The record** of a CVE comes from Red Hat only while no other kind of
  feed wrote it; OSV and NVD write over it.

## Consequences

- A host is matched with the fixes of the main stream. A host on an
  extended stream (EUS, AUS) is matched with it only when its distro names
  it (`rhel-9.2-eus`) and the stream is in the options; else the main stream
  may say "affected" for a fix that exists in EUS: the safe side.
- Statements are per binary name for fixed products, but Red Hat names only
  the source package for products with no fix (`openssl`, not
  `openssl-libs`). An installed binary package of an unfixed CVE is then
  not matched. A later step can match by the source rpm (the purl qualifier
  `upstream`).
- Several fixed versions of one rpm name in one stream give one range
  "before" each, so a version is affected below the highest of them. This
  happens with the module streams of RHEL 8 (`postgresql:12` and
  `postgresql:15` both fixed in `rhel-8`): an up to date package of the
  older module stream stays affected (the safe side) until matching knows
  the module of a package (its modularity label).
- Since June 2026 Red Hat removes the documents of CVEs that affect none of
  its products (they go to `deletions.csv`): they are loaded as withdrawn,
  so their "not affected" statements go away; a CVE that no other feed
  names is then marked withdrawn, which for Red Hat only means "no
  statement".
- A document larger than 32 MiB is left out of the mirror (logged); the
  largest seen in 2023 is about 6 MB.
- If the Red Hat feed is off, Red Hat rpms get no match at all from other
  feeds. The Feeds page shows the feed off.
- An rpm whose epoch was raised because its version went back is compared
  without its real epoch when the list gives none: rare; give the epoch.
- Undo: see the header of migration 0050.
