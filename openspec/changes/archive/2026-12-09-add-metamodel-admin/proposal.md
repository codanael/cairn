# Change the data model without code, and typed attributes

## Why

Roadmap phase 3, item 3.1, closes the gaps "Change the data model without
code" (iTop needs its paid Designer) and "Typed attributes (URL, email,
phone, duration, Markdown text)". The metamodel is data
(docs/data-model.md, principle 1), but only migrations changed it.
Decisions in
[ADR 0020](../../../docs/adr/0020-metamodel-changes-through-the-api.md).

## What changes

- Migration 0019:
  - attribute types `url`, `email`, `phone`, `duration` and `markdown`,
    checked by `cmdb.attr_value_ok` and the CSV import
  - a help text on attributes; a `deprecated` flag on classes (no new
    items); the attribute codes `class`, `name` and `lifecycle` reserved
  - functions to add and change classes, attributes, relationship types
    and rules, for administrators only (CMD03)
  - triggers that keep the items valid: no abstract class with items, no
    type change that a live value does not fit, no required attribute that
    a live item lacks (unless a value fills them), no rule removed while
    relationships need it, final codes
  - `metamodel.history`: every change with its change set; its latest id
    is the version of the metamodel
- API: `GET /metamodel`, `GET /metamodel/history`, and
  `POST`/`PATCH`/`DELETE` under `/metamodel/classes`,
  `/metamodel/classes/{code}/attributes`, `/metamodel/rel-types` and
  `/metamodel/rel-rules`. `GET /classes` gives `deprecated`, and
  `GET /classes/{code}/attributes` the help text.
- Web UI: a Data model page (class tree, a class with its own and
  inherited attributes, its relationship rules, the relationship types,
  recent changes; forms for administrators, read-only for others). The
  item form checks the new types and shows the help text; the item page
  shows web and email addresses as links and Markdown without HTML.

## Out of scope

- Deleting an attribute, moving a class to another parent (a migration).
- Uniqueness of attribute values (roadmap 3.3).
- Lifecycle states (roadmap 3.6).
