# ADR 0038: Software lists: an SBOM is a run, not claims

- Status: proposed
- Date: 2026-12-10

## Context

Phase 5, step 2 (roadmap 5.1, part 2). Cairn must know what software each
item has, from SBOM files that people upload and from sources that push
them (a CI pipeline, later Xray and Tanium). An item has hundreds or
thousands of components: they are not CIs and not attribute claims (ADR
0037). An SBOM is a full list by definition. Step 1 left the package tables
unreadable for `cairn_scoped`, because a row of `vuln.package_version` says
"somebody has this version". No new dependency, extension or SECURITY
DEFINER function.

## Decision

- **A software list is what one source says about one subject.**
  `vuln.software_list` (one row per source and subject), `vuln.software_item`
  (its components) and `vuln.list_ci` (the items it reaches). The subject is
  an item, or an artifact hash (`image_digest`, `file_sha256`) that items
  hold in `cmdb.ci_identifier`. A new delivery of the same source for the
  same subject replaces the list: only the components that changed are
  written. The same file again (same SHA-256 of its canonical JSON) changes
  nothing. Two sources on one item keep two lists: the inventory is the
  union, and no winner rule is needed.
- **An SBOM is a run of the reconciliation engine, not claims.** The file
  is the payload of a source record, stored once. An upload on the item page
  is a run of the built-in source `sbom-upload` (kind `file`, no owner
  organization, like `manual-import`), done at once, by the caller, in one
  statement (`vuln.upload_sbom`). A push source sends records of the types
  `sbom` and `packages` in its normal runs; the worker loads them one per
  transaction, after the parties and before the apply, as the source.
  Records of these types never go through the mapping or the matching of
  items, and **never create an item**. A record whose subject no item holds
  waits in the review queue (`unmatched`); a person can link it to an item
  or ignore it, like any record. A record that disappears from a full run
  loses its list after the missing grace of the source.
- **Formats.** CycloneDX JSON 1.4, 1.5, 1.6 and 1.7 only (1.7 added in
  migration 0091, step p9s1; the list of versions is one constant in Python,
  `vuln.sbom_versions()` in the database). Python checks the file
  with the standard library before the database sees it: 10 MiB at most,
  JSON nesting 100 levels at most, no text over 1 MiB, no NaN or infinity,
  no NUL or lone surrogate, at most 50,000 components. The database checks
  the format, the count and the nesting again (components nested 32 levels
  at most), since a pushed record does not pass through the API reader. Nested components and
  the components of the main component are found. A component without a
  readable purl is kept on its list, with its name and version, counted as
  "not identified" and never matched. Duplicate components (same package
  and version) are one item; duplicate `bom-ref` values do not break the
  load. `direct` comes from the `dependencies` of the main component.
  1.7 details: a component with `isExternal: true` is not part of the
  product (the environment gives it): it is not read, and gives no exposure.
  Only a file of version 1.7 is read this way; 1.4 to 1.6 are read as
  before. The components nested in it are not read either, since they are
  parts of it: this is a choice of Cairn, as the specification does not
  say it. A nested component that says `isExternal: false` itself (or gives
  a value that is not a boolean) stays listed: this is the safe side for
  CVEs. The list keeps how many components it left out (`external_count`,
  nested ones included) and the screens say it. `versionRange` is never
  read as a version. The entries of `licenses` are read, names and
  expressions mixed: at most 20, each cut at 200 characters.
- **Who may upload.** The class right `update` on the item and the write
  scope of its organization, checked in the database (`CMD03`, 403). A
  deleted item takes no SBOM.
- **Who reads what.** The three list tables have row level security on the
  organization (`org_id` of the list, of each `list_ci` row). A list
  reaches an item of another organization only through a hash: that item's
  unit sees it through its own `list_ci` row. A `list_ci` row is also
  readable when the caller reads its item now, so an item that moved to
  another unit brings its software along. Every reader joins `cmdb.ci` as
  the caller, so an item that moved disappears at once for its old unit.
- **The package catalogue is global, the counts are not.** As the design
  says (section 3: `package`, `package_version` are global, "every role, but
  see below"), `cairn_scoped` may read and add rows of `vuln.package` and
  `vuln.package_version` (policies `true`). The loader runs as the caller,
  and must find the rows that another unit added, without a SECURITY
  DEFINER function. What a unit may learn stays tied to its lists:
  - no endpoint lists the catalogue: `GET /software` lists only the
    packages that are on at least one list item the caller reads, and every
    count is a count of readable items;
  - `GET /software/versions` and `GET /software/installs` answer 404 for a
    package the caller sees on no item, and a 404 is the same whether the
    package exists or not;
  - the upload answer does not say whether a version was new to Cairn.
  A scoped SQL user could still read the catalogue with a query of its
  own. Only the API and the worker connect to the database, so this is
  accepted. The guard of step 1
  (`tests/test_vuln_packages.py`, "a scoped caller reads no package") is
  replaced by this decision.
- **Identifier kinds** `purl`, `cpe` and `file_sha256` are data in
  `cmdb.identifier_kind`. An item that holds a `purl` or `cpe` counts as a
  list of one package when matching comes (step 4).

## Consequences

- Phase 8 (Xray) and Tanium send `sbom` and `packages` records with no
  change of schema; `via = record_link` is one more branch in
  `vuln.list_targets`.
- A 50,000-component SBOM loads in about 8 seconds on PostgreSQL 16 (6 for
  a replacement, 0.5 for the same file).
- Each upload keeps its file as a record of the `sbom-upload` source: the
  history of the uploads stays, as for every run.
- When an item moves to another organization, the `org_id` of its list is
  stale until the next delivery; readers join `cmdb.ci`, so nothing leaks,
  and the new unit reads the list (and replaces it) through the item.
- Re-reading a version key or a purl form (ADR 0037) needs no reload: the
  lists point to package rows.
