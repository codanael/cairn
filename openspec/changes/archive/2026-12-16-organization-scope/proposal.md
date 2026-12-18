# UX plan step U18: the organization scope in the top bar

## Why

Idea 13 of the UX plan. Overseers and administrators read several
organizations. Today each list page has its own "Organization" filter, so
they choose the same organizations again on every page, and a link they
share does not keep the choice.

## What changes

- The list operations that have the filter `organization` take `scope`
  (repeated: `?scope=<id>&scope=<id>`): the items of these organizations,
  of the organizations under them, and always of the shared organizations
  (`shared_read`, the shared IT infrastructure). With `organization` too,
  both hold. `GET /cis`, `GET /vulnerabilities` and its detail, exposed
  items, decisions and trend, `GET /patches` and `GET /patches/items`, and
  the data quality reads. One SQL function, `party.organization_filter`
  (migration 0077), turns the filters into the organizations a read keeps;
  it runs as the caller, so the scope only narrows.
- The MultiSelect part (`ui/src/app/ui/multi-select.ts`), in the tick-box
  form of the design board: "All …" first, then one native tick box per
  value.
- The button "Organizations" in the toolbar of the top bar, only for a
  person who reads more than one organization (shared ones not counted).
  Its panel (loaded on first use) holds the MultiSelect, "Shared IT is
  always shown: …", "Show 2 organizations" and "Cancel".
- The scope is kept in the address as `?org=<id>,<id>`. The router's
  serializer adds it to every internal address that has none, so it stays
  from page to page and in the links of a page.
- The item list (its views and export too), Vulnerabilities and the page of
  a CVE, Patches and the page of an advisory, Data quality and the page of
  a rule follow the scope. Their own "Organization" filter offers only the
  organizations of the scope, and a new scope clears it.

## Why a new key `org`

The key `organization` is the filter of a page: one organization, exactly
that one (no shared items). People and Teams read it as "the people of this
organization". Carried to every page, it would set these filters, and the
lists could not show "only Demo IT" any more. So the scope has its own key,
and the filter of a page follows it instead of contradicting it.

## Out of scope

- Home and its blocks, To do, Sync runs and Jobs (no organization filter in
  their APIs), Search, Dashboards, Saved searches, End of support,
  Locations, Software, Organizations, Teams and People do not follow the
  scope yet.
- The chip form of the MultiSelect (inside a Combobox): no screen needs it.
