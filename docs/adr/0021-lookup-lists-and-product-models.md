# ADR 0021: Lookup lists, product models and the end of support of items

- Status: proposed
- Date: 2026-12-09

## Context

Roadmap item 3.2 closes the gaps "Lookup lists", "Brand and model" and
"End-of-life dates". Today a list of values is an `enum` inside an
attribute: to add "AIX" to the OS families, an administrator changes the
attribute. Items have no manufacturer or model, so nobody can ask "which
servers run on hardware or an operating system that the vendor no longer
supports?". Software products (roadmap 5.1) will reuse the models for
their own end of life.

| Option | For | Against |
| --- | --- | --- |
| Models in their own table, items point to them with real columns (chosen) | One date to change for all items of a model. Foreign keys, indexes and a fast report. Principles 2 and 3 of docs/data-model.md: a fact every item of several classes has is a column. | A migration for the columns. |
| The model as attributes (`vendor`, `model`, `eos_date`) of each item | No new table. | The same dates typed on hundreds of items; no index; no check of spelling. |
| Models as CIs with a relationship | Fits "everything is a CI". | A model does not fail and has no owner; impact and tenancy would see it; the report walks edges. |

## Decision

- **Lookup lists** are data: `catalog.lookup_list` and
  `catalog.lookup_value` (code, label, active, sort order). A new attribute
  type `lookup` names one list (`attr_def.lookup_list_id`); the item stores
  the code, and `cmdb.attr_value_ok` checks it. A value is never deleted:
  it becomes inactive, is no longer offered in forms, and items that have
  it stay valid. A list that an attribute uses cannot be deleted. Only
  administrators change lists, as for the metamodel (ADR 0020). The CSV
  import takes the code or the label of a value.
- **Manufacturers and product models** are their own tables,
  `catalog.manufacturer` and `catalog.product_model` (manufacturer, name,
  version, kind, end of sale, end of support, end of extended support,
  notes), unique by manufacturer, name and version (case not counted). The
  kinds are `hardware`, `os`, `software` and `appliance`; the kind of a
  model is final, so rules checked when an item was saved stay true. The
  dates are in order (sale, support, extended support). The manufacturer
  table plays the role of a "hardware vendor" list, so there is no such
  lookup list.
- **Items point to models with real columns**: `cmdb.ci.product_model_id`
  and `cmdb.ci.os_model_id`. A rule table, `catalog.class_model_rule`
  (class, field, kind), says which kind of model an item of a class may
  have in each field; rules are inherited down the class tree. The
  database checks every write of an item, and refuses to delete a rule
  that live items need. The seed rules: hosts have an OS; servers a
  hardware or appliance model; virtual machines an appliance; software
  products a software or OS model; database instances a software model.
  The attribute codes `product_model` and `os` are reserved for the CSV
  columns.
- **End of support of an item** is the earliest end of support of its two
  models. Its status is `ended` (the date has passed), `ending_soon`
  (within 180 days), `supported`, or `unknown` (no model, or no date). The
  CI list filters on it, and `GET /reports/end-of-support` lists the items
  that are past or near their end of support, earliest first, in one
  statement that starts from the models (index on `end_of_support`).
  Retired and disposed items are left out. The report follows the read
  scope of the caller (row level security, ADR 0017). Its `within_days`
  only chooses the items listed; each item keeps the status of the item
  page (180 days).
- **Global data**: lists, manufacturers, models and rules belong to no
  organization. Every role reads them, also as `cairn_scoped`;
  administrators and importers change manufacturers and models; only
  administrators change lists and rules. The tables have row level
  security with open policies, since the tenancy tests require it for
  every table a scoped caller reads; the rights are checked by triggers
  (CMD03), as for the metamodel. So an importer of any organization can
  change the shared manufacturers and models, and a date they change
  changes the end-of-support status of the items of all organizations.
- **History writes**: `catalog.history` is written by the history trigger,
  which runs as the caller, so `cairn_scoped` keeps the insert privilege.
  A restrictive policy accepts a row only from inside a trigger
  (`pg_trigger_depth() > 0`) and with the change set of the transaction:
  a scoped caller cannot add a history row with a plain `insert`. We do
  not make the trigger `security definer`: the tenancy tests keep a short
  list of such functions.
- **A schema of its own**, `catalog`, in the cmdb module, with its history
  in `catalog.history` (change set, kind, item, operation, diff). The
  `cmdb` schema keeps only the tables of items.
- **API shape**: a model is read with `GET /product-models?id=...`, not
  `GET /product-models/{id}`, because the read-isolation tests accept only
  known names for path parameters of GET requests.
- **CSV import**: a `product_model` column with
  `manufacturer/model[/version]` and an `os` column of the same form; case
  and spaces are not counted. An empty cell keeps the model the item has.

## Consequences

- Changing the end of support of one model changes the status of all its
  items at once; the history of the items does not move.
- The UI shows the status as plain text; only "Ended" uses the error colour
  (docs/ui-design.md).
- The window of 180 days is fixed in code (`cmdb.eol_status`); the report
  takes its own window (`within_days`) for the items it lists, not for
  their status.
- Software products (roadmap 5.1) and CVE matching can reuse the models.
- `cmdb.attr_value_ok` gets a fifth argument (the list); migration 0020
  drops the old function and creates the new one.
- Undo: see migration 0020.
