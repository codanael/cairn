# Identifiers, uniqueness rules and a duplicates report

## Why

Roadmap phase 3, item 3.3 [Uniqueness rules; Duplicate detection]. Items
need their serial numbers, host names, MAC addresses and other keys, kept
apart from their attributes (principle 5 of the data model), so that the
same thing is not recorded twice and reconciliation (item 4.1) can match on
them later. [ADR 0024](../../../docs/adr/0024-identifiers-and-uniqueness-rules.md)
gives the decisions.

## What changes

- Migration 0022: `cmdb.identifier_kind` (7 kinds, each with a
  normalization), `cmdb.ci_identifier` and its history, uniqueness rules
  (`cmdb.uniqueness_rule`, its history) and the key table
  `cmdb.ci_unique_key` that enforces them; triggers for rights, validation,
  history and keys; row level security on the new tables. The CSV import of
  items (`cmdb.import_cis`, rewritten from migration 0020) reads
  `identifier:<kind>` columns.
- A value a rule refuses raises the new SQLSTATE `CMD05` (409).
- API: `identifiers` on `POST /cis`, `PATCH /cis/{id}` and the item;
  `GET /identifier-kinds`; `GET`, `POST /cis/{id}/identifiers`,
  `DELETE /cis/{id}/identifiers/{identifier_id}`; `GET`, `POST
  /uniqueness-rules`, `DELETE /uniqueness-rules/{id}`,
  `GET /uniqueness-rules/history`; `GET /reports/duplicates`.
- Web UI: identifiers on the item page and in the item form, a "Uniqueness
  rules" page and a "Possible duplicates" page (in the lazy chunk of the
  catalog pages).
- The large seed gives serial numbers to servers and host names and MAC
  addresses to VMs, with 4 shared host names.

## Out of scope

Identification rules and matching of incoming records (item 4.1), a
"reliable for matching" flag on kinds, kinds that administrators add (the
kinds are seeded by the migration), merging two duplicates, identifiers in the
small demo data.
