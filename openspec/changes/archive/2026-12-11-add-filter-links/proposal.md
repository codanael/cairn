# Links, contacts and identifiers in filters

## Why

Roadmap phase 6, item 6.1, step 2 (design
`docs/design/phase6-search-quality-reporting.md`, sections 2.1, 2.4, 2.5
and 6). The filter engine of step 1 tests the fields of an item only.
People also search by what is around an item: "servers that run an
application owned by team X", "applications with no instance", "the host
with this serial number". Decisions in
[ADR 0053](../../../docs/adr/0053-links-contacts-and-identifiers-in-filters.md),
under the safety rules of ADR 0052.

## What changes

- Migration 0057: link tests (`rel`, `direction`, `where`, `link`,
  `count`, nested 3 levels deep), contact tests (`contact`, `party`,
  `members`) and the fields `identifier:<kind>` in the filter engine. The
  functions of migration 0056 that change are replaced in full; three new
  ones (`cmdb.filter_link`, `cmdb.filter_contact`,
  `cmdb.filter_identifier`) and a helper for the attributes of a link. All
  SECURITY INVOKER, no table, no index.
- API: the query model of `POST /search/cis`, `POST /search/check` and
  `GET /search/sql` takes the new conditions; `GET
  /classes/{code}/filter-fields` lists the kinds of identifier. OpenAPI and
  the UI client regenerated.

## Out of scope

- The search screen (step 4), search inside attributes (step 3).
- Link tests "at any depth" (design question 11).
