# ADR 0063: Templates of items, outside the data model, managed per organization

- Status: proposed
- Date: 2026-12-12

Number: the design of phase 6 does not name an ADR for templates. 0061 and
0062 may be taken by other steps of phase 6 in review, so this ADR takes
0063.

## Context

Roadmap item 6.7, part 4, step 16 of phase 6 (design
`docs/design/phase6-search-quality-reporting.md`, sections 3.6 and 6).
People create items of the same kind again and again: a Linux virtual
machine with the same size, an application with the same criticality. A
template keeps the values a new item starts with. Three questions:

1. Is a template an item, a kind of item, or something else?
2. Where is it stored?
3. Who may make, change and use one, under tenancy (ADR 0017)?

## Decision

### A template is not an item

A template is a name, a description, a class, an organization (or none)
and the values of a new item: lifecycle, business criticality, product
model, operating system and attributes. It is in no list of items, no
search, no report and no uniqueness rule. Using a template is a matter of
the screen: the form "New item" fills its fields from the template, and
the item is made by the normal `POST /cis`, with every check of a new
item (rights, write scope, types, required attributes, uniqueness rules).
Nothing remembers which template an item came from: after the create, the
item is like any other.

The values are checked against the data model on every write that sets
them: the class is concrete and not deprecated, the lifecycle state
exists, the criticality is on the scale, the models exist and are of a
kind the class takes, and each attribute is defined by the class and has
the right type (`cmdb.attr_value_ok`, the same rule as for items).
An attribute of type `ci_ref` is refused: the id of an item would be
shown to every reader of the template (all organizations, for a shared
one), also those who may not read that item, and a new item rarely
points to the same item. Required attributes may be missing: the form asks for them. When the data
model changes later (an attribute or a model is removed), the template
stays and is marked "needs a fix" with the reason, as saved searches
(ADR 0055).

### Stored in the schema `catalog`, not `cmdb`

The design named `cmdb.ci_template`. The tables are
`catalog.ci_template` and `catalog.ci_template_history`, in the schema
that the cmdb module already owns for the product models and the lists.
The schema `cmdb` keeps the tables of the data model (items, classes,
relationships, their history), and the list of its tables is a
requirement that a test checks; a template is not part of that model.
The functions of the API are in `catalog` too (`catalog.templates_json`,
`catalog.save_template`, ...). The module and the API do not change with
the schema: `cmdb` owns both.

### Rights in the database (design question 14)

A trigger checks every write with the roles and the write scope of the
change set (CMD03, 403):

- an administrator manages every template;
- a template for every organization (no organization): administrators
  only;
- a template of an organization: a role that may write, the right
  `create` on its class (`rights.may`), and write access to the
  organization (`rights.may_write_org`). It holds for the old row of a
  change or a delete, and for the new organization of a change.

The code (made by the server from the name), the class and the creation
time never change. Every role reads the templates for every organization
and those of the organizations it may read: row level security on both
tables, with a policy for `cairn_scoped`, as for items. No SECURITY
DEFINER function is added. The history is written by a trigger that runs
as the caller; its insert policy accepts a row only from inside a trigger,
in the change set of the transaction.

### History

Every insert, change and delete keeps a version in
`catalog.ci_template_history` with the change set (who, when, why). A
version is visible to the readers of the organization the template had
then. There is no endpoint for the versions yet, as for saved searches.

## Consequences

- The form of a new item makes one more call (`GET /templates?class=`)
  when a class is chosen. The page and the call are loaded on first use;
  the item page only gets a link ("Save as template"), so the first
  download does not grow.
- "Save as template" copies from an item only the values that describe a
  kind of item: lifecycle, criticality, models, and the attributes of
  types enum, lookup, bool, int, decimal and duration. Names, addresses
  (a host name, an IP address), free texts, dates and references are left
  empty, and the form says so; the person adds what every new item should
  share. Identifiers are never copied: they are not values of a template.
- A class deleted through the metamodel API takes its templates with it
  (`on delete cascade`); only an administrator deletes a class, and the
  history keeps the versions.
- Undo: drop the two tables and their functions (migration 0071). Items
  made from templates do not change.
