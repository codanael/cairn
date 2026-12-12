# UI overhaul, step 4: the item page

## Why

Step 4 of 9 of the UI overhaul
([ADR 0061](../../../docs/adr/0061-ui-overhaul-design-system-adopted.md)).
The item page is the page people use most after the list. It gets the
page header, two columns and a section navigation, so the facts people
look for first are always in the same place and every section is one
click away.

## What changes

- The item page loads on first use, like the other pages
  ([ADR 0023](../../../docs/adr/0023-ui-pages-load-on-first-use.md), note
  of 2026-12-12). The first download went from 448.4 kB to 412.6 kB, so
  the next steps of the overhaul have room. The owner chose this; it can
  be undone.
- New shared components in `ui/src/app/ui/`, each with a style of at most
  4 kB and no literal colour:
  - `detail-layout.ts` (`div[appDetailLayout]`): the main column and the
    side column (320 px). The side column is first in the page: on the
    right on a wide screen, above the main column below 1024 px, first on
    paper.
  - `section.ts` (`section[appSection]`): a section with its `id` and its
    `h2`. It is not a region, so the page keeps its own regions. A
    section without a heading (a panel that has nothing to show) takes no
    room.
  - `section-nav.ts` (`nav[appSectionNav]`, named "Sections"): one link
    per section that shows a heading, with the words of the heading. The
    links wrap (none is out of sight). It stays in view under the top bar
    when the window has room for it (at least 768 by 600 px), and the page
    then keeps a focused element below it (WCAG 2.4.11). A link moves the
    focus to the heading of its section.
  - `print-line.ts` (`p[appPrintLine]`): "Printed from Cairn on
    2026-12-12 10:30 by Ada" on top of a printed page, only on paper.
- The item page (`ci-detail.ts`): page header with the name alone in the
  `h1`, a meta line (class, organization tag, criticality meter, "Support
  ended" when the support has ended) and the actions (Print, Copy, Save
  as template, Delete, Edit last as the one primary action). Side
  column: organization, location, criticality, effective criticality,
  product model, operating system, end of support, lifecycle, created,
  last update. Main column: every section, in the same order as before,
  each `h2` with the same words. The panels stay `@defer` blocks.
- The item at a date (`ci-at-date.ts`) gets the same header, columns and
  section navigation, and a banner with the date.
- Print: no navigation, top bar, section navigation, back link or
  buttons; one column with the side facts first; the print line.

No back end, no migration, no API change.

## Not as planned

- The side column also has the product model and the operating system:
  they belong with the end of support, and the first fact list of the
  page must hold them.
- Each link of the section navigation is named "(heading) section" for
  screen readers (the screen shows the heading only), so it is never
  taken for a link of the side navigation such as "Software".
- The graph already used the graph tokens; it is not changed.

## Out of scope

Forms (step 5), dialogs for the confirm blocks (step 8), the past-date
control of the top bar (step 9).
