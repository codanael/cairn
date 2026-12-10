# Menu

A short list of actions behind a button: "More actions" on a page or row, the user menu, "Add filter".

**Markup.** `span.c-menu-anchor` > `button[aria-haspopup="menu"][aria-expanded][aria-controls]` + `ul.c-menu[role="menu"]` (`.c-menu--start` to align left) > `li[role="none"]` > `button.c-menu__item[role="menuitem"]` (optional icon, `.c-menu__end` for a shortcut). `li.c-menu__sep[role="separator"]` before destructive items; `.c-menu__item--danger` in `error-text`. `aria-disabled="true"` for an action not allowed now. `.c-popover` is the same box for non-menu content (column chooser).

**Keyboard.** Enter, Space or Down opens on the first item; Up opens on the last; Up and Down move; Home and End jump; Enter runs; Escape closes and returns focus to the button; Tab closes.

**Content.** 3 to 9 items, verbs first. A disabled item says why on focus (tooltip) or in the label.
