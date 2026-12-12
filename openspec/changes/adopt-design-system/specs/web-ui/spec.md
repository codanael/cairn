# Delta for web-ui

## ADDED Requirements

### Requirement: The UI uses the tokens of the design system

The UI SHALL take its colours, sizes, spacing and fonts from
`ui/src/tokens.css`, the output of
`docs/design-system/handoff/build-tokens-css.py`, imported first by
`ui/src/styles.css`. The dark theme SHALL be set only by
`data-theme="dark"` on `<html>`. Until every page is moved, `<html>` SHALL
have `data-theme="light"`. The shared components in `ui/src/app/ui/`
SHALL hold no literal colour and no style over 4 kB, and
`ui/src/styles.css` SHALL stay under 32 kB.

#### Scenario: AC1 the committed tokens are the build output

- **WHEN** the build script runs on `docs/design-system/tokens.json`
- **THEN** its output equals `ui/src/tokens.css`, and it has no
  `prefers-color-scheme` block

#### Scenario: AC2 every page gets the new colours

- **WHEN** a person opens any page
- **THEN** the page uses the colours of the light theme of the design
  system, with the same texts, roles and links as before

### Requirement: Icons, one file each

The UI SHALL draw Lucide icons with `ui/src/app/ui/icon.ts`, from one file
per icon under `ui/src/app/ui/icons/`, hidden from screen readers. The
Lucide ISC notice SHALL be served with the UI.

#### Scenario: AC8 an icon in a button

- **WHEN** a button holds `<app-icon [icon]="x" />` and has an `aria-label`
- **THEN** the button shows the SVG in the text colour, and its name is the
  `aria-label` only

### Requirement: Display choices kept only on change

The UI SHALL keep theme, table density and closed navigation groups in
localStorage, and SHALL write them only when the person changes a value.

#### Scenario: AC7 nothing is stored by itself

- **WHEN** a person signs in and opens pages without changing a display
  choice
- **THEN** localStorage and sessionStorage stay empty
