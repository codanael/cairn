# Delta for web-ui

## ADDED Requirements

### Requirement: Find an item suggests items by name

"Find an item" in the top bar SHALL list items whose name matches the
words, from the item list API, as a combobox with a listbox. The focus
SHALL stay in the field. Enter with no chosen suggestion SHALL open the
item list searched everywhere. The suggestions SHALL not be in the first
download.

#### Scenario: AC1 a suggestion chosen with the keyboard

- **WHEN** a person types "demo-app-bill" in "Find an item", presses Down,
  then Enter
- **THEN** the field is a combobox with `aria-expanded="true"`, the first
  option is selected (`aria-activedescendant`), and Enter opens the page
  of that item

#### Scenario: AC2 Enter without a suggestion

- **WHEN** a person types "billing", presses Escape, then Enter
- **THEN** the list closes, and Enter opens `/?in=everywhere&q=billing`

### Requirement: The Display menu keeps the choices of the person

The top bar SHALL have a button "Display" that opens a panel with the theme
(Light, Dark, System), the row height (Compact rows, Comfortable rows) and
a switch for the "/" key. The theme SHALL set `data-theme` on `<html>`;
"System" SHALL follow the operating system. A printed page SHALL be light.
A choice SHALL be written to the browser storage only when the person
changes it.

#### Scenario: AC3 a theme applied and remembered only after a choice

- **WHEN** a person signs in, opens "Display" and chooses Dark
- **THEN** the browser storage was empty before the choice, `<html>` has
  `data-theme="dark"`, and it still has it after a reload
- **AND** while the page prints, `<html>` has `data-theme="light"`

#### Scenario: AC4 the "/" key

- **WHEN** the focus is on the page and the person presses "/"
- **THEN** nothing happens, until the person turns on "The / key goes to
  “Find an item”" in "Display"; then "/" puts the focus on "Find an item"
- **AND** in a text field, "/" is typed

### Requirement: The past-date control opens Search at a date

The top bar SHALL have a button "Past date" that opens a day field. Open
(or Enter) SHALL open Search with the items as they were at the end of
that day.

#### Scenario: AC5 Search at a past date

- **WHEN** a person presses "Past date", types 2026-01-31 and presses Open
- **THEN** Search opens with `"at":"2026-01-31"` in its address and the
  banner of a past date

### Requirement: The design system is complete

No page or style SHALL use the old variable names (`--ink`, `--muted`,
`--line`, `--link`, `--error`, `--soft`), and no page SHALL hold a literal
colour. `ui/src/styles.css` SHALL be under 24 kB.

#### Scenario: AC6 static checks

- **WHEN** `tests/test_ui_design_system_final.py` runs
- **THEN** it finds no use of the old names, no literal colour in
  `ui/src/app/`, and `styles.css` under 24 kB
