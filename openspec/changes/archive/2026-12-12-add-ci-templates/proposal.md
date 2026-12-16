# Templates of items

## Why

Roadmap phase 6, item 6.7, part 4, step 16 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.6 and 6).
People create items of the same kind again and again. A template keeps
the values a new item starts with, so the form of a new item is filled in
one choice. The choices are in
[ADR 0063](../../../docs/adr/0063-templates-of-items-outside-the-data-model.md).

## What changes

- Migration 0071, module `cmdb`: the tables `catalog.ci_template` and
  `catalog.ci_template_history` (in the schema `catalog`, not `cmdb`: a
  template is not part of the data model), a trigger that checks the
  rights and the values of every write, a trigger that keeps a version of
  every write with its change set, row level security on both tables, and
  the functions of the API (`catalog.templates_json`,
  `catalog.template_get`, `catalog.save_template`,
  `catalog.update_template`, `catalog.delete_template`).
- API: `GET /templates` (`class=` for one class), `POST /templates`,
  `GET`, `PATCH` and `DELETE /templates/{code}`.
- UI: the page "Templates" (list, new, edit, delete), "Start from a
  template" on the form of a new item (also `/cis/new?template=<code>`),
  and "Save as template" on the item page.
- Demo: two templates for every organization in the showcase
  (`demo-linux-vm`, `demo-business-application`).
- No new SECURITY DEFINER function, no new dependency.

## Out of scope

- Relationships, contacts and identifiers in a template.
- An endpoint for the versions of a template (as for saved searches).
- Remembering which template an item came from.
