# UI overhaul, step 7, part B: the Reports pages

## Why

Step 7 of 9 of the UI overhaul
([ADR 0061](../../../docs/adr/0061-ui-overhaul-design-system-adopted.md)).
The Reports pages (search, saved searches, data quality, dashboards) and
the pages that start from a search (delete or change many items) and the
copy of an item still had the old look. People use them to answer
questions about the estate, so they should read like the other pages:
a page header, the same tables, messages, fields and charts.

The Security and Sources pages move in another change, at the same time.

## What changes

These pages use the shared parts of `ui/src/app/ui/`: Search, Saved
searches and one saved search, Data quality, one rule and the rule
editor, Dashboards, one dashboard and the dashboard editor, Delete items,
Change items and Copy an item.

- A page header (`ui/page-header.ts`) with the `h1`, a short meta line
  where it helps, and the actions of the page ("New search", "New
  dashboard", "New rule", "Edit", "Edit the rule", "Edit the filter").
- Tables of the design system (`table[appTable]`) in a named scroll
  region, the table toolbar with the count, and the pages
  (`ui/pagination.ts`). The search engine pages up to an offset of
  10,000 (the data quality list up to 100,000): there is still no "Next"
  past it (`maxOffset` of `ui/pagination.ts`), and "Page X of Y" counts
  the pages of the whole list.
- Messages (`ui/message.ts`), "Loading…" (`ui/loading.ts`), facts
  (`ui/facts.ts`) and sections (`ui/section.ts`) with the same words. "Needs
  a fix" on the lists of saved searches and dashboards is a status pill: it
  needs action.
- The forms (dashboard editor, rule editor, copy of an item, the ids of
  the bulk pages) use the fields of step 5: label above the field, the
  error under it, the sticky action bar at the bottom.
- Search at a past date: the line "The CMDB as it was on …" is now a
  banner under the page header (new `ui/banner.ts`), with "Back to today".
  It keeps its id `s-as-of`.
- Delete items and Change items keep their three steps, now shown as a
  numbered step line (`ui/steps.ts`, `ol[appSteps]`, the same component
  as the imports of the other part of step 7), the current step marked
  with `aria-current="step"` and the steps before it "(done)" for screen
  readers.
- Charts (new `ui/chart.ts`): the bars and the line of the dashboards and
  the trend of each data quality rule take their colours from the data
  tokens (`--data-1`, `--data-2`, `--data-grid`) through the classes
  `c-chart__*`. A count keeps the class `number` and takes the size of a
  number tile (`c-tile__value`). The numbers stay in a table too.
- Labels, names of forms, regions, buttons and links, ids (`s-sentence`,
  `s-as-of`, `s-at`, `bulk-*`, `s-delete-ticked`, `s-change-ticked`,
  `rule-items`…) and texts that people and tests use stay the same. On a
  dashboard, only the widgets are a `section` with an `h2`, and each is a
  region named by its title. Confirmations stay inline: step 8 moves them
  to dialogs.
- `docs/ui-design.md`: rules for charts, steps and the banner of a past
  date.
- `styles.css` does not change: the old rules these pages used are still
  used by pages that are not moved yet.
- First download ("Initial total" of `npm run build`): 466.31 kB before,
  466.76 kB after (these pages load on first use; the arrow icons of a
  sorted column are now in the first download, as the table of the item
  list imports them).

No back end, no migration, no API change.

## Not as planned

- The search page sorts its columns with its own button, not with
  `th[appSort]` of `ui/table.ts`: using that one from a page loaded on
  first use put its code in the first download (1.6 kB more).

## Out of scope

Security and Sources pages (other part of step 7), dialogs and the
banner in the top bar (steps 8 and 9).
