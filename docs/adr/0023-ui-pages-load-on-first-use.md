# ADR 0023: UI pages load on first use

- Status: proposed
- Date: 2026-12-09

## Context

The first download of the UI (the "initial" files of `ng build`) grew to
538 kB, over the 500 kB warning budget in `ui/angular.json`. Every page was
in it, even the pages that only administrators open, and rarely. About ten
planned features will each add 5 to 15 kB of UI code. The owner chose to
split the UI instead of raising the budget.

## Decision

- **Only the start pages are in the first download**: the shell (menu,
  sign-in), the item list, the item page, the sign-in pages and "Page not
  found". Every other page is a route with `loadComponent` in
  `ui/src/app/app.routes.ts`: the browser loads it when the user opens it.
- **One download per area.** Pages that are used together share one entry
  file that only re-exports them, such as `party-pages.ts` (organizations,
  teams, people) and `catalog-pages.ts` (product models, lists). A single
  page is loaded from its own file (`jobs.ts`, `access-page.ts`).
- **What the first download needs stays in small files.** Guards
  (`partyWriters`, `apiLogReaders`), menu checks (`mayReadApiLog`) and
  helpers used by other pages (`overseers` in `access.ts`) never live in a
  page file: importing a page file from eager code brings the whole page
  back into the first download. A page file keeps re-exporting what moved,
  so older imports (tests) still work.
- **API calls stay in API service classes.** Calls of a page that loads on
  first use may go in a service of their own (`CatalogApi`,
  `MetamodelApi`); its code then goes into that page's download.
- **The budget stays at 500 kB.** We aimed to stay at or under about 450 kB,
  to leave room for features that must be in the first download. On
  2026-12-12 the owner raised the aim to 500 kB for the UI rework
  (ADR 0061), so the item page can stay in the first download.

## Consequences

- The first download went from 538 kB to 400 kB (raw, production build).
  Opening an administration page the first time costs one more small
  request (2 to 12 kB compressed).
- Angular's chunk optimizer (`NG_BUILD_OPTIMIZE_CHUNKS`) runs when there are
  3 or more lazy chunks. It is left at its default: with the start pages
  above it keeps the first download small. We did not need to change the
  build command, `ui/package.json` or the CI.
- A new page that is not one of the start pages uses `loadComponent`. A
  test (`tests/test_ui_bundle.py`) fails when a route other than the start
  pages is eager.
