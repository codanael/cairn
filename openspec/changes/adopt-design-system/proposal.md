# UI overhaul, step 1: design system tokens, base styles, icons, rules

## Why

The UI grew on a small base of its own. The design system in
`docs/design-system/` was made for Cairn and `docs/ui-design.md` says it
replaces that base once the overhaul starts. The overhaul comes after
phase 6, in 9 steps; this is step 1
([ADR 0061](../../../docs/adr/0061-ui-overhaul-design-system-adopted.md)).

## What changes

- `ui/src/tokens.css`, written by
  `docs/design-system/handoff/build-tokens-css.py` from `tokens.json`,
  imported first by `ui/src/styles.css`. The dark tokens are only under
  `[data-theme="dark"]` (no `prefers-color-scheme` copy).
- The old CSS variables (`--ink`, `--muted`, `--line`, `--link`, `--error`,
  `--soft`) point to tokens, so every page gets the new colours with no
  template change. Base type scale (14/20 body, 20/28 page title), the
  focus ring (2 px, 2 px gap), and the base look of buttons and inputs
  (32 px high).
- `<html data-theme="light">` until every page is moved.
- `ui/src/app/ui/icon.ts` and one file per Lucide icon under
  `ui/src/app/ui/icons/` (31 icons); the ISC notice in
  `ui/public/third-party-licences.txt`.
- `ui/src/app/ui/prefs.ts`: theme, density and closed navigation groups,
  read from localStorage, written only when the person changes a value.
- Rules in `docs/ui-design.md` and the navigation groups in
  `docs/design-system/layout.md`.

No back end, no migration, no API change. No page changes its texts,
roles or structure.

## Out of scope

The app shell (step 2), the shared components of the pages (steps 3 to 8),
the theme switch and the removal of the old rules (step 9).
