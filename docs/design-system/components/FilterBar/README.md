# Filter bar

Narrows a list: a search field, one chip per active filter, "Add filter", "Clear all". Above the table, below the page header.

**Markup.** `.c-filterbar[role="group"][aria-label="Filters"]` > search (`.c-input-wrap.c-filterbar__search`) + `span.c-filter` per filter (`button.c-filter__edit` with `.c-filter__name` and `.c-filter__value`, then `button.c-filter__remove[aria-label="Remove filter Criticality"]`) + "Add filter" menu button + "Clear all" (shown when at least one filter is active).

**Behaviour.** Filters apply at once and are written into the URL so a filtered list can be shared. Editing a chip opens a popover with the filter's control (checkboxes, combobox, date range). Several values in one filter mean OR; several filters mean AND. The result count in the table toolbar is a live region.

**Keyboard.** Each chip has two stops: edit, remove. After removing, focus moves to the next chip or to "Add filter".
