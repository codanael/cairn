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
   on an organization and its whole subtree: `read`, `write`, or
   `overseer` (see below). A trigger on CIs and relationships refuses a
   write outside the caller's write scope, as the rights per class do today
   ([ADR 0013](0013-rights-in-the-database.md)); both checks apply.
   - **Overseers.** The owner asked for "a role for people overseeing
     multiple organizations". This is **not** a new Keycloak role: Keycloak
     roles say *what* a person may do (the rights per class), grants say
     *where*. A Keycloak role `overseer` would give the same scope to every
     overseer, which is wrong: each one oversees different units. An
     overseer is a person or a team with grants on several organizations,
     or on a parent organization (its subtree covers every unit below it).
     The grant level `overseer` gives the same scope as `write` on the
     organization and its subtree, but it has a name, so the UI can show
     "Overseer of: A, B, C" on the person and on each organization.
   - **Provider staff see everything.** A caller with the `admin` role, or
     with a grant on the root organization, has every organization in
     scope. The provider's IT staff get write grants on the IT department.
   - **Links across tenants.** A relationship between a tenant CI and the
     shared infrastructure (an application of Retail that runs on a server
     of the IT department) needs write scope on one end and read scope on
     the other. Deleting it needs the same.
   - **Moving a CI** to another organization needs write scope on both the
     old and the new organization.
   - **The owner of a new CI.** For a user of a business unit, a CI created
     without an organization gets the only organization on which the user
     has write scope; when there are several, the user must choose one (the
     API answers 422, the form asks). The global default organization
     (`party.setting`) stays for trusted callers only: the worker, imports
     run by the provider, migrations, the demo loader, open mode.
3. **Read isolation with row level security.** PostgreSQL row level
   security policies on `cmdb.ci`, `cmdb.ci_rel` and the history tables show
   a caller only the CIs of the organizations in their read scope, plus the
   CIs of organizations marked `shared_read` (the shared infrastructure,
   read only). Relationships are visible when both ends are. The rules:
   - **Fail closed.** The API sets the caller's scope in the transaction
     (a setting, as it sets the roles today). With sign-in on, **no scope
     means no rows**: a missing or empty setting hides everything, it never
     shows everything. Trusted callers (the worker, migrations, the demo
     loader, open mode with sign-in off) must ask for everything on
     purpose: they set an explicit "all" marker, or connect with a
     separate database role that the policies let through. A forgotten
     setting is then an empty answer, not a leak.
   - **Database roles.** The migration owner owns the tables and runs the
     migrations. The API connects with another role, which is not the owner
     and has no `BYPASSRLS`. Every table with a policy has `FORCE ROW LEVEL
     SECURITY`, so even the owner goes through the policies unless it sets
     the "all" marker. No role used by the API or the worker has
     `BYPASSRLS` or is a superuser.
   - **Integrity checks that must see every row** (an organization that
     still owns CIs, the cycle check of the tree, a relationship rule, the
     impact walk) run as `SECURITY DEFINER` functions owned by the
     migration owner, with a fixed `search_path`. Their error messages must
     not leak the names or ids of CIs or organizations of other tenants:
     "the organization still owns configuration items", not "it owns
     app-x of Retail".
   - **CI names: matching is per class, name and organization.** The
     database does not make CI names unique, but the CSV import and the
     relationships by name match a CI by class and name, and refuse a name
     that several live CIs share ("2 live items of this class have this
     name"). With tenants this would leak (a unit learns that another unit
     has an `app-portal`) and would block two units that use the same name.
     Decision: from step 3 on, matching by name is per class, name **and**
     organization (the row's organization, or the caller's only
     organization), inside the caller's scope. Names stay not unique; no
     unique index per tenant is added.
   - **Leaks left by step 2, to close in step 3.** Two answers of step 2
     tell a caller something about organizations outside their scope:
     - The CSV import echoes the organization name the caller typed
       ("you have no write access to organization \"Health\""), and the
       organization resolver answers "unknown organization" or lists the
       paths of the organizations that share a name. So a caller learns
       which organization names exist. In step 3 the resolver must only
       see the organizations in the caller's read scope, and an
       organization outside it must get the same message as an unknown
       one.
     - `PATCH` and `DELETE /grants/{id}` look up the grant before the
       database checks the administrator: a non-admin caller gets 404 for
       an unknown id and 409 for a stale `row_version`, and 403 only for a
       grant that exists. So a non-admin can test whether a grant id
       exists. In step 3 these endpoints must answer 403 to a non-admin
       before any lookup.
   - **History.** `cmdb.ci_history` and `cmdb.ci_rel_history` get an `org_id`
     from step 3 on (the owner when the version was written), with a policy
     on it; older versions take the current owner of their CI. Change sets
     have no owner: a caller sees a change set only through the versions
     it can see, never by listing the change sets. The API log
     ([ADR 0014](0014-log-of-api-calls.md)) is readable by the provider
     only.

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
- Callers without a scope never see everything by accident: with sign-in
  on, no scope means no rows (step 3). Trusted callers (sign-in off,
  migrations, jobs, the demo loader) see everything because they ask for
  it, with an explicit marker or their own database role.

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

## Decision (step 2)

Migration 0015 adds write access per organization. Details that the plan
above did not fix:

- **Grants are data** in the schema `rights` (owned by the cmdb module, like
  the rights per class): `rights.org_grant (party_id or subject, org_id,
  level)`, one grant per grantee and organization. Every change is a row of
  `rights.org_grant_history` with its change set. Only an administrator
  changes them (CMD03 for others), checked in the database; with sign-in off
  everyone may, as for the rights per class. A grant never moves to another
  grantee or organization: remove it and add a new one. No foreign key goes to
  the party module: a trigger checks the grantee (an active person or team,
  `party.check_grantee`) and the organization (active, through
  `party.organization_info`).
- **The signed-in user is a person** through `party.party.keycloak_subject`
  = the `sub` of the token. Their grants are those of that active person, of
  the active teams they are in (`party.parties_of_subject`), and those made to
  the subject itself.
- **Machine clients** (the importer service account) have no person: a grant
  may name a Keycloak subject instead of a person or a team. The provider
  gives its importer a `write` grant on the root organization. A machine
  client is otherwise checked like a person: the `admin` role writes
  everywhere, and no grant means no write.
- **"Every organization"** is the `admin` role. A grant on a root
  organization covers that root and everything under it; with one root (the
  usual case) that is every organization. With several roots, each needs its
  own grant.
- **The check is a switch**, `rights.tenancy_setting.write_scope_checked`,
  off after the migration. Turned on, a signed-in writer without a grant
  changes nothing, so an upgrade with the check on at once would lock out
  every product owner and importer. An administrator gives the grants first,
  then turns the check on (`PUT /write-scope`, the Access page); the change is
  kept in `rights.tenancy_setting_history`. While it is off, everything works
  as in step 1. Step 3 needs it on.
- **One set-up statement.** `cmdb.begin_change()` already receives the roles
  and the subject; it now resolves the scope once (`rights.set_caller`) into
  transaction settings: `cairn.write_orgs` and `cairn.read_orgs` (arrays of
  organization ids, or `*`) and `cairn.write_grants` (for the default owner).
  A CSV check without a change set calls `rights.set_caller` itself. Roles set
  without a scope (`rights.set_roles` alone) are refused every write while the
  check is on: fail closed.
- **Read scope for links** is the organizations of every grant (any level)
  and every organization marked `shared_read` (that organization only, not
  its subtree).
- **Error messages name no organization** ("you have no write access to the
  organization of this item"), so they stay right when step 3 hides other
  tenants. A refused write is CMD03 (403); having to choose an organization is
  CMD01 (422). The CSV import reports both as row errors.
- **For the web UI**, `GET /me/organizations` gives the active organizations
  the caller may read or write, with the highest level that covers each, and
  the owner a new item gets without a choice. `GET /me` is unchanged: it needs
  no database.
- **Overseers** are shown on the Access page ("Overseers": who, and the
  organizations they oversee) and on the person page ("Overseer of").
- **The data the scope comes from is guarded.** The scope comes from
  `party.party.keycloak_subject` and `party.team_member`, which the
  `importer` role may change. While the check is on, a change that can widen
  someone's scope needs `admin` (CMD03): giving a person a Keycloak subject
  or changing it, making a person with a subject active again, and, for a
  team that holds a grant, adding or removing a member or making it active
  again. A person, team or organization with grants cannot be deleted
  (CMD01): remove the grants first. Deactivating one is allowed: an inactive
  person or team has no scope. The party module checks this in its own
  trigger, through `rights.party_has_grants(party)`,
  `rights.organization_granted(org)` and `rights.scope_checked()`, which the
  cmdb module publishes.
- **The only write grant** ignores a grant under another of the caller's
  write grants: write on Retail and on Shop (under Retail) is one
  organization, Retail, for the owner of a new CI.
- **Demo users.** The demo people have no Keycloak subject, and the demo
  realm's users get random ids on import, so no demo grants are loaded. To
  try it: set the sign-in subject of a demo person to the id of a Keycloak
  user, give grants on the Access page, and turn the check on.

## Coupling between the party and cmdb modules

The two modules now call each other synchronously, in the database, in both
directions:

- cmdb calls party: `party.check_owner(org)` and
  `party.default_organization()` (triggers on `cmdb.ci`, and the column
  default), `party.organization_name(org)`, `party.organization_subtree(org)`
  and the view `party.organization_info` (API reads, CSV import, history).
- cmdb (its `rights` schema) calls party since step 2:
  `party.check_grantee(party)`, `party.parties_of_subject(subject)`, and the
  views `party.grantee_info` and `party.organization_info` (grants and their
  names).
- party calls cmdb: `cmdb.organization_in_use(org)` (trigger on
  `party.party`), since step 2 `rights.party_has_grants(party)`,
  `rights.organization_granted(org)` and `rights.scope_checked()` (triggers
  on `party.party` and `party.team_member`), and, already since migration 0013,
  `cmdb.begin_change()`, `cmdb.current_change_set()` and the view
  `cmdb.change_set_info` (history of parties).
- In Python, `cairn.party.api` imports the request helpers of
  `cairn.cmdb.api` (session, change set headers).

This is accepted. The two modules share one database and one transaction,
so a check across them is exact and cheap, and tenancy is a core rule of
Cairn, not an add-on: every CI must have a valid owner at every moment. Each
module only calls the functions and views the other publishes
([ADR 0003](0003-modular-monolith-sql-first.md)), never its tables.

Moving one module out of the database would need: a copy of the
organizations in the cmdb database, kept up to date by events (the owner
check then reads the copy), and a check in the party service that asks the
cmdb (an API call or a copy of "organizations in use") before deactivating
an organization, with the race between them handled by the application
(a deactivation that is refused later, or CIs moved after the fact). The
change sets would need their own service or a copy too. This is a big
change: it is not planned.

## Consequences

- Every CI has exactly one owner. Shared ownership (one application paid by
  two units) is not modelled: the IT department owns it and marks it
  `shared_read`, or one unit owns it. Contacts with a role (roadmap 2.3) say
  who works on it.
- Moving a CI to another organization needs write scope on both the old and
  the new organization (step 2).
- `organization` is a fixed column of the CSV import: it is refused as the
  code of an attribute (a check on `cmdb.attr_def`).
- Step 3 changes every read path. Until then nothing is hidden: the data
  foundation must not be mistaken for isolation.
- Read leaks across tenants become the main risk of the tenancy steps (see
  the roadmap risks): every new query must go through the policies, and the
  tests of step 3 must try to read across tenants on every endpoint.
