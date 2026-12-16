# Dashboards: the editor

## Why

Roadmap phase 6, item 6.6, part 2, step 12 (design
`docs/design/phase6-search-quality-reporting.md`, section 3.4). Step 11
shows dashboards, but only an administrator can write one, in SQL. Every
person (the read-only roles too) needs to make their own dashboards, share
them as the rules allow, see the numbers before saving, and keep their
favourite dashboards one click away. The choices are in
[ADR 0059](../../../docs/adr/0059-dashboards-are-widgets-computed-as-the-caller.md).

## What changes

- Migration 0067, module `reporting`: `reporting.save_dashboard`,
  `update_dashboard`, `delete_dashboard`, `dashboard_preview_json` (the
  numbers of widgets that are not saved, as the caller; it writes nothing)
  and `set_dashboard_favourite`. `reporting.favourite` gets the kind
  `dashboard`. The triggers of migration 0066 keep checking every write. No
  SECURITY DEFINER function.
- API: `POST /dashboards`, `PATCH` and `DELETE /dashboards/{code}`,
  `POST /dashboards/preview`, `PUT` and `DELETE /dashboards/{code}/favourite`,
  `GET /dashboards?favourites=true`. A new OpenAPI mark
  `x-cairn-own-dashboard` lets the read-only roles call them; the log of
  API calls keeps them.
- UI: the lazy page "Edit" (also "New dashboard" and "Save a copy"): name,
  description, who sees it, and the widgets: add, change, move up or down,
  remove; a widget counts the items of a saved search or of conditions
  defined here, per value of a field (bars, or a line of months), lists the
  first items, or shows the data quality errors per rule; "Show the
  numbers" before a save. Stars in the list and on a dashboard; "My
  dashboards" under the search box of the item list.

## Out of scope

- Moving a widget by drag and drop (buttons "Move up" and "Move down"
  instead).
- Choosing the columns of a list widget in the editor: a list keeps the
  columns of its saved search, or the default columns.
- A cache of the numbers.
