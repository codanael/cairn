# ADR 0017: Tenancy: every CI belongs to one organization

- Status: proposed
- Date: 2026-12-08

## Context

The owner wants Cairn to be useful for multi-tenancy: "an IT department that
manages the infrastructure and applications of multiple business units /
entities". Asked whether a business unit must be blocked from seeing the
items of other units, the owner chose **hide and protect**: each unit sees
and changes only its own items, plus the IT department's shared
infrastructure (read only), and this is enforced in PostgreSQL. The owner
added that there must be a role for people who oversee several
organizations.

The `party` module ([ADR 0015](0015-people-are-not-cis.md)) already has
organizations as a tree. This ADR records the whole tenancy plan, and the
decisions of its first step: every CI gets one owner organization.

## The tenancy plan

Three pull requests, in this order (roadmap, phase 2, "Tenancy"):

1. **An owner organization on every CI** (this ADR). Data only: nobody is
   blocked yet.
2. **Write scope with grants.** A grant gives a person or a team a level
   (`read` or `write`) on an organization and its whole subtree. A trigger on
   CIs and relationships refuses a write outside the caller's write scope,
   as the rights per class do today
   ([ADR 0013](0013-rights-in-the-database.md)); both checks apply. An
   **overseer** is a person with grants on several organizations, or on a
   parent organization (its subtree covers every unit below it). No new kind
   of role is needed: it is the same grant, on a wider scope. The provider's
   IT staff get write grants on the IT department.
3. **Read isolation with row level security.** PostgreSQL row level
   security policies on `cmdb.ci`, `cmdb.ci_rel` and the history tables show
   a caller only the CIs of the organizations in their read scope, plus the
   CIs of organizations marked `shared_read` (the shared infrastructure,
   read only). The API sets the caller's scope in the transaction, as it sets
   the roles today. Relationships are visible when both ends are.

Rules that hold for every step:

- **A tenant is an organization with its subtree.** The provider IT
  department is an organization too.
- **Impact walks the full graph, but masks hidden CIs.** A failure in the
  shared infrastructure impacts the applications of every unit; the walk
  must not stop at a tenant border, or it would give wrong answers. The walk
  runs with the full graph (a security definer function), and the answer
  shows a hidden CI as "a CI of another organization", without its name or
  attributes, and does not let the caller open it.
- Reports and exports (single points of failure, CVE ranking, search,
  export) follow the read scope of the caller.
- Callers without a scope (sign-in off, migrations, jobs, the demo loader)
  see everything, as for the rights today.

## Decision (step 1)

- **`cmdb.ci.org_id uuid not null`** is the owner of a CI (migration 0014).
  The relationships have no owner of their own: their visibility follows
  their two ends.
- **No foreign key across modules.**
  [ADR 0003](0003-modular-monolith-sql-first.md) allows foreign keys across
  modules only to the CI supertable. A foreign key from `cmdb.ci` to
  `party.party` would tie the CI table to the party module, and a party
  module moved to its own service would break it. So the reference is
  checked by triggers, through functions each module publishes, as
  `party.history.change_set_id` reads change sets through a published view:
  - the cmdb module calls `party.check_owner(org)`: the owner must be an
    active organization (not a team, a person, or an unknown id). It locks
    the organization row (`for share`), so a CI cannot be added to an
    organization that is being deactivated at the same time;
  - the party module calls `cmdb.organization_in_use(org)`: an organization
    that owns live CIs cannot be deactivated, and one that owns any CI (even
    a deleted one, which its history names) cannot be deleted;
  - the party module also publishes the view `party.organization_info` (id,
    name, parent, active, shared_read), `party.organization_subtree(org)`
    and `party.organization_name(org)`, for reads.
  The cost: the integrity rule is code, not a constraint. Tests check every
  path (create, move, restore, deactivate, delete).
- **A default organization keeps every client working.** Old clients, the
  demo loader and scripts insert CIs without an owner. The column default
  and a trigger give such a CI `party.default_organization()`. The default is
  stored in `party.setting`. When none is set, the first CI that needs it
  makes an active root organization named "IT department" the default, and
  creates it when it does not exist. That creation does not check the roles
  of the caller: it is a one-time system step. An API to change the default
  comes later.
- **The default organization cannot be deactivated**, even without CIs:
  new CIs would then fail.
- **Existing CIs** get the default organization when the migration runs. The
  column is added with that value as a constant default, so no row is
  rewritten, no trigger runs and no version is written: their older versions
  have no `org_id`. Every later change of owner is a new version, with
  `org_id` in the snapshot and diff, and the history API names the
  organizations (`refs`).
- **`party.party.shared_read`** (only for organizations) marks the shared
  infrastructure that every tenant may read. It is data only until read
  isolation (step 3).
- **The API** gives `organization_id` and `organization_name` on CIs, takes
  `organization_id` on create and update, and filters the list by
  `organization`, with `include_sub_organizations`. The CSV import takes an
  optional `organization` column: the name of an active organization, or its
  path from the root (`Group/Retail`) when several have that name.

## Consequences

- Every CI has exactly one owner. Shared ownership (one application paid by
  two units) is not modelled: the IT department owns it and marks it
  `shared_read`, or one unit owns it. Contacts with a role (roadmap 2.3) say
  who works on it.
- Moving a CI to another organization is a normal update for now. Step 2
  needs write rights on both the old and the new organization.
- Step 3 changes every read path. Until then nothing is hidden: the data
  foundation must not be mistaken for isolation.
- Read leaks across tenants become the main risk of the tenancy steps (see
  the roadmap risks): every new query must go through the policies, and the
  tests of step 3 must try to read across tenants on every endpoint.
