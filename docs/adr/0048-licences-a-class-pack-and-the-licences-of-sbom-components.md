# ADR 0048: Licences, a class pack and the licences of SBOM components

- Status: proposed
- Date: 2026-12-11

## Context

Phase 5, step 10 (roadmap 5.4, part 2). The owner's answer to question 8 of
the phase 5 design: "licences as a simple class" covers a class for licence
contracts (publisher, quantity, dates, the items covered), with no
compliance count, plus the open-source licence ids of SBOM components shown
on packages. No licence policy and no keys. The design proposed a column
`licences` on `vuln.package`. No new dependency, extension or SECURITY
DEFINER function.

## Decision

### Licence contracts: a class pack (ADR 0026)

- Migration 0052 adds the class `software_licence` under `ci`, as data and
  without metamodel history, like the packs of ADR 0026: a publisher, a
  kind (lookup list `licence_kind`: subscription, perpetual, support and
  maintenance, enterprise agreement, other), a metric (lookup list
  `licence_metric`: named user, concurrent user, device, processor core,
  processor socket, server or instance, site, other), a quantity, a start,
  an end and a contract reference. The codes must be free, as in ADR 0026.
- A licence is a CI: it has an owner organization, contacts, documents,
  history and row level security. Product owners create and change
  licences in their units through the `ci` right; no new right.
- **The relationship type `licensed_for`** ("covers" / "is covered by
  licence") goes from the licence to the items it covers: hosts, end-user
  devices, applications and their instances, database instances, software,
  container platforms, network and storage devices. Its impact is `none`: a
  licence does not fail with an item. The item page shows the licence in its
  relationships; no new screen is needed.
- The licence may point to the product model it is for (software or
  operating system, ADR 0021).
- **No key or secret.** The contract reference is the number of a contract
  or an order; its help text says so. There is no attribute for a key.
- **No compliance count.** Cairn does not compare the quantity with the
  items covered: metrics differ (cores, users, sites) and the owner did not
  ask for it.
- **One check of integrity**, a small trigger like those of ADR 0026: the
  end is not before the start, and the quantity is at least 1 (empty when
  the contract does not count). It reads only the new row.

### Licences of SBOM components: tenant data, not a column of the package

- The loader keeps what each component's `licenses` say, as given: the
  SPDX id, else the SPDX expression, else the licence name. At most 20 per
  component and per item, each cut at 200 characters. No licence list is
  checked: an SBOM may name a `LicenseRef-...` of its own.
- **They live on `vuln.software_item.licences`, not on `vuln.package`.** The
  package row is global (ADR 0038): every unit reads it. A licence written
  there by the SBOM of one unit would show to every other unit, and a
  `LicenseRef-` can name a product or a company. On the item, the licences
  follow the list and its policies; the Software page shows, per package and
  per version, the union of what the lists the caller reads say. It also
  keeps what each source says (data model principle 6): two SBOMs may give
  different licences for one package.
- The filter by licence matches a licence equal to the text, or an SPDX id
  inside an expression (`MIT` finds `MIT OR Apache-2.0`), case not counted.
  The operators of an expression (`OR`, `AND`, `WITH`) find nothing.
  `GET /software/licences` lists the licences seen, for the filter.
- **The SBOMs loaded before the migration get their licences.** The
  migration loads again each list of kind `sbom` whose record still holds
  the same document (same sha256) and that names `licenses`, as the owner.
  The same document gives the same items; only their licences change. The
  time, the person and the change set of the delivery are put back. Without
  this, the next delivery of the same file would change nothing (ADR 0038),
  and the licences would never come. A list that cannot be loaded again
  (a document the loader now refuses) is left as it was, with a warning:
  this never stops the migration.

## Consequences

- Licence contracts use the screens that exist (item page, forms, CSV import,
  graph, data model page). The large seed has four contracts.
- The Software page and the item page show a "Licences" column only when a
  row names one, so lists without licences look as before.
- A licence policy (allowed or forbidden licences), compliance counts and
  alerts before the end date (phase 7) can come later; they read the data
  stored here.
- The migration reads every SBOM that names licences once. The estate has no
  SBOM in production before phase 5 ships, so this is small.
