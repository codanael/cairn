# Data table

The main way to read Cairn: lists of items, relationships, CVEs, jobs.

**Markup.** `.c-table-toolbar` (count, `.c-bulkbar` when rows are selected, density `.c-btn-group`, Columns popover, Export) → `div.c-table-scroll[role="region"][aria-label][tabindex="0"]` → `table.c-table[data-density]` → `.c-pagination`. Give list pages the remaining height through `--table-max-height` so the header stays visible.

**Header.** Sticky (`thead th`, `z-sticky`). Sortable columns hold `button.c-table__sort` with an arrow; the sorted `th` has `aria-sort="ascending"` or `"descending"`; unsorted arrows show on hover and focus only. Times: "Updated (UTC)".

**Cells.** No wrapping by default; long names use `.c-truncate` (max 32 ch, `--truncate` to change) and show in full on hover and focus. `.is-wrap` for descriptions. Numbers: `.is-num` (right aligned, tabular). The row's item name is a link in `.c-table__primary`; a second line goes in `.c-table__sub`. Empty cells stay empty; never "N/A".

**Selection.** First column `.is-select` with checkboxes; header checkbox selects the page and shows indeterminate for some; selected rows get `.is-selected` (`accent-soft`) and the bulk bar shows "3 selected".

**Density.** Compact (`row-compact`, 32 px) by default; Comfortable (`row-comfortable`, 40 px). Remember the choice per person.

**Empty and loading.** Empty: a `c-empty` in one full-width cell that says why and offers one action ("Clear filters"). Loading: skeleton rows inside `.c-delayed` (appear after 300 ms), `aria-busy="true"` on the table.

**Hidden items** appear as one row with `c-hidden-item`, so counts add up.

**Keyboard.** The scroll region is focusable (arrow keys scroll). Links and checkboxes are in the tab order; no custom grid navigation.

**Print.** Toolbar and pagination are not printed; the header repeats on each page; truncation is lifted.
