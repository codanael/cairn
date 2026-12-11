# The search screen

## Why

Roadmap phase 6, item 6.1, step 4 (design
`docs/design/phase6-search-quality-reporting.md`, sections 2.1, 2.9 and 6).
Steps 1 to 3 built the filter engine behind `POST /search/cis`
([ADR 0052](../../../docs/adr/0052-one-filter-engine-compiled-in-the-database.md),
[ADR 0053](../../../docs/adr/0053-links-contacts-and-identifiers-in-filters.md)).
Nobody can use it without writing JSON. This step gives it a screen.

## What changes

- UI: a new page `/search`, loaded on first use, linked from the main
  navigation as "Search". On it: a class, a text box ("Find in names,
  attributes and identifiers"), the conditions (one per line: field, test,
  value), groups ("All / Any / None of these conditions"), linked items
  (from the relationship rules, 3 levels deep, with "How many"), contacts
  (a role and, if wanted, a person or a team), a sentence that reads the
  search back, the result table with "Choose columns", sort by a click on a
  header, the total and pages.
- The field and test pickers come from `GET /classes/{code}/filter-fields`.
  The ways to link an item come from the relationship rules of
  `GET /metamodel`. Before a search runs, the screen checks that each
  condition is complete, then calls `POST /search/check` and shows each
  error on its condition (or on the class, the text or the columns).
- The query is kept in the address of the page (`?query=<JSON>`), so a
  reload, a bookmark or a link sent to a colleague gives the same search.
  A query longer than 6,000 characters is searched but not kept there, and
  the page says so.
- No change to the API, the database or the OpenAPI document. No migration.

## Out of scope

- "Export", "Save this search", and the bulk actions above the result table
  (roadmap 6.2, 6.3 and 6.6).
- A filter on the attributes of a relationship (`link`): kept when it comes
  in the address, not edited on the screen.
- A link "More filters" from the item list.
