# Combobox

Pick one item, person, team or organization from thousands by typing part of its name.

**Markup.** `.c-combobox` > `.c-combobox__control` > `input.c-combobox__input[role="combobox"][aria-autocomplete="list"][aria-expanded][aria-controls][aria-activedescendant]` + `chevron-down`; `ul.c-listbox[role="listbox"]` > optional `li.c-listbox__group` headings > `li.c-option[role="option"][aria-selected]` with `check` icon (`.c-option__check`), name, `.c-option__end` (criticality or count) and `.c-option__sub` (class · organization).

**Behaviour.** Search starts at 2 characters, 250 ms after typing stops; the list shows at most 50 results grouped by type, best match first. Loading shows `.c-listbox__status` with a spinner after 300 ms. No match says so and suggests what to try. Hidden items are never offered.

**Keyboard.** Down opens and moves; Up moves; Enter picks; Escape closes (a second Escape clears); Tab leaves and keeps the picked value. The active option is shown by `bg-hover` and an outline, not colour alone.

**States.** As Text field; the focus ring wraps the whole control. Error: `aria-invalid="true"` on `.c-combobox`.
