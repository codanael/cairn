# Lookup lists, product models and end of support

## Why

Roadmap phase 3, item 3.2, closes the gaps "Lookup lists", "Brand and
model" and "End-of-life dates". A list of values lives inside one
attribute, items have no manufacturer or model, and nobody can list the
items whose hardware or operating system is no longer supported.
Decisions in
[ADR 0021](../../../docs/adr/0021-lookup-lists-and-product-models.md).

## What changes

- Migration 0020, in a new schema `catalog`:
  - lookup lists and their values (code, label, active, sort order), and an
    attribute type `lookup` checked by `cmdb.attr_value_ok` and the CSV
    import; seed list: OS families
  - manufacturers and product models (kind, end of sale, end of support,
    end of extended support), with seed manufacturers
  - `cmdb.ci.product_model_id` and `cmdb.ci.os_model_id`, and rules that
    say which kind of model each class may have
  - the end-of-support status of an item (`cmdb.eol_status`) and a history
    of the catalog (`catalog.history`)
- API: `/lookup-lists`, `/manufacturers`, `/product-models`,
  `/product-model-rules`, `/classes/{code}/model-kinds`, `/catalog/history`
  and `GET /reports/end-of-support`. Items carry their models, their end of
  support and its status; the CI list filters on `product_model` and
  `eol_status`. The CSV import reads `product_model` and `os` columns.
- Web UI: a Lists page, a Product models page (with manufacturers and
  rules), a product model form, the end-of-support report, model pickers in
  the item form, the end of support on the item page and in the list.
- Demo data: models for the demo servers and virtual machines, and for
  the servers of the large seed.

## Out of scope

- Software products and installed software (roadmap 5.1).
- Matching models to CVE feeds.
- A window other than 180 days for the status of items (the report takes
  its own window).
