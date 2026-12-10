# ADR 0044: The NVD feed, matching by CPE, and NVD over OSV

- Status: proposed
- Date: 2026-12-10

## Context

Phase 5, step 6 (roadmap 5.2, part 2). ADR 0006 chose NVD as a feed and ADR
0039 fixed the layout of the mirror. NVD has about 300,000 CVEs. Its
records give a description, CVSS metrics of several versions and sources,
and "configurations": CPE names with version bounds. Most products of an
estate that are not packages (appliances, servers like Apache HTTP Server,
commercial software) are only known to NVD by a CPE name. OSV gives exact
package ranges for libraries, and often a CVSS vector, sometimes before NVD
has analysed the CVE. No new dependency, extension or SECURITY DEFINER
function.

## Decision

- **The mirror holds pages of the NVD API 2.0** (folder `nvd`, gzip, 2,000
  CVEs each, as the API gives them). The mirror job fetches a full set once,
  then at each run the CVEs modified since the last run (from 15 minutes
  before it), and adds that window to the end of the manifest. A full set
  again replaces everything after 30 days, after 1,000 windows, when the
  last run is older than the 120 days the API allows, or on request
  (`--nvd-full`). It waits between calls as NVD asks (6 seconds, 0.6 with an
  API key), tries a failed call 5 times, sends the API key (read by its
  secret name, `CAIRN_VULN_NVD_SECRET`) only to the API host, and deletes
  the pages of a failed run. The import also reads the yearly files of NVD
  when a folder is filled by hand (`index`), up to 128 MiB unpacked each.
- **The loader** (`vuln.load_nvd`) works like the OSV loader: per record a
  hash and the last modified time; an unchanged or older record writes
  nothing; a rejected CVE is withdrawn and loses its statements.
- **CVSS from NVD**: a CVSS 3.x metric first (3.1 before 3.0), then 4.0,
  then 2.0; for one version, the metric of NVD itself (`Primary`) before the
  one of the CVE numbering authority (`Secondary`). A 3.x score is computed
  from the vector (as for OSV); a 4.0 or 2.0 score is the base score NVD
  gives, in 0 to 10. The ranking needs a score, and most new CVEs come with
  a 4.0 metric only.
- **NVD over OSV for the record**: NVD writes the summary, dates and links
  of a CVE; OSV no longer writes them once NVD did. The CVSS fields have
  their own owner (`vulnerability.cvss_feed`): NVD when it has a metric,
  else OSV. So in the first hours of a CVE, OSV gives the score, and NVD
  takes over when it has analysed the CVE. An advisory that only OSV knows
  keeps its own record.
- **Statements stay per feed.** A version is affected when any feed says
  so (ADR 0042). NVD gives one statement per CPE product (`cpe_vendor`,
  `cpe_product`) with its intervals in the scheme `generic`. Only the
  `cpeMatch` entries marked vulnerable count; the platform part of an AND
  configuration and negated nodes are left out (an AND is read as an OR of
  its vulnerable parts), and the update field of a CPE name is not read: the
  safe side. `versionStartExcluding` is kept as a lower bound that leaves its
  version out (`affected_range.introduced_excluded`). The rule "only the vendor feed counts for its packages" (Red
  Hat) comes with step 8.
- **Matching by CPE is less exact.** A package with a CPE product is also
  matched with the statements of that product; such a match has
  `exact = false`, is marked "less exact" on every screen, and the status
  filter `exact` of the CVE pages leaves it out.
- **Where CPE products come from:**
  - an SBOM component with a CPE and no purl becomes the package
    `pkg:cpe/<vendor>/<product>` (ecosystem `cpe`, scheme `generic`), so it
    is identified;
  - a package with a purl gets the CPE of the first component that gives
    one; a scoped caller may set it only while the package has none
    (policy `package_cpe`), so a unit cannot change a CPE product that
    another unit's matches already use (replaced by ADR 0045: the CPE name
    of a component is matched for its own list only);
  - an item with an identifier of kind `purl` or `cpe` counts as a list of
    one package (`vuln.ci_package`), in the version of the identifier, else
    of the attribute `version` of the item. The matcher puts the table in
    step with the identifiers at the start of each run (no trigger on
    `cmdb` tables). These rows are not software lists: a software list
    belongs to a run and a record of a source (ADR 0038), an identifier
    does not.

## Consequences

- A first import of 300,000 records takes minutes, once: about 8 minutes
  for 300,000 generated records with 2.1 million ranges (generation
  included) on a developer machine with PostgreSQL 16, and 30 seconds for
  20,000 records of the same shape, so the time grows with the number of
  records. `tests/test_vuln_nvd_scale.py` imports 20,000 by default and
  holds the time extrapolated to 300,000 to its limit; the full size is
  run with `CAIRN_VULN_NVD_SCALE=300000`. A window touches a few hundred
  records.
- CPE names are noisy (guessed CPEs in SBOMs, coarse NVD ranges): matches
  by CPE may be false positives. They are marked, can be filtered, and a
  person can decide on them (step 7). The package catalogue is global: in
  this step, the first SBOM that gave a package a CPE product set it for
  every organization, so a wrong CPE (by mistake or on purpose) gave every
  organization that has the package false matches or no NVD match. ADR
  0045 (migration 0049) removes this risk: the CPE name of a component is
  matched only for the items of its own list, and the CPE product kept on
  a package with a purl is no longer matched. A wrong CPE name now gives
  false matches (marked less exact) only to the items of the list that
  holds it.
- NVD is off until an administrator turns it on (`PATCH /feeds/nvd`), once
  the mirror job fills the folder. The mirror job mirrors it by default.
- Undo: see the header of migration 0048.
