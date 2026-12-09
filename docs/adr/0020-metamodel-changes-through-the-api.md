# ADR 0020: Administrators change the metamodel through the API, within rules the database keeps

- Status: proposed
- Date: 2026-12-09

## Context

The metamodel is data (docs/data-model.md, principle 1), but until now
only migrations changed it. Roadmap item 3.1 closes the gaps "Change the
data model without code" (iTop needs its paid Designer for this) and
"Typed attributes" (URL, email, phone, duration, Markdown text). Changing
the metamodel of a live CMDB can break what is stored: a class with items
made abstract, a type change that old values do not fit, a required
attribute that items lack, a rule that live relationships need. Code also
names some classes and types (impact, high availability, locations).

| Option | For | Against |
| --- | --- | --- |
| Functions and triggers in the database, admin only, every change in a history (chosen) | One place guards every write path (API, SQL, later migrations). Fits ADR 0013 (rights in the database) and SQL first. | More SQL to review. |
| Checks in Python before each change | Easier to read for some. | A direct SQL change, or a second write path, skips them. |
| Free changes, items fixed afterwards | Simple. | Items stop being valid; history and imports break. |

## Decision

- **Only administrators** change the metamodel. Each function, and a
  trigger on `ci_class`, `attr_def`, `rel_type` and `rel_rule`, refuse other
  roles with CMD03 (403), as the rights do. Callers without roles (sign-in
  off, migrations) are trusted, as in ADR 0013.
- **Codes are final**: the code of a class, an attribute or a relationship
  type never changes, nor the parent of a class (migration 0002). Moving a
  class stays a migration, as in migration 0018.
- **Classes**: a class with live items cannot become abstract. A class with
  items, live or deleted, is never deleted: it is *deprecated* instead. A
  deprecated class (and every class under it) takes no new items; its items
  stay, may change and may be imported again. Only a class added through
  the API, with no subclass, no item, no right and no attribute that refers
  to it, can be deleted, with its own attributes and rules. Classes that
  come with Cairn stay.
- **Attributes**: a code is defined once along a branch of the class tree
  (no override). The codes `class`, `name`, `lifecycle`, `organization` and
  `criticality` are reserved: they are columns of every item and of the CSV
  import. A new type, list of values or class of a reference must fit every
  live value. An attribute becomes required only when every live item of
  the class has a value; the request may give a value to fill the others
  first (each filled item gets a version in the same change set). Deleted
  items are not checked: they cannot be changed. Deleting an attribute is
  not offered yet.
- **Relationship rules**: the type and the classes of a rule are final. A
  lower maximum is refused while an item has more; a rule is deleted only
  when no live relationship needs it. A relationship type with live
  relationships keeps its symmetry.
- **Built-in types and rules**: code reads the relationship types and rules
  that come with Cairn (impact, high availability, the location tree). Their
  symmetry and containment do not change, a built-in `located_in` rule keeps
  its maximum (it may only be lowered), and a built-in rule is never
  deleted. "Built-in" means: no insert with a change set in the history,
  as for classes.
- **Changes at the same time**: a check that counts items (a class becomes
  abstract or deprecated, a new type, an attribute becomes required) first
  takes `lock table cmdb.ci in share mode`; a check that counts
  relationships takes the same lock on `cmdb.ci_rel`. The lock waits for
  the transactions that write items and holds new writes until the
  metamodel change commits, so an item written at the same time is counted
  or sees the new rule. Filling a value takes `share row exclusive` (only
  one fill at a time), before any weaker lock, so two fills do not
  deadlock. Writes of items wait for a short time; metamodel changes are
  rare.
- **History**: every insert, change and delete of the four tables is kept
  in `metamodel.history` (a schema of the cmdb module, like `rights`), with
  codes instead of ids and the change set of the request; a change made in
  the database directly has no change set and is kept too. Its latest id is
  the *version* of the metamodel (`GET /metamodel`): a client that keeps the
  metamodel reads it again when the version moves. The version is
  `max(id)`: a change that took its id early and commits late can be
  missed by a client that read the version in between. This is accepted:
  the version only tells clients to refresh, and the next change, or a
  reload, brings it. The web UI reads the
  rights again after each change, since a new class gets rights.
- **New types**, checked by `cmdb.attr_value_ok` and by the web UI with the
  same rules: `url` (http or https, no user name before the host), `email`,
  `phone` (international format: `+`, 7 to 15 digits, spaces, dots, dashes
  and brackets allowed), `duration` (ISO 8601, `PT4H`, `P2D`) and `markdown`
  (any text). The web UI shows Markdown without HTML: it reads the text
  into blocks and binds them as text, and keeps only http, https and mailto
  links. No Markdown library is added. A Markdown value has at most
  20,000 characters, and the reader bounds each piece it looks for, so a
  long or hostile text cannot make the page slow. The database writes out
  the white space of a web address (the same characters as `\s` in
  JavaScript), because `\s` in PostgreSQL follows the locale.

## Consequences

- An administrator adds a class, its attributes and its rules without a
  release; the item form, the CSV import and the rights matrix use them at
  once.
- A refused change names its reason and up to 3 items, so the administrator
  can fix the data first.
- Uniqueness of attribute values is not part of this change (roadmap 3.3).
- A later migration that inserts classes writes history rows without a
  change set; such classes cannot be deleted through the API.
- Undo: see migration 0019.
