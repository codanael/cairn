# UX plan step U9: the item list, part 1 (views, "More", "Search in" folded)

## Why

Ideas 4, 5 and 8 of the UX plan, and its section 5.2. A person opens the
item list to see "their" items most of the time, but the list always
started with every item. Saved searches were only links under the search
box. The page header had four actions of the same weight. The choice
"Search in" took room for a choice few people make.

## What changes

- **A view picker** ("View: All items ▾", the Menu part) above the
  filters: "All items", "My items" (with sign-in on), "Changed this week",
  then the saved searches the person starred and those shared with them
  (15 at most), then "All saved searches…". A view is in the address:
  `?view=mine`, `?view=changed`, `?view=saved:<code>`, `?view=all`. Each
  choice is a link: it keeps the filters and goes back to the first page.
- **The filters narrow the view.** A view is a query of the filter engine
  (`POST /search/cis`); each filter of the list (words, class,
  organization, criticality, end of support, product model, retired items)
  adds one condition. The rows show in the same table. A line next to the
  picker says what the view holds; a saved search links to its page.
- **A default view per profile** (section 5.2): "My items" for Editor,
  "Changed this week" for Data care, "All items" for the others and with
  sign-in off. It applies to the bare address only, and is written into the
  address (`replaceUrl`). An address with a key of the list (`q`, `in`,
  `class`, `organization`, `sub`, `criticality`, `eol_status`,
  `product_model`, `retired`, `offset`, `view`) opens as before: old links
  keep working.
- **"More"** (the Menu part): "Import from a CSV file", "Import with a
  column mapping" and "Deleted items" move into it, with the same names.
  "New configuration item" stays the primary action. A person with none of
  these rights gets no "More".
- **"Search in" folded** under "Search options" (a `<details>`). It is
  open, with "(1)", when "Everywhere" is chosen, so nothing is hidden by
  surprise. `in=everywhere` works as before.
- First download ("Initial total"): 495.59 kB before, 497.99 kB after
  (limit 500 kB). The picker, "More" and the run of the views are in lazy
  chunks; the item list keeps the names of the views only
  (`ui/src/app/items-view.ts`). The picker hands the run of the views to the
  list (`VIEW_HOST`): a dynamic `import()` in the eager list added 4 kB of
  framework code to the first download.

No back end, no migration, no API change: `GET /saved-queries`,
`GET /saved-queries/{code}` and `POST /search/cis` exist, and the value
`me` of a contact test came with step U4.

## Not as planned

- **Security has no default view yet.** The plan names "Items with an open
  exposure", but the filter engine has no test on exposures (they are in the
  module `vuln`). Security gets "All items" until the engine has one.
- **The default views are built into the UI, not seeded as shared saved
  searches.** "My items" is the query of Home (step U4 seeded no search),
  and "Changed this week" is one condition. An administrator cannot change
  them yet; seeding them is a migration for a later step.
- The links "← All configuration items" of the item page, the form and the
  imports still go to `/`, so an editor gets "My items" there. Step U11
  reworks the header of the item page.
- Old tests changed, each with its reason in a comment: the three actions
  are menu items now (`test_e2e_edit.py`, `test_e2e_lifecycle.py`,
  `test_e2e_recon_import.py`, `ci-list-layout.spec.ts`, `ci-list.spec.ts`
  AC10 counts no menu button); "Search in" is under "Search options"
  (`test_e2e_search_everywhere.py`); an editor lands on "My items"
  (`open_item_list` of `test_e2e_sign_in.py` opens `?view=all`;
  `test_e2e_shell.py`, `test_e2e_topbar.py`, `test_e2e_api_log.py`,
  `test_e2e_rights.py`, `test_e2e_tenancy_grants.py`, `api-log.spec.ts`);
  the fake of saved searches in `home.spec.ts` also answers the picker.

## Out of scope

Tick boxes, the bulk bar, columns, export, "More filters" and the peek
drawer (step U10). Removing "My searches" and "My dashboards" from the
list (step U19).
