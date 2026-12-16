# UI overhaul, step 9: top bar functions, dark theme, clean-up

## Why

Step 9 of 9, the last one, of the UI overhaul
([ADR 0061](../../../docs/adr/0061-ui-overhaul-design-system-adopted.md)).
Every page now uses the design system. The top bar still lacks what the
plan gives it: suggestions under "Find an item", a way to look at a past
date, and a place for the display choices (theme, row height). The dark
theme exists in the tokens but is switched off.

## What changes

- "Find an item" suggests items by their name, from the item list API
  (`GET /cis?q=…&limit=8`). It is a combobox with a listbox
  (`ui/src/app/ui/combobox.ts`, WAI-ARIA APG), loaded in a `@defer` block
  on the first click or key in the field, so it is not in the first
  download. Down and Up choose, Enter opens the chosen item, Escape closes
  the list. Enter with no chosen suggestion still opens
  `/?in=everywhere&q=<words>`. A polite live region (no `role="status"`)
  says how many items were found; an answer that comes after Enter or
  Escape opens no list.
- The top bar has a toolbar on the right: "Past date" (calendar icon),
  "Display", the name and roles, "Sign out". It is one stop of the Tab
  key and reaches "Sign out" first, so the order of the Tab key stays
  navigation, "Find an item", "Sign out", page. Left, Right, Home and End
  move between its buttons.
- "Past date" opens a small panel with a day field. "Open" (or Enter)
  goes to Search at the end of that day (`/search?query={"v":1,"at":…}`).
  Search already shows the banner of a past date.
- "Display" opens a panel with the theme (Light, Dark, System), the row
  height of tables (Compact rows, Comfortable rows) and a switch for the
  "/" key. Each choice is kept in the browser only when the person changes
  it. Both panels load on first use (`@defer`).
- The "/" key puts the focus on "Find an item" once the person turns the
  switch on. It is off by default (WCAG 2.1.4); see "Not as planned".
- The theme sets `data-theme` on `<html>`; "System" follows the operating
  system and its changes. A printed page is always light. Every page was
  checked in dark (screenshots and a contrast scan of 46 pages, graph,
  charts, dialog, side panel and menus included); no page needed a fix, so
  `index.html` no longer forces light.
- Clean-up: no page or style uses the old variable names (`--ink`,
  `--muted`, `--line`, `--link`, `--error`, `--soft`) any more; they are
  replaced by their tokens. `styles.css` is 15 kB (under 24 kB). No rule of
  `styles.css` is unused, so none was removed.
- Docs: `docs/ui-design.md`, `docs/design-system/layout.md`,
  `docs/design-system/handoff.md`, `ui/README.md`, ADR 0061 (an update).
- First download ("Initial total" of `npm run build`): 476.30 kB before,
  485.42 kB after (limit 500 kB).

No back end, no migration, no API change.

## Not as planned

- The "/" key is off by default, not on: `tests/test_e2e_shell.py` checks
  that "/" on the page does nothing, and tests are not edited. A person
  turns it on in "Display".
- The old variable names stay defined in `styles.css` (no page uses them):
  `tests/test_ui_design_system.py` (ac2) asks for them.
- The new controls of the top bar are in a toolbar (one Tab stop) because
  `tests/test_e2e_shell.py` pins the order of the Tab key from "Find an
  item" to "Sign out" to the page.
- No `tests/test_ui_bundle_500.py`: `tests/test_ui_bundle.py` already
  checks that "Initial total" is at most 500 kB.

## Out of scope

The organization scope in the top bar (decision Q4).
