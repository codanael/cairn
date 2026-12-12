# ADR 0061: UI overhaul: design system adopted

- Status: proposed
- Date: 2026-12-12

Number: the next free number when this step was written (0060 and 0063
are taken).

## Context

The UI grew page by page on a small base: system fonts, a few grey
colours, one link colour, an orange focus ring. The design system in
`docs/design-system/` (tokens, 45 component notes, Lucide icons, layout,
hand-off notes) was made for Cairn, and `docs/ui-design.md` already said it
replaces the old base once the overhaul starts. The overhaul comes after
phase 6, before phase 7, in 9 steps. This is step 1: tokens, base styles,
icons and rules. Every step keeps all existing tests green, with no edit of
an existing test.

## Decision

- **The design system is the base of the UI.** Colours, sizes, spacing,
  fonts, layers and motion come from its tokens. `tokens.json` stays the
  one source. `docs/design-system/handoff/build-tokens-css.py` writes
  `ui/src/tokens.css` (and its hand-off copy); `ui/src/styles.css`
  imports it first. A test checks that the committed file is the output of
  the script.
- **Dark only by the attribute.** The dark tokens are only under
  `[data-theme="dark"]`. The build script no longer writes a
  `prefers-color-scheme` copy: the app sets `data-theme` itself, also for
  "System" (from `matchMedia`). One place decides the theme, and the CSS
  is smaller. Until every page is moved, `<html data-theme="light">`
  forces the light theme.
- **A bridge for the old names.** `--ink`, `--muted`, `--line`, `--link`,
  `--error`, `--soft` now point to tokens (`--text`, `--text-muted`,
  `--border`, `--text-link`, `--error-text`, `--bg-sunken`), and
  `--error-bg` is the token itself. Every page gets the new colours with no
  template change. The bridge goes in the last step, when no page uses the
  old names.
- **Icons: Lucide 0.460.0 (ISC), no package.** One TypeScript file per
  icon under `ui/src/app/ui/icons/`, made from the SVGs of the design
  system; `ui/src/app/ui/icon.ts` draws the icon it is given. A page pays
  only for the icons it uses. No npm dependency: the 31 icons are copied,
  with the ISC notice in `ui/public/third-party-licences.txt`, which is
  served with the UI.
- **Display choices in the browser, only on change.** `ui/src/app/ui/prefs.ts`
  keeps theme, table density and closed navigation groups in
  localStorage under `cairn.prefs`. It reads them once and writes only when
  the person changes a value: after sign-in, the browser storage stays
  empty (a test of the sign-in pins this).
- **Rules** in `docs/ui-design.md` ("Cairn rules"): tokens only (no
  literal colour in `ui/src/app/ui/`), `c-` and `u-` class names, one
  primary button per view, one file per icon, names of the shell, toasts
  only for new flows, all sections of the item page visible.

## Consequences

- The first download grows by the size of the tokens: "Initial total"
  went from 408.70 kB to 417.18 kB (limit 450 kB then; the owner raised it to 500 kB on 2026-12-12, ADR 0023). `styles.css` must stay
  under 32 kB, and under 24 kB once the old rules are gone.
- Old rules of `styles.css` stay until the last page that uses them is
  moved; each later step deletes what it no longer needs.
- A change of a token is a change of `tokens.json` and a run of the build
  script, never an edit of `tokens.css`.
- The dark theme cannot follow the operating system without JavaScript.
  Cairn needs JavaScript anyway.

## Update, step 9 (2026-12-12)

- Every page was checked in the dark theme, so `index.html` no longer
  forces light. The app sets `data-theme` from the Display menu of the
  top bar (Light by default), and light while the page prints.
- No page uses the old names any more. The bridge stays in `styles.css`
  only because the step 1 test (`tests/test_ui_design_system.py`, ac2)
  asks for it, and tests are not edited; it can go with the owner's OK.
