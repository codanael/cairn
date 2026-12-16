# UX plan step U10: the item list, part 2 (bulk bar, tools, Peek)

## Why

Ideas 4 and 10 of the UX plan, and its section 5.2. Bulk changes, the
condition builder, the choice of columns, "As of a date" and "Export" were
only on the search page (`/search`). A person who works from the item list
had to start again there. To look at an item, a person had to leave the
list and come back.

## What changes

- **Tick boxes and a bulk bar** for a person who may change or delete
  items: a tick box before each name, and one in the "Name" header for the
  page. Once one is ticked, a bar says "2 ticked" and offers "Change…",
  "Delete…" (each only with its right) and "Clear the ticks". "Change…" and
  "Delete…" open the 3-step pages `/bulk/update` and `/bulk/delete` with
  the ticked items, the same way the search page does (`openBulk`). The
  ticks stay over the pages of one list and go when the list changes. A
  reader sees no tick box and no bar. No tick box on a list as of a past
  date.
- **The tools of the search page, folded on the list**: "More filters"
  (the condition builder of `/search`, checked by the engine before it
  applies, with a sentence that reads the conditions back), "Columns",
  "As of" (with the banner "The CMDB as it was on …" and "Back to today")
  and "Export". They are the same parts as on the search page, moved into
  their own files (`search-columns.ts`, `search-export.ts`,
  `as-of-banner.ts`, `search-cells.ts`, `placeErrors` of
  `search-query.ts`). Their choices are in the address, `?query=`, in the
  format of `/search?query=`. With them, the list runs on the filter
  engine (`POST /search/cis`), narrowed by the filters and the view.
- **"Peek"**: a quiet button after each name (shown on hover and focus)
  opens the summary of the item in a Drawer: its key facts, its first
  attributes and "Open the item". Escape and "Close" give the list back,
  as it was. A click on the name still opens the item.
- **First download**: 498.16 kB before, 492.15 kB after (limit 500 kB).
  The tools, the bulk bar, "Peek", "My searches" and "My dashboards" share
  one lazy chunk. To make room, the dialog that changes the attributes of
  a relationship on the item page is a `@defer` block too.
- No back-end change. Not done: "Export" of the ticked items alone (the
  plan names it in the bar): the filter engine has no test on the id of
  an item. "Export" of the toolbar exports the whole list.

## Proof

- `ui/src/app/items-tools.spec.ts`: ticks and the bar, a reader, columns,
  as of, export, "More filters", "Peek".
- `tests/test_e2e_items_bulk.py`: a writer ticks two rows and lands on the
  3-step page with both; a reader sees no tick box; columns change; "Peek"
  opens and closes and the list is kept; "More filters" narrows the list.
