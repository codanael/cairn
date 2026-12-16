# UI overhaul, step 3: page header, data table, messages and the item list

## Why

Step 3 of 9 of the UI overhaul
([ADR 0061](../../../docs/adr/0061-ui-overhaul-design-system-adopted.md)).
The item list is the first page people see. It gets the page header, the
data table and the messages of the design system, so the next steps can
move the other pages with the same parts.

## What changes

- New shared components in `ui/src/app/ui/`, each with a style of at most
  4 kB and no literal colour:
  - `page-header.ts` (`header[appPageHeader]`): title row with the `h1`,
    a meta line and the actions; `breadcrumb.ts` (`nav[appBreadcrumb]`).
  - `table.ts`: `table[appTable]` (header row that stays in view, row
    height from `prefs.ts`, number cells, long values cut and shown in
    full on hover and focus), `div[appTableScroll]` (the named, focusable
    region; it scrolls by itself only when the table is wider than it),
    `th[appSort]` (sort button and `aria-sort`).
  - `table-toolbar.ts` (`div[appTableToolbar]`): the count, and the row
    height "Compact" or "Comfortable" as two radio buttons.
  - `pagination.ts` (`nav[appPagination]`, named "Pages"): Previous,
    "Page 2 of 3", Next.
  - `message.ts` (`p[appMessage]`), `empty.ts` (`div[appEmpty]`),
    `loading.ts` (`p[appLoading]`, shown only after 300 ms, keeps
    `role="status"`), `facts.ts` (`dl[appFacts]`, keeps the class
    `facts`), `status.ts` (pill, criticality meter, end-of-support text,
    organization tag, hidden item).
- The item list (`ui/src/app/ci-list.ts`) uses them, with the same labels,
  texts, links and names. The filters stay as they are (no filter chips).
  The list uses the full width. The rows scroll with the page (one scroll
  bar) and the header row stays in view under the top bar. Only a table
  wider than its region (a narrow window) scrolls in the region, which
  then fits in the window, with the header row at its top.
- When nothing matches, the list says what to do and offers "Clear the
  search and the filters".

The row height is kept in the browser only when the person changes it
(`prefs.ts`). No back end, no migration, no API change.

## Not as planned

- The components use the selector prefix `app` that the lint rules ask for
  (`table[appTable]`, `dl[appFacts]`), not `c` as in the plan.
- "New configuration item" is the first action, not the last: the keyboard
  must reach it first after the top bar (`tests/test_e2e_shell.py`).
- The row height is a pair of radio buttons, not a pair of buttons: the
  list has no button (`ci-list.spec.ts`), and a choice of one of two is a
  radio group.
- Facts, breadcrumb, sort, pill and hidden item have no user on the list:
  the item page (step 4) and the other pages use them.

## Out of scope

The item page (step 4), the other list pages (steps 6 and 7), the
"Display" menu with the row height (step 9).
