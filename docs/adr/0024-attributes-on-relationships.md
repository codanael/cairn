# ADR 0024: Attributes on relationships

- Status: proposed
- Date: 2026-12-09

## Context

Roadmap item 3.4 asks for attributes on relationships, such as the protocol
and the port of a data flow, or the ports at both ends of a cable. The
column `cmdb.ci_rel.attrs` exists since migration 0002, but nothing defines
or checks its values. Four choices are hard to change later: where the
definitions live, where the values live and how they are checked, which
rights and history apply, and how the CSV import and the API carry them.

## Decision

- **A table of definitions per relationship type.** `cmdb.rel_attr_def`
  (migration 0023) holds the attributes of a relationship type: code, label,
  type, list of values (`enum`), lookup list (`lookup`), required flag and
  help text. The key is `(rel_type_id, code)`. The types and the check of a
  value are those of the attributes of classes (`attr_value_ok` of
  migration 0020, lookup lists included), so a value means the same thing on
  an item and on a relationship. `ci_ref` is left out: a link from a link to
  an item is a relationship of its own. The other choice was to reuse
  `cmdb.attr_def` with a nullable class; it would mix two owners in one table
  and in every query of the attributes of a class.
- **Values stay in `ci_rel.attrs`, checked by the database.** A trigger
  (`ci_rel_1_attrs`, security invoker) runs when `attrs` or the type change.
  It refuses a key the type does not define, a value of the wrong type and a
  missing required attribute, with CMD01. Every writer (API, CSV import,
  later the connectors) goes through it. The migration refuses to run if a
  live relationship already has values that the definitions do not allow.
- **Rights, tenancy and history come from the relationship.** A change of
  the values is a change of the relationship: the triggers of migrations
  0017 and 0018 check the right and the write scope, row level security
  hides a relationship the caller may not read, and the history of
  `ci_rel` keeps each version. `PATCH /relationships/{rel_id}` takes a
  merge patch of the values (`null` removes one) and the `row_version` the
  client read, and answers 409 when someone else changed it first.
- **Definitions are metamodel.** Only an administrator adds or changes a
  definition (CMD03), through `POST` and `PATCH
  /metamodel/rel-types/{rel_type}/attributes`, or the "Data model" page. Each
  change goes to `metamodel.history` with the kind `rel_attribute`. The code
  and the relationship type of a definition never change. A new type, or
  the required flag, is accepted only when every live value fits; the check
  locks `ci_rel` in share mode, as in
  [ADR 0020](0020-metamodel-changes-through-the-api.md). A lookup list used
  by a relationship attribute cannot be deleted. There is no delete of a
  definition yet.
- **Read with what already exists.** The attributes come with each type of
  `GET /metamodel`, each rule of `GET /classes/{code}/relationship-rules`,
  each relationship of `GET /cis/{id}/relationships` (with `row_version`)
  and each edge of `GET /cis/{id}/graph` (only when it has values). No new
  `GET` path is added, so the leak tests of tenancy do not change.
- **CSV columns are attribute codes.** The CSV import of relationships
  reads any extra column whose name is an attribute code, and an empty cell
  means no value. Numbers and dates are read as for items (decimal comma
  included). A row for a relationship that already exists changes its
  values (action `update`) with the same rights checks. The codes of the
  fixed CSV columns are reserved. `cmdb.import_relationships` is dropped and
  created again with a third parameter.
- **Small seed.** A lookup list `protocol`, a type `data_flow` (protocol,
  port, direction) and a type `cabled_to` (source port, target port, cable).
  Neither type carries impact. The seed is written without history, so the
  metamodel version of a new database stays 0. We keep it that way on
  purpose: the seed comes with Cairn, like the metamodel of migrations 0003
  to 0018 that was written before the history existed. It is not a change
  that a person made, so it has no actor, reason or change set to record,
  and a client that compares the metamodel version sees no change that no
  one made. `cmdb.metamodel_builtin` still treats the seeded types as
  built-in, because it looks for an insert with a change set. Lookup lists
  keep their own history (`catalog.history`), as in migration 0020.
- **The seed reuses what an administrator made.** Before this migration an
  administrator may already have a lookup list `protocol` (lists exist
  since migration 0020) or a type `data_flow` or `cabled_to` (types since
  migration 0019). Such a list is used as it is, with its own values. Such
  a type is used as it is (labels, impact, rules) and gets the attributes,
  when its shape fits: not a containment and not symmetric. Otherwise the
  migration stops with a plain message that names the type and asks to
  rename it, instead of a duplicate key error. The migration also stops,
  naming up to three types and attribute codes, when a live relationship
  has values that the definitions do not allow.

## Consequences

- An item page reads the relationship rules of its class once more, to know
  the attributes of each type; the answer is small.
- A file of relationships may now have extra columns. Before, any extra
  column refused the whole file; now a column shaped like a code is read as
  an attribute, and a row whose type does not define it is refused with a
  message on that row.
- A write of a relationship whose values do not change pays nothing more:
  the trigger runs only when `attrs` or the type change.
- Values are not searched or filtered yet; an index on `attrs` can come
  when a report needs it.
- Reconciliation and connectors (phase 4) can write the values and get the
  same checks.
