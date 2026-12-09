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
   - **Leaks left by step 2, closed in step 3** (see "Decision (step 3)").
     Two answers of step 2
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

## Decision (step 3)

Migration 0016 adds read isolation. Where it differs from the plan above, or
fills it in:

- **One database user, a role per request.** The plan asked for a separate
  API database role. Cairn has one database user (one `CAIRN_DATABASE_URL`)
  that owns the tables and runs the migrations; asking every install for a
  second set of credentials is a large step. Instead, the migration creates
  `cairn_scoped`, a role that cannot log in, has no `BYPASSRLS`, is not a
  superuser and owns nothing, and grants it to the Cairn user. The set-up
  statement of a request (`rights.set_caller`) resolves the scope as in step
  2 and, last, switches the transaction to that role
  (`set_config('role', 'cairn_scoped', true)`). Commit or rollback ends the
  switch, so a pooled connection never keeps it. A DBA who does not let the
  Cairn user create roles creates it once (deploy/README.md); the migration
  stops with the commands to run.
- **Who switches.** A signed-in caller without the `admin` role, while both
  switches are on. Everyone else keeps the owner role and sees everything:
  administrators, sign-in off, the worker, migrations, the demo loader, and
  everyone while reading by organization is off. This is the "explicit"
  path of the plan: being trusted is the role, not a forgotten setting.
- **Fail closed.** The policies apply to `cairn_scoped` only and read the
  scope from transaction settings. Without settings (or with `*`), that role
  sees no row. Any other role that is not the owner sees no row either: no
  policy lets it in. A request that forgot the set-up statement would run as
  the owner and see everything: so `store.session()` runs it for every
  request with sign-in on (reads too, not only writes), the other modules use
  that session, and the leak suite of `tests/test_tenancy_rls.py` calls every
  GET operation of the OpenAPI document as a unit user. A new GET operation
  is in the suite at once; one with a new kind of path parameter fails it
  until the suite knows ids for it.
- **No FORCE ROW LEVEL SECURITY.** The plan asked for it. With FORCE, the
  owner goes through the policies too, so the SECURITY DEFINER checks, the
  migrations and the worker would each have to set an "all" marker; a
  forgotten marker in a migration would silently update no row, a worse
  failure than the one it prevents (the owner is never the role of a scoped
  request). The owner stays trusted by design.
- **Not a sandbox.** The role and the settings protect against mistakes in
  Cairn's own SQL, not against SQL written by an attacker: a session can
  `reset role` or change its settings. The API runs only fixed statements
  with parameters (docs/data-access.md rule 5).
- **A second switch, off after the migration.** `rights.tenancy_setting.
  read_scope_checked` ("Reading by organization", `PUT /read-scope`), so an
  upgrade hides nothing and the tests of step 2 keep their meaning. It needs
  the check of writes on (CMD01, 422); the check of writes cannot be turned
  off while it is on. Its changes are in the access history (`read_switch`).
- **What a scoped caller sees.** CIs of the organizations their grants cover
  (any level, each with its subtree), and of the `shared_read` organizations
  (that organization only). Relationships whose two ends they see. CI
  versions by the owner when the version was written (`ci_history.org_id`,
  from the snapshot; null before migration 0014: then the current owner).
  Relationship versions by the owners of their two ends when the version was
  written (`ci_rel_history.source_org_id` and `target_org_id`, filled by a
  trigger; the older versions got the owners of the day of the migration).
  The version that moved a CI in from a hidden organization shows no old
  values.
- **Parties.** Organizations in the read scope or under an organization the
  grants cover (a new sub-organization is in scope at once). Teams and people
  of an organization in the read scope. People of no organization belong to
  no tenant: every caller sees them. The caller's own person and teams. A
  membership when its team and person are visible; a party version when all
  its parties are, and the organizations it belonged to when it was written
  (`party.history.org_ids`: of a team, of a person, of the two of a
  membership) are in the read scope; the caller's own versions always. The
  version that moved a party in from a hidden organization shows no old
  values. Names of organizations outside the scope are hidden too: the tree
  shows an organization whose parent is hidden as a root, and a hidden parent
  or manager is null. Writes to teams and people stay checked by role, as in
  step 2.
- **Organizations are managed by administrators** while the check of writes
  is on (`party.trg_grants_guard`, CMD03, 403): a non-administrator (the
  `importer` role) may not create, change or delete an organization. A move
  in the tree changes the scope of every grant above or below it: an
  importer could move a shared organization under their own, or detach their
  own from its parent, and so get write access to more. A new name could also
  tell them, through the unique names, which names exist outside their
  scope.
- **Grants.** A scoped caller sees only their own grants and their history.
  `PATCH` and `DELETE /grants/{id}` answer 403 to a non-administrator before
  any lookup.
- **Hidden means unknown.** A CI, relationship, organization, team or person
  the caller may not see answers 404, and as a reference "unknown" (422), the
  same as an id that does not exist. The checks that must see every row (the
  relationship rules, the symmetric pair, history, the soft delete cascade,
  the checks of the party module, `cmdb.organization_in_use`,
  `rights.party_has_grants`) run as SECURITY DEFINER with a fixed
  `search_path`, and their messages name nothing. Small invoker triggers run
  before them (`ci_rel_0_visible`, `party_0_visible`,
  `team_member_0_visible`), so a hidden reference is reported as unknown
  first. A test keeps the list of definer functions: a new one is a reviewed
  choice.
- **Impact and reports.** `cmdb.impacted_by_set_full`, `cmdb.ha_eval_full`
  and `cmdb.single_points_of_failure_full` run the walks as the owner; the
  statement of the API joins the result to `cmdb.ci` as the caller. Impact
  lists the visible CIs and counts the others (`hidden`, "N hidden items of
  other organizations"); an id of a hidden CI in a path is null. The report
  lists the visible items; a hidden single point of failure is not named
  (`single_point_of_failure_hidden`) and hidden CIs of a path are counted
  (`hidden_in_path`). `cmdb.ha_eval` writes "an item of another
  organization" instead of a hidden name in its reasons.
- **CSV import.** The organization resolver sees only the organizations in
  scope: an organization outside it gets "unknown organization", as an
  unknown name. An organization whose parent is hidden starts a path, as in
  the tree: a unit user writes "Alpha Retail", not "Group/Alpha Retail". For a scoped caller, a row matches a CI by class, name and
  organization: the organization of the row, or else one the caller may
  write. A name of another unit is then a new item of the caller's unit.
- **Views** run with the rights of the caller (`security_invoker`), so the
  policies apply through them. A test checks every view.
- **Tables added later** need a grant to `cairn_scoped`, and a policy when
  they hold data of an organization. A test lists the tables the role may
  read that have no policy, against a reviewed list of tables without
  tenant data (metamodel, rights per class, settings, change sets).
- **Upgrade.** Migration 0016 adds a stored generated column to
  `cmdb.ci_history`: PostgreSQL rewrites the table under an exclusive lock,
  so plan the upgrade in a quiet moment on a large history.
- **Known limits.** An attribute of type `ci_ref` that names a CI of another
  organization still shows its id (the CI answers 404). The audit log is
  outside the policies: only administrators and the RSSI read it, as before.
  The jobs are outside the policies too: every Cairn role reads them, and
  they hold no data of an organization (a job type, its state and counts). A
  CI change by a unit user re-checks its `ci_ref` attributes as that user: a
  reference set by someone with a wider scope to a CI the user cannot see
  makes the change fail as a wrong value. The account (`username`) and the
  directory id (`external_id`) of a person are unique over all
  organizations: an importer who creates a person learns, from a 409
  ("already exists", without the value), that the account or id is taken
  somewhere. People data is managed by administrators and importers, who
  load it from the directory; it is not a secret of a unit. The names of
  organizations are unique per parent, but only administrators change them.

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
- party calls cmdb since step 3: the policies on `party.party` read the
  caller's scope through `rights.read_orgs()`, `rights.covered_orgs()` and
  `rights.caller_parties()`.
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
- Step 3 changes every read path. Nothing is hidden until an administrator
  turns reading by organization on.
- Read leaks across tenants become the main risk of the tenancy steps (see
  the roadmap risks): every new query must go through the policies, and the
  tests of step 3 must try to read across tenants on every endpoint.
