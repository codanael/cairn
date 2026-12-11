# Saved searches and favourites

## Why

Roadmap phase 6, item 6.3, step 6 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.0, 3.2 and 6).
People build the same searches again and again, and share them with their
team. Scripts and spreadsheets want the items of a search by URL. The
owner decided (design section 7, questions 4 and 5): read-only roles may
save their own private searches and stars; sharing with an organization
needs a writer of that organization; sharing with everyone needs an
administrator; the export by URL uses the bearer token only. The choices
are in
[ADR 0055](../../../docs/adr/0055-reporting-module-saved-searches-are-definitions.md).

## What changes

- New module `reporting` (package `cairn.reporting`, schema `reporting`).
  It calls the filter engine only through the SQL functions the module
  `cmdb` publishes, and imports only `cairn.cmdb.api` and `cairn.auth.api`.
- Migration 0060: `reporting.saved_query`, `reporting.favourite`,
  `reporting.history`, their triggers (owner from the change set, rights of
  sharing, the check of the query), row level security with policies for
  `cairn_scoped`, and the functions the API calls. No SECURITY DEFINER
  function.
- API: `GET /saved-queries` (`favourites=true` for the stars),
  `POST /saved-queries`, `GET`, `PATCH`, `DELETE /saved-queries/{code}`,
  `GET /saved-queries/{code}/items`, `GET /saved-queries/{code}/export`,
  `PUT`, `DELETE /saved-queries/{code}/favourite`. Two new marks in
  OpenAPI: `x-cairn-own-settings` (a write of the caller's own settings:
  every role may call it; the log keeps it) and `x-cairn-logged-get` (a
  GET that the log of API calls keeps: the export by URL). The export
  reuses the streaming, the limits and the slots of `POST /exports/cis`.
- UI: "Save this search" on the search screen (in its lazy chunk), the
  lazy pages "Saved searches" and the page of a search (items, export,
  export address, star, settings, copy, delete), and "My searches" (the
  starred searches) under the search box of the item list, loaded with
  `@defer` after the list. A menu link "Saved searches".

## Out of scope

- Dashboards and their stars (steps 11 and 12).
- A screen for the history of a shared search (the versions are kept).
- Ordering the stars by hand (a new star goes last).
- Links with a secret inside the address (design question 5: no).
