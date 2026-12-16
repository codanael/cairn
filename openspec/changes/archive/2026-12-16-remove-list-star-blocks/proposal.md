# UX plan step U19: no "My searches" and "My dashboards" on the item list

## Why

The UX plan (step U19) removes these two blocks from the item list once
the owner agrees: since U5 and U9 they show the same links twice. The
saved searches are in the view picker of the list (U9), and the starred
searches and dashboards are on Home (U5) and in the menu.

## What changes

- The item list no longer shows "My searches" and "My dashboards"; their
  components (`my-searches.ts`, `my-dashboards.ts`) are removed.
- The pages "Saved searches" and "Dashboards" say that a star puts an item
  on Home.

## Out of scope

- Home, the view picker and the stars do not change.
