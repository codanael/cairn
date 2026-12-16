# Write access per organization, with grants and overseers

## Why

The owner asked for "hide and protect": each business unit sees and changes
only its own items, plus the shared infrastructure of the IT department
(read only), and "a role for people overseeing multiple organizations".
Roadmap phase 2, part "Tenancy", item 2.8: the write side.
[ADR 0017](../../../docs/adr/0017-tenancy-every-ci-belongs-to-one-organization.md)
gives the plan and the decisions of this step. Nothing is hidden yet: read
isolation is item 2.9.

## What changes

- Migration 0015: grants (`rights.org_grant`: a person, a team or a machine
  client gets `read`, `write` or `overseer` on an organization and its
  subtree), their history, and a switch (`rights.tenancy_setting`, off by
  default) that turns the check on. Only administrators change them.
- `cmdb.begin_change()` resolves the caller's write and read scope once, from
  the token's subject, into transaction settings. Triggers on CIs and
  relationships refuse writes outside it (CMD03, 403). A new CI without an
  organization gets the caller's only write grant (422 when they must
  choose). The CSV import reports rows outside the scope as row errors.
- The party module publishes `party.grantee_info`,
  `party.parties_of_subject()` and `party.check_grantee()`.
- API: `GET/POST /grants`, `PATCH/DELETE /grants/{id}`,
  `GET /grants/history`, `GET/PUT /write-scope`, `GET /me/organizations`.
- Web UI: an "Access by organization" page (grants, overseers, the switch,
  recent changes); the CI form offers only the organizations the user may
  write; Edit, Delete and relationship actions are hidden on items of other
  organizations; the person page says "Overseer of".

## Out of scope

Read isolation with row level security and masked impact (item 2.9), demo
grants for the Keycloak demo users (their ids are random on import), an API
to change `shared_read`.
