# Dashboards: data and view

## Why

Roadmap phase 6, item 6.6, part 1, step 11 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.0, 3.4 and 6).
Managers and the security team want a page of counts of the estate: by
class, organization, lifecycle, criticality, end of support, and the data
quality errors. Dashboards are shared between units, so each reader must get
the numbers of the items they may read, and nothing more. The choices are
in
[ADR 0059](../../../docs/adr/0059-dashboards-are-widgets-computed-as-the-caller.md).

## What changes

- Migration 0065, engine (module `cmdb`): a mode `hit` of
  `cmdb.filter_sql`; `cmdb.filter_group_sql`, `cmdb.search_groups` (counts
  per value of a field: class, organization, list values, criticality, yes
  or no, models, dates by month) and `cmdb.search_count`. Values stay in
  the parameter; names come from the metamodel (ADR 0052).
- Migration 0065, module `reporting`: `reporting.dashboard` (at most 12
  widgets: `count`, `groups`, `list`, `quality`), its triggers (owner from
  the change set, the rights of sharing of saved searches, the widgets must
  run, versions of shared dashboards in `reporting.history`), row level
  security, and the read functions. The seeded dashboard `overview`, shared
  with everyone. No SECURITY DEFINER function.
- API: `GET /dashboards`, `GET /dashboards/{code}` and
  `GET /dashboards/{code}/data` (one statement as the caller, time limit
  15 seconds, `CAIRN_DASHBOARD_TIMEOUT_MS`).
- UI: the lazy pages "Dashboards" and one dashboard (a grid of two
  columns; plain SVG bars and lines with their numbers in tables), a menu
  link "Dashboards".

## Out of scope

- The editor and the writes through the API: create, change, delete,
  preview of a widget, stars on dashboards (step 12).
- A cache of the numbers.
- Links from a bar to the items of that group.
