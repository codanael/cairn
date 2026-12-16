# UI overhaul, step 6, part B: the Administration pages

## Why

Step 6 of 9 of the UI overhaul
([ADR 0061](../../../docs/adr/0061-ui-overhaul-design-system-adopted.md)).
The Administration pages still had the old look. Administrators use them
less often than the item pages, but they should work and read the same
way: a page header, the same tables, messages and forms.

Part A (another change) moves the People and Inventory pages.

## What changes

The pages Data model, Lists, Uniqueness rules, Rights, Access, Jobs and
API log use the shared parts of `ui/src/app/ui/`:

- A page header (`ui/page-header.ts`) with the `h1` and, in its meta line,
  the sentence that says what the page is for. "Add a list" and "Add a
  rule" are the primary action of their page header.
- Tables of the design system (`table[appTable]`): the header row stays in
  view under the top bar, numbers are right aligned, long texts wrap. A
  table that can be wider than the page is in a named scroll region
  (`ui/table.ts`). Jobs and API log have the table toolbar with the count
  and the row height.
- Messages (`ui/message.ts`) for errors (`role="alert"`) and results
  (`role="status"`), with the same words ("The class is added.", "The
  value is saved.", "The rights are saved."…). "Loading…" waits 300 ms
  (`ui/loading.ts`).
- Sections with their `h2` (`ui/section.ts`), facts (`ui/facts.ts`).
- The forms of the data model (class, attribute, rule, relationship type,
  lifecycle rules), of the lists and of the uniqueness rules use the
  fields of step 5 (`ui/field.ts`, `ui/form.ts`, `ui/form-actions.ts`):
  label above the field, `*` for a required field, the error under it,
  "About this change" as a section. After a submit with errors, the focus
  goes to the first field with an error.
- Data model: the class tree ("Classes" navigation, links indented by
  level, the current class marked) beside the class, and it stays in view
  while the class scrolls. Relationship types and recent changes take the
  full width below.
- Rights: one table per role, each in a named scroll region (a window of
  1024 px is narrower than the table); Save the rights stays in view at the
  bottom of the window (sticky action bar), with the reason above it.
- Access: sections Check, Reading by organization, Overseers, Access, Give
  access and Recent changes.
- Labels, names of tables, forms and buttons, ids and texts that people
  and tests use stay the same. Confirmations ("Delete the class?",
  "Remove the access…?") stay inline as before: step 8 moves them to
  dialogs.
- `styles.css`: the rules of the old rights matrix, of the old class tree
  and of the old check boxes in forms are removed, as no page uses them
  any more.
- First download ("Initial total" of `npm run build`): 467.12 kB before,
  466.68 kB after (these pages load on first use).

No back end, no migration, no API change.

## Not as planned

- The class tree keeps links in a navigation named "Classes" (not a
  `role="tree"`): each class is a page (`?class=`), and a link is what a
  person and a test expect there. Its style is in the data model page.
- The table of relationship types has no scroll region: its heading must
  stay just before it (`#rel-types + table`). Its cells wrap instead, so it
  fits a window of 1280 px.

## Out of scope

People and Inventory pages (part A), Security, Sources and Reports pages
(step 7), dialogs (step 8).
