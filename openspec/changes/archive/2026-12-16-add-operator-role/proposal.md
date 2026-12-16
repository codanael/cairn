# UX plan step U19: the role `operator`, product owners on the application side

## Why

Question 2 of the UX plan: infrastructure engineers have no role of their
own. Today they hold `product-owner`, which by default may create, change,
link and import every class ("until the owner decides", ADR 0013). The
owner chose the recommended default: a new role `operator` for the
infrastructure classes, and product owners narrowed to the application
classes, as ADR 0013 planned.

## What changes

- New role `operator` (Keycloak realm role, demo user `demo-ops`): reads
  everything, writes the infrastructure classes, Editor profile in the UI.
  Sources may run with it.
- Migration 0078: default rights of `operator` and `product-owner` as
  data (the Rights page still changes them). Product owners lose their
  rights on the root class `ci`. Rights an administrator set by hand
  (they have history) are kept. ADR 0066 records the class lists and the
  upgrade note.
- A check that a role is listed everywhere it must be
  (`tests/test_roles_everywhere.py`).

## Out of scope

- Rights by ownership ("only my items"), roadmap item 2.4.
