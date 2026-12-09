# An owner organization on every CI

## Why

The owner wants Cairn to serve an IT department that runs the
infrastructure and applications of several business units, each seeing and
changing only its own items plus the shared infrastructure, enforced in
PostgreSQL, with a role for people who oversee several organizations.
Roadmap phase 2, part "Tenancy", item 2.7: the data foundation.
[ADR 0017](../../../docs/adr/0017-tenancy-every-ci-belongs-to-one-organization.md)
gives the whole plan; this change only records the owner, it hides nothing.

## What changes

- Migration 0014: `cmdb.ci.org_id` (required), checked by triggers through
  functions the party and cmdb modules publish (no foreign key across
  modules); a default organization for CIs written without one ("IT
  department", created when first needed); existing CIs get it; an
  organization that owns CIs, or is the default, cannot be deactivated;
  `party.party.shared_read` (data only); index `(org_id, class_id)`.
- API: `organization_id` and `organization_name` on CIs and in the list;
  `organization_id` on create and update; list filter `organization` with
  `include_sub_organizations`; the history names the organizations of a move
  (`refs`). CSV import: optional `organization` column (name or path).
- Web UI: organization picker on the CI form, the organization on the CI
  page, a list column and filter.
- Demo data and the large seed: CIs spread over four business units and the
  IT department.

## Out of scope

Grants, overseers and write scope (item 2.8), read isolation with row level
security and masked impact (item 2.9), an API to change the default
organization or the `shared_read` flag.
