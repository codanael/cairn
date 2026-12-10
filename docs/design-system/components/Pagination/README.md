# Pagination

Moves through long lists a page at a time; under the table, with the range and the page size.

**Markup.** `nav.c-pagination[aria-label="Pages"]` > `.c-pagination__range` (live region: "51–100 of 4,812"), `.c-pagination__size` (label + small select: 50, 100, 200), `.c-pagination__nav` (Previous, "Page 2 of 97", Next).

**Behaviour.** Changing the page keeps sort and filters, scrolls the table to its top and moves focus to the table region. The first page disables Previous with `aria-disabled`. Numbers use thousands separators and tabular figures.
