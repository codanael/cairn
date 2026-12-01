# Proposal: metamodel, configuration items and relationships

Intent #8. Cairn stores CIs of any class and how they depend on each other, so
impact can be computed (docs/data-model.md, principles 1, 2, 4, 7).

## What changes

- Migration `0002`: schema `cmdb` with the metamodel (`ci_class`, `attr_def`,
  `lifecycle_state`, `rel_type`, `rel_rule`), the CI supertable with JSONB
  `attrs`, the typed `ci_rel` table, `change_set`, `ci_history` and
  `ci_rel_history` (trigger-maintained), and `cmdb.impacted_by()`.
- Migration `0003`: seed classes, lifecycle states, relationship types, rules.
- API: `POST/GET/PATCH/DELETE /cis`, `POST/GET/DELETE /relationships`,
  `GET /cis/{id}/impact`, `GET /cis/{id}/history`. Validation of attributes and
  of class pairs happens in the database; the API maps errors to 422.

## Out of scope

Reconciliation, identifiers, sources, product models, locations, parties, UI,
authentication (#12). The actor of a change comes from an `X-Actor` header,
default `anonymous`, until #12 lands.
