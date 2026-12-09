# Drawer (side panel)

A panel from the right for a side task that keeps the page in view: where a value comes from, quick edit of a few fields, a row's details from a table.

**Markup.** `dialog.c-drawer` opened with `showModal()` > `.c-drawer__head` (`h2`, `.c-drawer__sub`, close) + `.c-drawer__body` + `.c-drawer__foot` (primary first). Width `drawer-width` (480 px), full height, `shadow-2`, slides in over `duration-slow`.

**Where does this value come from.** Each source as a `.c-source` (value, then source · origin · time UTC · priority); the shown one has `.is-winner` ("(shown)"). End with what to do to change it.

**Focus.** As Dialog: focus moves in, stays in, Escape closes, focus returns.

**Don't.** Long forms (use a page), or a drawer opening another drawer.
