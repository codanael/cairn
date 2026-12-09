# Button

A button does one thing on this page; its label is a verb: "Save", "Add relationship", "Delete item".

**Variants.** `.c-btn--primary` (`accent`): the one action the page or dialog is for; at most one per view. `.c-btn` (secondary): every other action. `.c-btn--quiet`: actions in toolbars, tables, menus, and "Add …" links inside sections. `.c-btn--danger` (`error-fill`): only the confirming button of a destructive dialog.

**Sizes.** Default `control-md` (32 px); `.c-btn--sm` (28 px) in toolbars, table rows, filter bars; `.c-btn--lg` (40 px) only in empty states.

**Icon button.** `.c-btn--icon` with `aria-label`; wrap in `.c-tooltip-anchor` with a `.c-tooltip` (`aria-hidden`, shows the same words after 400 ms on hover and at once on focus). Use an icon alone only for close, more actions, copy, hide navigation, print and export in tight toolbars.

**Group.** `.c-btn-group` for a choice between 2–4 views (density, chart period); `aria-pressed` on each button.

**States.** Hover `bg-hover` / `accent-hover`; focus ring `focus-ring`; disabled via `disabled` (or `aria-disabled="true"` when the button must stay focusable to explain why); loading: `aria-busy="true"`, a `.c-spinner` and a present-tense label ("Saving"), shown only after 300 ms.

**Keyboard.** Enter and Space activate. Never put a click handler on a `div`.

**Don't.** Two primary buttons. "Submit", "OK", "Click here". Hint text that repeats the label.
