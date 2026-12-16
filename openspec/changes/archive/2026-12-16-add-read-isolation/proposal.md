# Read isolation between organizations, with row level security

## Why

The owner chose "hide and protect": each business unit sees only its own
items, plus the shared infrastructure of the IT department (read only);
overseers see the organizations they oversee; administrators see everything.
Roadmap phase 2, part "Tenancy", item 2.9 (step 3 of
[ADR 0017](../../../docs/adr/0017-tenancy-every-ci-belongs-to-one-organization.md)).
Step 2 (item 2.8) only checks writes: until now every signed-in caller reads
everything.

## What changes

- Migration 0016: a database role `cairn_scoped` (NOLOGIN, no BYPASSRLS),
  row level security policies on CIs, relationships, their history, parties,
  team members, party history and grants, and a switch
  `rights.tenancy_setting.read_scope_checked` (off after the migration, needs
  the check of writes). With the switch on, the set-up statement of a
  request of a scoped caller resolves the scope and switches the transaction
  to `cairn_scoped`. Trusted callers keep the owner role and see everything.
- Every request with sign-in on now runs the set-up statement, reads too
  (`store.session`).
- Integrity checks that must see every row run as SECURITY DEFINER; the
  checks before them run as the caller, so a hidden item is "unknown", as an
  id that does not exist.
- Impact and the single points of failure walk the full graph and mask what
  the caller may not see: a count of hidden items, null ids in paths, no
  hidden names in reasons.
- History: CI versions carry the owner when written (`ci_history.org_id`),
  relationship versions the owners of their two ends
  (`ci_rel_history.source_org_id`, `target_org_id`), party versions their
  organizations (`party.history.org_ids`).
- CSV import: a scoped caller matches a CI by class, name and organization;
  the organization resolver sees only the organizations in scope, and an
  organization whose parent is hidden starts a path.
- While the check of writes is on, only administrators create, change or
  delete organizations: a move in the tree would widen an importer's scope.
- The two leaks left by step 2 are closed: an organization outside the scope
  gets the same CSV message as an unknown one, and `PATCH`/`DELETE
  /grants/{id}` answer 403 to a non-administrator before any lookup.
- API: `GET/PUT /read-scope`; `Impact.hidden`; `ImpactedCI.path` may hold
  null; `SinglePointOfFailure.single_point_of_failure_hidden` and
  `hidden_in_path`; `AccessChange.kind` may be `read_switch`.
- Web UI: the switch "Reading by organization" on the Access page.

## Out of scope

Masking of `ci_ref` attributes that name an item of another organization (the
id stays, the item answers 404); scoping writes to parties by organization
(writes to teams and people stay role-based, as in step 2); the audit log
(administrators and the RSSI, as before) and the jobs (every Cairn role, no
data of an organization); an impact view in the web UI
(there is none yet).
