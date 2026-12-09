# Attributes on relationships

## Why

Roadmap phase 3, item 3.4 [Links with attributes; Data flows; Cable
management]. A relationship says that two items are linked, but not how: the
protocol and the port of a data flow between two applications, or the ports
at both ends of a cable. `cmdb.ci_rel` has had an `attrs` column since
migration 0002, but nothing defined or checked its values.
[ADR 0024](../../../docs/adr/0024-attributes-on-relationships.md) gives the
decisions.

## What changes

- Migration 0023: `cmdb.rel_attr_def`, the typed attributes of a
  relationship type, with the types and the check of the attributes of
  classes (lookup lists included, `ci_ref` left out); a trigger that checks
  the values of `cmdb.ci_rel.attrs` on every write that changes them;
  admin-only rules and history (`metamodel.history`, kind `rel_attribute`);
  row level security with an open policy on the new table; a list in use by
  a relationship attribute cannot be deleted.
- The CSV import of relationships (`cmdb.import_relationships`, dropped and
  created again with a third parameter) reads attribute columns, and gives a
  live relationship the values of its row.
- Seed: a type `data_flow` (protocol from the new list `protocol`, port,
  direction) and a type `cabled_to` (source port, target port, cable label),
  neither carrying impact.
- API: `PATCH /relationships/{rel_id}` (a merge patch of the attributes, with
  `row_version`); `attrs` and `row_version` on `GET /cis/{id}/relationships`;
  `attributes` on each rule of `GET /classes/{code}/relationship-rules` and
  on each type of `GET /metamodel`; `attrs` on the edges of
  `GET /cis/{id}/graph`; `POST /metamodel/rel-types/{rel_type}/attributes`
  and `PATCH .../attributes/{attribute}`; `rel_attributes` on the lookup
  lists.
- Web UI: the attributes on the relationships of the item page, a form to
  change them, their fields in the form that adds a relationship, the edge
  tooltip of the graph, and the attributes of relationship types on the data
  model page. No new lazy chunk.

## Out of scope

Filters of items or relationships by a relationship attribute (roadmap 6.1
brings filters on any attribute), deleting an attribute definition (as for
classes), a value to fill when an attribute becomes required, attributes
that refer to an item, network device classes for cables (roadmap 3.5).
