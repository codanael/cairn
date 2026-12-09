-- Tenancy, step 3 (ADR 0017): read isolation between organizations, with PostgreSQL row level security.
--
-- Owner decision, "hide and protect": a signed-in caller sees only the items of the organizations their grants cover
-- (any level, each with its subtree), plus the organizations marked `shared_read` (the shared infrastructure of the IT
-- department, read only). An overseer sees every organization they oversee. An administrator sees everything.
--
-- How it works:
-- - The API keeps one database user (no new credentials). For a scoped caller, the set-up statement of the request
--   (`rights.set_caller`, called by `cmdb.begin_change` for a write and by the API for every other request with sign-in
--   on) resolves the scope into transaction settings, as in step 2, and then switches the transaction to the role
--   `cairn_scoped`: `set_config('role', 'cairn_scoped', true)`. `cairn_scoped` is a NOLOGIN role without BYPASSRLS
--   that owns nothing, so the row level security policies below apply to it. Commit or rollback ends the switch.
-- - Trusted callers keep the table owner, which row level security lets through: sign-in off, the worker, the
--   migrations, the demo loader, an administrator, and everyone while the switch is off.
-- - Fail closed: the policies apply to `cairn_scoped` only and read the scope from the settings. Without settings, a
--   transaction in that role sees no row of any table with a policy. Any other role that is not the owner sees no row
--   either (no policy lets it in).
-- - The switch `rights.tenancy_setting.read_scope_checked` is off after this migration, so nobody loses visibility on
--   upgrade. An administrator turns it on (`PUT /read-scope`) after the grants are right; it needs the check of writes
--   (step 2) on. Turning the check of writes off needs it off first.
-- - Integrity checks that must see every row (relationship rules, history, the soft delete cascade, the checks of the
--   party module, an organization in use) run as SECURITY DEFINER, owned by the migration owner, with a fixed
--   search_path (pg_temp last). Their messages name no item and no organization. The visibility checks that come
--   before them (`ci_rel_0_visible`, `party_0_visible`, `team_member_0_visible`) run as the caller, so an item the
--   caller cannot see is reported as unknown, the same as an id that does not exist.
-- - Impact and the single points of failure walk the full graph (definer wrappers `cmdb.*_full`); the API masks what
--   the caller cannot see: a count of hidden items, null ids in paths, and `cmdb.ha_eval` writes "an item of another
--   organization" instead of a hidden name in its reasons.
-- - History: `cmdb.ci_history.org_id` is the owner when the version was written (from the snapshot, which holds
--   `org_id` since migration 0014); older versions use the current owner of their CI. A relationship version keeps
--   the owners of its two ends when it was written (`cmdb.ci_rel_history.source_org_id`, `target_org_id`), and a
--   party version the organizations it belonged to (`party.history.org_ids`); the versions written before this
--   migration get them from their snapshot or from the current owners.
-- - CSV import: for a scoped caller, a row matches a live CI by class, name and organization (the organization of the
--   row, or else one of the organizations the caller may write). The organization resolver only sees the
--   organizations in the caller's scope; an organization whose parent is hidden starts a path.
-- - Organizations are changed by administrators only while the check of writes is on (party.trg_grants_guard): a
--   move in the tree changes the scope of grants.
--
-- The role must exist before the migration can finish. The migration creates it when its user may create roles
-- (superuser or CREATEROLE). Otherwise it stops with the commands a DBA runs once (see deploy/README.md):
--     create role cairn_scoped nologin nosuperuser nocreatedb nocreaterole noinherit nobypassrls;
--     grant cairn_scoped to <the Cairn database user> with set true, inherit false;
-- Roles belong to the whole PostgreSQL cluster: several Cairn databases of one cluster share it.
--
-- Replaces rights.set_caller, rights.access_history, rights.trg_tenancy_setting_history and party.trg_grants_guard
-- of migration 0015, cmdb.import_cis_organization of migration 0014, cmdb.ha_eval of migration 0005, and
-- cmdb.import_cis_check of migration 0008 (same signatures).
--
-- Undo: turn the switch off (`select rights.set_read_scope_checked(false)` in a change set); then, to remove it all:
--       drop the policies and `alter table ... disable row level security` on cmdb.ci, cmdb.ci_rel, cmdb.ci_history,
--       cmdb.ci_rel_history, party.party, party.team_member, party.history, rights.org_grant,
--       rights.org_grant_history; drop the triggers ci_rel_0_visible, party_0_visible, team_member_0_visible and
--       tenancy_setting_1_rules and their functions; drop the functions of section 1 and 6; alter the functions of
--       section 5 back to `security invoker` and the views back to `security_invoker = false`; drop the columns
--       cmdb.ci_history.org_id, rights.tenancy_setting.read_scope_checked, rights.tenancy_setting_history.what and
--       read_scope_checked, cmdb.ci_rel_history.source_org_id and target_org_id, party.history.org_ids (with the
--       triggers ci_rel_history_orgs and history_orgs and their functions, and party.history_orgs); create the
--       replaced functions of migrations 0005, 0008, 0014 and 0015 again; revoke everything
--       from cairn_scoped and drop it (when no other database uses it). No data is lost.

-- 0. The role of scoped requests -------------------------------------------------------------------------------------

do $$
declare
    r pg_roles;
    may_create boolean := (select rolsuper or rolcreaterole from pg_roles where rolname = current_user);
begin
    select * into r from pg_roles where rolname = 'cairn_scoped';
    if r.rolname is null then
        if not may_create then
            raise exception 'the database role cairn_scoped is missing, and % may not create roles', current_user
                using hint = format('A DBA runs once: create role cairn_scoped nologin nosuperuser nocreatedb '
                                    'nocreaterole noinherit nobypassrls; grant cairn_scoped to %I with set true, '
                                    'inherit false; then run the migration again (deploy/README.md)', current_user);
        end if;
        create role cairn_scoped nologin nosuperuser nocreatedb nocreaterole noinherit nobypassrls;
        select * into r from pg_roles where rolname = 'cairn_scoped';
    end if;
    if r.rolsuper or r.rolbypassrls or r.rolcanlogin or r.rolcreaterole then
        raise exception 'the database role cairn_scoped must be NOLOGIN, NOSUPERUSER, NOCREATEROLE and NOBYPASSRLS';
    end if;
    -- cairn_scoped must not have the privileges of the owner of the tables: row level security would let it through.
    if pg_has_role('cairn_scoped', current_user, 'USAGE') then
        raise exception 'the database role cairn_scoped must not be a member of %, the owner of the tables',
            current_user;
    end if;
    -- The Cairn user switches to cairn_scoped for scoped requests (set role): it needs that membership.
    -- The role may exist (made by a DBA, or for another Cairn database of the cluster) while this user may not grant
    -- it (no ADMIN option on it): then the same message as above.
    if not pg_has_role(current_user, 'cairn_scoped', 'SET') then
        begin
            execute format('grant cairn_scoped to %I with set true, inherit false', current_user);
        exception when insufficient_privilege then
            raise exception 'the database role cairn_scoped is not granted to %, and % may not grant it',
                current_user, current_user
                using hint = format('A DBA runs once: grant cairn_scoped to %I with set true, inherit false; then run '
                                    'the migration again (deploy/README.md)', current_user);
        end;
    end if;
end $$;

-- 1. The scope of the transaction, as the policies read it -----------------------------------------------------------

set local search_path = rights, cmdb, public;

-- Is the read scope of this transaction isolated (a scoped caller with the switch on)? Set by set_caller only.
create function read_isolated()
returns boolean language sql stable set search_path = rights, cmdb, public as $$
    select coalesce(current_setting('cairn.read_isolated', true), '') = 'on'
$$;

-- A uuid[] transaction setting; empty when unset, empty, or `*` (fail closed: `*` never reaches the policies, because
-- callers with every organization keep the owner role).
create function setting_uuids(p_name text)
returns uuid[] language sql stable set search_path = rights, cmdb, public as $$
    select case when s like '{%' then s::uuid[] else '{}'::uuid[] end
    from (select coalesce(current_setting(p_name, true), '') as s) x
$$;

-- The organizations the caller may read: their grants (each with its subtree) and the shared organizations.
create function read_orgs()
returns uuid[] language sql stable set search_path = rights, cmdb, public as $$
    select setting_uuids('cairn.read_orgs')
$$;

-- The organizations the caller's grants cover (each with its subtree), without the shared ones: a new organization
-- under one of them is in scope at once.
create function covered_orgs()
returns uuid[] language sql stable set search_path = rights, cmdb, public as $$
    select setting_uuids('cairn.covered_orgs')
$$;

-- The organizations the caller may write (step 2).
create function write_orgs()
returns uuid[] language sql stable set search_path = rights, cmdb, public as $$
    select setting_uuids('cairn.write_orgs')
$$;

-- The person and the teams the caller acts as, and their Keycloak subject: they see their own grants.
create function caller_parties()
returns uuid[] language sql stable set search_path = rights, cmdb, public as $$
    select setting_uuids('cairn.parties')
$$;

create function caller_subject()
returns text language sql stable set search_path = rights, cmdb, public as $$
    select nullif(current_setting('cairn.subject', true), '')
$$;

-- 2. The switch ------------------------------------------------------------------------------------------------------

alter table tenancy_setting add column read_scope_checked boolean not null default false;
comment on column tenancy_setting.read_scope_checked is
    'Read isolation (ADR 0017, step 3): signed-in callers see only the items of their organizations. Needs '
    'write_scope_checked';
alter table tenancy_setting_history add column what text not null default 'write' check (what in ('write', 'read'));
alter table tenancy_setting_history add column read_scope_checked boolean;
comment on column tenancy_setting_history.what is
    'write: the check of writes was turned (write_scope_checked); read: read isolation was turned (read_scope_checked)';

-- Is read isolation on?
create function read_scope_checked()
returns boolean language sql stable set search_path = rights, cmdb, public as $$
    select coalesce((select s.read_scope_checked and s.write_scope_checked from tenancy_setting s), false)
$$;

-- Read isolation needs the check of writes: a caller who may read only some organizations must not write the others.
create function trg_tenancy_setting_rules()
returns trigger language plpgsql set search_path = rights, cmdb, public as $$
begin
    if new.read_scope_checked and not new.write_scope_checked then
        if old.read_scope_checked then
            raise exception 'turn off reading by organization first' using errcode = 'CMD01';
        end if;
        raise exception 'turn on the check of writes first' using errcode = 'CMD01';
    end if;
    return new;
end $$;
-- After tenancy_setting_0_admin (name order).
create trigger tenancy_setting_1_rules before update on tenancy_setting
    for each row execute function trg_tenancy_setting_rules();

-- Replaces rights.trg_tenancy_setting_history of migration 0015: a change of read isolation is kept too.
create or replace function trg_tenancy_setting_history()
returns trigger language plpgsql set search_path = rights, cmdb, public as $$
begin
    if new.write_scope_checked is distinct from old.write_scope_checked then
        insert into tenancy_setting_history (change_set_id, write_scope_checked, what)
        values (current_change_set(), new.write_scope_checked, 'write');
    end if;
    if new.read_scope_checked is distinct from old.read_scope_checked then
        insert into tenancy_setting_history (change_set_id, write_scope_checked, what, read_scope_checked)
        values (current_change_set(), new.write_scope_checked, 'read', new.read_scope_checked);
    end if;
    return null;
end $$;

-- Turn read isolation on or off (administrators only, CMD03, also when nothing changes). Needs a change set. Turning
-- it on needs the check of writes (CMD01). Returns the setting.
create function set_read_scope_checked(p_checked boolean)
returns jsonb language plpgsql set search_path = rights, cmdb, public as $$
declare
    roles text[] := current_roles();
begin
    if roles is not null and not 'admin' = any (roles) then
        raise exception 'only an administrator can change access by organization' using errcode = 'CMD03';
    end if;
    update tenancy_setting set read_scope_checked = p_checked
    where read_scope_checked is distinct from p_checked;
    return (select jsonb_build_object('checked', s.read_scope_checked) from tenancy_setting s);
end $$;

-- Replaces rights.access_history of migration 0015: a change of read isolation is a `read_switch`. Otherwise the same.
-- The grants a caller sees here follow the policies of section 4: an administrator sees every change, a scoped caller
-- only the changes of their own grants.
create or replace function access_history(p_limit int)
returns jsonb language sql stable set search_path = rights, cmdb, public as $$
    with changes as (
        (select h.id, h.at, 'grant' as kind, h.change_set_id, h.party_id, h.subject, h.org_id, h.old_level,
                h.new_level, null::boolean as checked
         from org_grant_history h order by h.at desc, h.id desc limit p_limit)
        union all
        (select h.id, h.at, case h.what when 'read' then 'read_switch' else 'switch' end, h.change_set_id, null, null,
                null, null, null, case h.what when 'read' then h.read_scope_checked else h.write_scope_checked end
         from tenancy_setting_history h order by h.at desc, h.id desc limit p_limit)),
    latest as (select * from changes order by at desc, id desc limit p_limit)
    select coalesce(jsonb_agg(jsonb_build_object(
        'at', c.at, 'kind', c.kind,
        'grantee', case when c.kind = 'grant' then jsonb_build_object(
                        'kind', case when c.subject is not null then 'machine' else coalesce(p.kind, 'person') end,
                        'id', c.party_id, 'name', coalesce(p.name, c.subject),
                        'active', coalesce(p.active, c.subject is not null)) end,
        'organization', case when c.kind = 'grant' then jsonb_build_object(
                             'id', c.org_id, 'name', o.name, 'active', coalesce(o.active, false)) end,
        'old_level', c.old_level, 'new_level', c.new_level, 'checked', c.checked,
        'actor', cs.actor, 'actor_subject', cs.actor_subject, 'reason', cs.reason)
        order by c.at desc, c.id desc), '[]'::jsonb)
    from latest c
    join change_set cs on cs.id = c.change_set_id
    left join party.grantee_info p on p.id = c.party_id
    left join party.organization_info o on o.id = c.org_id
$$;

-- Replaces rights.set_caller of migration 0015: also sets `cairn.covered_orgs`, and, when read isolation is on, the
-- caller's parties and subject (their own grants), `cairn.read_isolated`, and switches the transaction to the role
-- cairn_scoped, last: everything before runs as the owner and sees every grant and organization. Otherwise the same.
create or replace function set_caller(p_roles text[], p_subject text)
returns void language plpgsql set search_path = rights, cmdb, public as $$
declare
    write_orgs uuid[];
    read_orgs uuid[];
    covered uuid[];
    grant_orgs uuid[];
begin
    if p_roles is null then
        return;
    end if;
    perform set_roles(p_roles);
    if 'admin' = any (p_roles) or not scope_checked() then
        perform set_config('cairn.write_orgs', '*', true);
        perform set_config('cairn.read_orgs', '*', true);
        perform set_config('cairn.write_grants', '{}', true);
        return;
    end if;
    select coalesce(array_agg(distinct c.org_id) filter (where c.level in ('write', 'overseer')), '{}'),
           coalesce(array_agg(distinct c.org_id), '{}'),
           coalesce(array_agg(distinct c.grant_org_id) filter (where c.level in ('write', 'overseer') and o.active),
                    '{}')
    into write_orgs, covered, grant_orgs
    from covered_by_grants(p_subject) c
    left join party.organization_info o on o.id = c.grant_org_id;
    read_orgs := covered || array(select o.id from party.organization_info o where o.shared_read);
    grant_orgs := top_organizations(grant_orgs);
    perform set_config('cairn.write_orgs', write_orgs::text, true);
    perform set_config('cairn.read_orgs', read_orgs::text, true);
    perform set_config('cairn.covered_orgs', covered::text, true);
    perform set_config('cairn.write_grants', grant_orgs::text, true);
    if read_scope_checked() then
        perform set_config('cairn.parties', array(select party.parties_of_subject(p_subject))::text, true);
        perform set_config('cairn.subject', coalesce(p_subject, ''), true);
        perform set_config('cairn.read_isolated', 'on', true);
        perform set_config('role', 'cairn_scoped', true);
    end if;
end $$;

-- 3. What cairn_scoped may touch -------------------------------------------------------------------------------------

-- Reads of every table of the modules that requests use; the policies of section 4 filter the tables that hold data
-- of an organization. Writes only where the API writes as the caller: CIs and relationships, parties and members
-- (their rules are checked by triggers), and grants (the trigger refuses every non-administrator: CMD03). History,
-- change sets and settings are written by the owner (SECURITY DEFINER triggers, or before the switch). Nothing in the
-- schemas audit and jobs: those requests never switch. A table added later needs its own grant, and a policy when it
-- holds data of an organization (tests/test_tenancy_rls.py checks it).
grant usage on schema cmdb, rights, party to cairn_scoped;
grant select on all tables in schema cmdb, rights, party to cairn_scoped;
grant insert, update on cmdb.ci, cmdb.ci_rel to cairn_scoped;
grant insert, update, delete on party.party, party.team_member to cairn_scoped;
grant insert on rights.org_grant to cairn_scoped;

-- Views run with the rights of the caller, so the policies apply through them (PostgreSQL 15 and later).
alter view cmdb.change_set_info set (security_invoker = true);
alter view cmdb.class_attr_effective set (security_invoker = true);
alter view cmdb.rel_flow set (security_invoker = true);
alter view party.organization_info set (security_invoker = true);
alter view party.grantee_info set (security_invoker = true);

-- 4. Policies --------------------------------------------------------------------------------------------------------

-- Each `(select rights.x())` is computed once per statement. The policies apply to cairn_scoped only: the owner is
-- let through by PostgreSQL (the tables do not FORCE row level security, see ADR 0017), and any other role sees
-- nothing.

-- The owner when the version was written; null for the versions written before migration 0014.
alter table cmdb.ci_history add column org_id uuid generated always as ((snapshot ->> 'org_id')::uuid) stored;
comment on column cmdb.ci_history.org_id is
    'The organization that owned the CI when this version was written (from the snapshot); null before migration 0014';

alter table cmdb.ci enable row level security;
create policy ci_scoped on cmdb.ci to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[]));

-- A relationship is visible when both of its ends are.
alter table cmdb.ci_rel enable row level security;
create policy ci_rel_scoped on cmdb.ci_rel to cairn_scoped
    using (exists (select 1 from cmdb.ci s where s.id = source_ci_id)
           and exists (select 1 from cmdb.ci t where t.id = target_ci_id));

alter table cmdb.ci_history enable row level security;
create policy ci_history_scoped on cmdb.ci_history for select to cairn_scoped
    using (case when org_id is not null then org_id = any ((select rights.read_orgs())::uuid[])
                else exists (select 1 from cmdb.ci c where c.id = ci_history.ci_id) end);

-- The owners of the two ends when a relationship version was written, as cmdb.ci_history.org_id for a CI: a version
-- written while an end belonged to another organization stays hidden after that CI moves into the caller's scope.
-- Filled by a trigger (the snapshot of a relationship does not hold them); the versions written before this migration
-- get the current owners. Null (no such CI) hides the version.
alter table cmdb.ci_rel_history add column source_org_id uuid, add column target_org_id uuid;
comment on column cmdb.ci_rel_history.source_org_id is
    'The organization that owned the source CI when this version was written (before migration 0016: when migrated)';
comment on column cmdb.ci_rel_history.target_org_id is
    'The organization that owned the target CI when this version was written (before migration 0016: when migrated)';
update cmdb.ci_rel_history h
set source_org_id = (select c.org_id from cmdb.ci c where c.id = (h.snapshot ->> 'source_ci_id')::uuid),
    target_org_id = (select c.org_id from cmdb.ci c where c.id = (h.snapshot ->> 'target_ci_id')::uuid);

-- Runs inside cmdb.trg_ci_rel_history (SECURITY DEFINER, the only writer of the table), so it sees every CI.
create function cmdb.trg_ci_rel_history_orgs()
returns trigger language plpgsql set search_path = cmdb, public as $$
begin
    new.source_org_id := (select c.org_id from ci c where c.id = (new.snapshot ->> 'source_ci_id')::uuid);
    new.target_org_id := (select c.org_id from ci c where c.id = (new.snapshot ->> 'target_ci_id')::uuid);
    return new;
end $$;
create trigger ci_rel_history_orgs before insert on cmdb.ci_rel_history
    for each row execute function cmdb.trg_ci_rel_history_orgs();

alter table cmdb.ci_rel_history enable row level security;
create policy ci_rel_history_scoped on cmdb.ci_rel_history for select to cairn_scoped
    using (source_org_id = any ((select rights.read_orgs())::uuid[])
           and target_org_id = any ((select rights.read_orgs())::uuid[]));

-- An organization in the read scope, or under an organization the grants cover (also one created by this
-- transaction); a team, or a person, of an organization in the read scope; a person of no organization (they belong
-- to no tenant); the caller's own person and teams.
alter table party.party enable row level security;
create policy party_scoped on party.party to cairn_scoped
    using (id = any ((select rights.caller_parties())::uuid[])
           or case kind
                  when 'organization' then id = any ((select rights.read_orgs())::uuid[])
                                           or parent_id = any ((select rights.covered_orgs())::uuid[])
                  when 'team' then parent_id = any ((select rights.read_orgs())::uuid[])
                  else parent_id is null or parent_id = any ((select rights.read_orgs())::uuid[])
              end);

-- A membership is visible when its team and its person are.
alter table party.team_member enable row level security;
create policy team_member_scoped on party.team_member to cairn_scoped
    using (exists (select 1 from party.party t where t.id = team_id)
           and exists (select 1 from party.party p where p.id = person_id));

-- The organizations of a party version when it was written: the organization of a team or of a person (none for a
-- person of no organization); the organizations of the team and of the person of a membership; none for an
-- organization (organizations are changed by administrators only while access by organization is checked, see
-- party.trg_grants_guard below). A version written while a person or a team belonged to another organization stays
-- hidden after they move into the caller's scope. Filled by a trigger; the versions written before this migration
-- take the organization from their snapshot (a party), or the current ones (a membership). Null hides the version.
alter table party.history add column org_ids uuid[];
comment on column party.history.org_ids is
    'The organizations this version belonged to when it was written (a team, a person, the two of a membership)';

create function party.history_orgs(p_entity text, p_snapshot jsonb)
returns uuid[] language sql stable set search_path = party, public as $$
    select case
        when p_entity = 'party' and p_snapshot ->> 'kind' = 'organization' then '{}'::uuid[]
        when p_entity = 'party' then array_remove(array[(p_snapshot ->> 'parent_id')::uuid], null)
        else array_remove(array[(select p.parent_id from party p where p.id = (p_snapshot ->> 'team_id')::uuid),
                                (select p.parent_id from party p where p.id = (p_snapshot ->> 'person_id')::uuid)],
                          null) end
$$;
update party.history set org_ids = party.history_orgs(entity, snapshot);

-- Runs inside party.trg_history (SECURITY DEFINER, the only writer of the table), so it sees every party.
create function party.trg_history_orgs()
returns trigger language plpgsql set search_path = party, public as $$
begin
    new.org_ids := history_orgs(new.entity, new.snapshot);
    return new;
end $$;
create trigger history_orgs before insert on party.history
    for each row execute function party.trg_history_orgs();

-- A version is visible when every party it is about is, and every organization it belonged to when it was written is
-- in the read scope (the caller's own person and teams: always).
alter table party.history enable row level security;
create policy history_scoped on party.history for select to cairn_scoped
    using (not exists (select 1 from unnest(parties) as x(id)
                       where not exists (select 1 from party.party p where p.id = x.id))
           and (org_ids <@ (select rights.read_orgs())::uuid[]
                or (entity = 'party' and entity_id = any ((select rights.caller_parties())::uuid[]))));

-- A scoped caller sees their own grants only. No insert policy: the administrator check refuses the insert first.
alter table rights.org_grant enable row level security;
create policy org_grant_scoped on rights.org_grant for select to cairn_scoped
    using (party_id = any ((select rights.caller_parties())::uuid[]) or subject = (select rights.caller_subject()));

alter table rights.org_grant_history enable row level security;
create policy org_grant_history_scoped on rights.org_grant_history for select to cairn_scoped
    using (party_id = any ((select rights.caller_parties())::uuid[]) or subject = (select rights.caller_subject()));

-- 5. Integrity checks see every row ----------------------------------------------------------------------------------

-- These functions keep rules that span organizations (a relationship to a CI of another organization, the history
-- of a CI, an organization that still owns CIs, a team with members of other organizations). They run as their
-- owner, the owner of the tables, so the policies do not hide rows from them. Each has a fixed search_path (pg_temp
-- last, so a temporary table or function of the session cannot stand in for one of Cairn), and its
-- messages name no item and no organization. tests/test_tenancy_rls.py keeps the list of every SECURITY DEFINER
-- function: a new one must be added there on purpose.
alter function cmdb.trg_ci_history() security definer set search_path = cmdb, public, pg_temp;
alter function cmdb.trg_ci_rel_history() security definer set search_path = cmdb, public, pg_temp;
alter function cmdb.trg_ci_delete_cascade() security definer set search_path = cmdb, public, pg_temp;
alter function cmdb.trg_ci_rel_validate() security definer set search_path = cmdb, public, pg_temp;
alter function cmdb.trg_ci_rel_symmetric() security definer set search_path = cmdb, public, pg_temp;
alter function cmdb.organization_in_use(uuid, boolean) security definer set search_path = cmdb, public, pg_temp;
alter function party.trg_party_validate() security definer set search_path = party, public, pg_temp;
alter function party.trg_team_member_validate() security definer set search_path = party, public, pg_temp;
alter function party.trg_organization_owner() security definer set search_path = party, public, pg_temp;
alter function party.trg_history() security definer set search_path = party, public, pg_temp;
alter function party.parties_of_subject(text) security definer set search_path = party, public, pg_temp;
alter function rights.party_has_grants(uuid) security definer set search_path = rights, cmdb, public, pg_temp;
alter function rights.organization_granted(uuid) security definer set search_path = rights, cmdb, public, pg_temp;

-- The checks that come first run as the caller: an end, a parent, a manager, a team or a person the caller cannot see
-- is unknown, with the same message as an id that does not exist. For trusted callers they see everything, as the
-- checks after them.
create function cmdb.trg_ci_rel_visible()
returns trigger language plpgsql set search_path = cmdb, public as $$
begin
    if tg_op = 'INSERT' or (new.source_ci_id, new.target_ci_id) is distinct from (old.source_ci_id, old.target_ci_id)
    then
        if not exists (select 1 from ci where id = new.source_ci_id)
           or not exists (select 1 from ci where id = new.target_ci_id) then
            raise exception 'the source or the target CI does not exist' using errcode = 'CMD01';
        end if;
    end if;
    return new;
end $$;
-- After ci_rel_0_rights and ci_rel_0_scope, before ci_rel_symmetric and ci_rel_validate (name order).
create trigger ci_rel_0_visible before insert or update on cmdb.ci_rel
    for each row execute function cmdb.trg_ci_rel_visible();

create function party.trg_party_visible()
returns trigger language plpgsql set search_path = party, public as $$
begin
    if new.parent_id is not null and (tg_op = 'INSERT' or new.parent_id is distinct from old.parent_id)
       and not exists (select 1 from party p where p.id = new.parent_id) then
        raise exception 'unknown organization' using errcode = 'CMD01';
    end if;
    if new.manager_id is not null and (tg_op = 'INSERT' or new.manager_id is distinct from old.manager_id)
       and not exists (select 1 from party p where p.id = new.manager_id) then
        raise exception 'unknown manager' using errcode = 'CMD01';
    end if;
    return new;
end $$;
-- After party_0_rights and party_0_rights_grants, before party_1_validate (name order).
create trigger party_0_visible before insert or update on party.party
    for each row execute function party.trg_party_visible();

create function party.trg_team_member_visible()
returns trigger language plpgsql set search_path = party, public as $$
begin
    if tg_op = 'INSERT' then
        if not exists (select 1 from party p where p.id = new.team_id) then
            raise exception 'unknown team' using errcode = 'CMD01';
        elsif not exists (select 1 from party p where p.id = new.person_id) then
            raise exception 'unknown person' using errcode = 'CMD01';
        end if;
    end if;
    return new;
end $$;
-- After team_member_0_rights and team_member_0_rights_grants, before team_member_1_validate (name order).
create trigger team_member_0_visible before insert or update on party.team_member
    for each row execute function party.trg_team_member_visible();

-- 6. Impact and reports walk the full graph --------------------------------------------------------------------------

set local search_path = cmdb, public;

-- The walks of migrations 0004 and 0005 as their owner, so the policies hide nothing from them: a failure of the
-- shared infrastructure impacts the items of every organization, and the answer must count them. The API joins the
-- result to cmdb.ci as the caller and masks what the caller cannot see. The walks themselves stay inlinable SQL
-- functions; these wrappers only change who runs them.
create function impacted_by_set_full(p_cis uuid[], p_max_depth int default 10)
returns table (ci_id uuid, depth int, path uuid[], via text[], severity text)
language plpgsql stable security definer set search_path = cmdb, public, pg_temp as $$
begin
    return query select * from cmdb.impacted_by_set(p_cis, p_max_depth);
end $$;

create function ha_eval_full(p_failed uuid[], p_joint boolean default true)
returns table (sid uuid, ci_id uuid, outcome text, reason text)
language plpgsql stable security definer set search_path = cmdb, public, pg_temp as $$
begin
    return query select * from cmdb.ha_eval(p_failed, p_joint);
end $$;

create function single_points_of_failure_full(p_max_depth int default 50)
returns table (ci_id uuid, spof_id uuid, outcome text, reason text, path uuid[])
language plpgsql stable security definer set search_path = cmdb, public, pg_temp as $$
begin
    return query select * from cmdb.single_points_of_failure(p_max_depth);
end $$;

-- Replaces cmdb.ha_eval of migration 0005: the reasons name an item of an organization outside the caller's read scope
-- as "an item of another organization" (the walk runs as the owner, see ha_eval_full), once: a reason that already
-- starts with it does not get it twice. Otherwise the same.
create or replace function ha_eval(p_failed uuid[], p_joint boolean default true)
returns table (sid uuid, ci_id uuid, outcome text, reason text)
language sql stable as $$
    with recursive
    sc as (select case when p_joint then p_failed[1] else x end as sid, x from unnest(p_failed) as u(x)),
    ops as materialized (select array_agg(code) as codes from cmdb.lifecycle_state where is_operational),
    live as not materialized (
        select c.id,
               case when (select rights.read_isolated()) and not c.org_id = any ((select rights.read_orgs())::uuid[])
                    then 'an item of another organization' else c.name end as name,
               c.class_id, c.attrs
        from cmdb.ci c
        where c.deleted_at is null and c.lifecycle = any ((select codes from ops)::text[])),
    hosts as not materialized (select l.id, l.class_id from live l where cmdb.class_under(l.class_id, 'host')),
    rel as not materialized (
        select r.source_ci_id as s, r.target_ci_id as g, t.code
        from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id
        where r.deleted_at is null
          and t.code in ('runs_on', 'located_in', 'member_of', 'depends_on', 'contains')),
    -- the hosts lost in each scenario, found downwards from the failed CIs: a VM on a failed server, a host in
    -- a failed datacenter, every member of a failed cluster. Only what the failure touches is read.
    down(sid, h) as (
        select sid, x from sc
        union
        select d.sid, r.s from down d
        join rel r on r.g = d.h and r.code in ('runs_on', 'located_in', 'member_of')
        join hosts on hosts.id = r.s),
    hf as (select d.sid, d.h from down d join hosts on hosts.id = d.h),
    -- instances running on a lost host, directly or through a cluster it belongs to
    aw as (
        select r.s as w from hf join rel r on r.g = hf.h and r.code = 'runs_on'
        union
        select r.s from hf join rel m on m.s = hf.h and m.code = 'member_of'
        join rel r on r.g = m.g and r.code = 'runs_on'),
    wl as not materialized (
        select l.id, l.name, l.attrs ->> 'ha_mode' as mode from live l
        join cmdb.ci_class k on k.id = l.class_id where k.code in ('application_instance', 'database_instance')),
    place as (
        select r.s as w, r.g as h, null::uuid as c
        from rel r join aw on aw.w = r.s join wl on wl.id = r.s join hosts on hosts.id = r.g where r.code = 'runs_on'
        union
        select r.s, m.s, r.g
        from rel r join aw on aw.w = r.s join wl on wl.id = r.s
        join live cl on cl.id = r.g and cmdb.class_under(cl.class_id, 'cluster')
        join rel m on m.code = 'member_of' and m.g = cl.id
        join hosts on hosts.id = m.s
        where r.code = 'runs_on'),
    tot as (select w, count(distinct h) as total from place group by w),
    cl as (
        select p.w, count(distinct p.c) as n,
               min((c.attrs ->> 'replicas')::int) as min_replicas,
               coalesce(bool_or(c.attrs ->> 'replicas' is null), false) as replicas_missing,
               count(distinct p.c) filter (where cmdb.class_under(c.class_id, 'openshift_workload')) as n_os
        from place p join live c on c.id = p.c group by p.w),
    aff as (
        select p.w, f.sid, count(distinct p.h) as failed from place p join hf f on f.h = p.h group by p.w, f.sid),
    -- vm_restart: for each failed host, can it restart on another working server?
    fh as (
        select p.w, f.sid,
               case when exists (select 1 from sc where sc.sid = f.sid and sc.x = p.h) then 'no'
                    else coalesce((
                        select case when bool_or(q.st = 'yes') then 'yes' when bool_or(q.st = 'unknown') then 'unknown'
                                    else 'no' end
                        from (select case
                                  when v.attrs ->> 'ha_enabled' is null then 'unknown'
                                  when v.attrs ->> 'ha_enabled' <> 'true' then 'no'
                                  when exists (select 1 from rel m2 join hosts s on s.id = m2.s
                                               where m2.code = 'member_of' and m2.g = v.id
                                                 and cmdb.class_under(s.class_id, 'server')
                                                 and not exists (select 1 from hf f2 where f2.sid = f.sid and f2.h = s.id))
                                       then 'yes' else 'no' end as st
                              from rel m join live v on v.id = m.g and cmdb.class_under(v.class_id, 'vmware_cluster')
                              where m.code = 'member_of' and m.s = p.h) q), 'unknown') end as rs
        from place p join hf f on f.h = p.h),
    vmr as (select w, sid, count(*) filter (where rs = 'yes') as yes_n, count(*) filter (where rs = 'unknown') as unk_n
            from fh group by w, sid),
    coded as (
        select a.sid, wl.id as w, wl.name, case
            when wl.mode is null then 'mode_missing'
            when wl.mode = 'none' then 'none'
            when wl.mode in ('active_active', 'active_passive') then
                case when t.total >= 2 and t.total > a.failed then wl.mode || '_ok'
                     when t.total < 2 then 'single' else 'all_lost' end
            when wl.mode = 'cluster' then
                case when coalesce(c.n, 0) = 0 then 'no_cluster'
                     when t.total >= 2 and t.total > a.failed then 'cluster_ok' else 'cluster_lost' end
            when wl.mode = 'container_replicas' then
                case when coalesce(c.n_os, 0) = 0 or c.replicas_missing then 'replicas_unknown'
                     when c.min_replicas >= 2 and t.total >= 2 and t.total > a.failed then 'replicas_ok'
                     else 'replicas_lost' end
            when wl.mode = 'vm_restart' then
                case when t.total > a.failed or coalesce(v.yes_n, 0) > 0 then 'vm_ok'
                     when coalesce(v.unk_n, 0) > 0 then 'vm_unknown' else 'vm_no' end
        end as code
        from aff a join wl on wl.id = a.w join tot t on t.w = a.w
        left join cl c on c.w = a.w left join vmr v on v.w = a.w and v.sid = a.sid),
    msg(code, outcome, reason) as (values
        ('mode_missing', 'unknown', 'the HA mode is not set'),
        ('none', 'stops', 'no high availability'),
        ('active_active_ok', 'keeps_working', 'runs on several hosts and one survives'),
        ('active_passive_ok', 'keeps_working', 'a passive host takes over'),
        ('single', 'stops', 'it runs on one host only'),
        ('all_lost', 'stops', 'every host it runs on is lost'),
        ('no_cluster', 'unknown', 'mode is cluster but no cluster is recorded'),
        ('cluster_ok', 'keeps_working', 'another cluster node takes over'),
        ('cluster_lost', 'stops', 'the cluster has one node, or no node survives'),
        ('replicas_unknown', 'unknown', 'the number of replicas or the OpenShift workload is not recorded'),
        ('replicas_ok', 'keeps_working', 'replicas keep running on other nodes'),
        ('replicas_lost', 'stops', 'fewer than 2 replicas, one node, or no node survives'),
        ('vm_ok', 'keeps_working', 'restarts on another host (hypervisor HA)'),
        ('vm_unknown', 'unknown', 'HA is not recorded on the VMware cluster of the VM'),
        ('vm_no', 'stops', 'hypervisor HA cannot restart it')),
    inst as (select c.sid, c.w as id, c.name, m.outcome, m.reason from coded c join msg m using (code)),
    -- an application works while one instance works; an instance not hit works if it has a placement
    app as (
        select i.sid, r.s as id,
               case when bool_or(coalesce(i2.outcome, case when t.w is null then 'unknown' else 'keeps_working' end)
                                 = 'keeps_working') then 'keeps_working'
                    when bool_or(coalesce(i2.outcome, 'keeps_working') = 'unknown'
                                 or (i2.outcome is null and t.w is null)) then 'unknown'
                    else 'stops' end as outcome,
               min(coalesce(w2.name || ': ' || i2.reason, w2.name || ': not affected')) as reason
        from (select distinct sid, id from inst) i
        join rel r on r.code = 'contains' and r.g = i.id
        join live a on a.id = r.s and exists (select 1 from cmdb.ci_class k where k.id = a.class_id and k.code = 'application')
        join rel r2 on r2.code = 'contains' and r2.s = r.s
        join wl w2 on w2.id = r2.g
        left join inst i2 on i2.sid = i.sid and i2.id = w2.id
        left join tot t on t.w = w2.id
        group by i.sid, r.s),
    item as (select sid, id, outcome, reason from inst union all select sid, id, outcome, reason from app),
    -- who depends on an affected item, directly or through other dependencies
    dep(s, t) as (
        select r.s, r.g from rel r where r.code = 'depends_on' and r.g in (select id from item)
        union
        select r.s, d.t from dep d join rel r on r.code = 'depends_on' and r.g = d.s),
    allrows as (
        select sid, id, outcome, reason from item
        union all
        select i.sid, d.s, i.outcome,
               case when n.name = 'an item of another organization'
                         and i.reason like 'an item of another organization: %' then i.reason
                    else n.name || ': ' || i.reason end
        from item i join dep d on d.t = i.id join live n on n.id = i.id
        join live s on s.id = d.s),
    ranked as (
        select distinct on (sid, id) sid, id, outcome, reason from allrows
        order by sid, id, case outcome when 'stops' then 3 when 'unknown' then 2 else 1 end desc, reason)
    select sid, id, outcome, reason from ranked
$$;


-- 7. CSV import: matching by class, name and organization -----------------------------------------------------------

-- Replaces cmdb.import_cis_check of migration 0008: for a scoped caller (read isolation on), a row matches a live CI
-- of its class and name only in the organization of the row, or, without one, in the organizations the caller may
-- write (ADR 0017: names stay not unique; two units may use the same name). The policies already hide the CIs of
-- other organizations. import_cis runs import_cis_organization first, so `imp.org_id` is known here. Otherwise the
-- same.
create or replace function import_cis_check(p_decimal_comma boolean)
returns void language plpgsql set search_path = cmdb, public as $$
begin
    -- The same item twice in the file.
    update imp i set messages = i.messages || format('the file has this item more than once (lines %s)', d.lines)
    from (select class_id, lower(name) as lname, string_agg(line::text, ', ' order by line) as lines
          from imp where class_id is not null and name <> ''
          group by class_id, lower(name) having count(*) > 1) d
    where i.class_id = d.class_id and lower(i.name) = d.lname;

    -- The live CI each row is about, if any.
    update imp i set ci_id = case when m.n = 1 then m.ids[1] end,
                     old_attrs = case when m.n = 1 then m.attrs end,
                     old_lifecycle = case when m.n = 1 then m.lifecycle end,
                     messages = i.messages || case when m.n > 1
                         then array[format('%s live items of this class have this name', m.n)] else '{}' end
    from (select i2.line, count(c.id) as n, array_agg(c.id) as ids, min(c.attrs::text)::jsonb as attrs,
                 min(c.lifecycle) as lifecycle
          from imp i2 join ci c on c.class_id = i2.class_id and lower(c.name) = lower(i2.name)
                                and c.deleted_at is null
                                and (not (select rights.read_isolated())
                                     or (i2.org_id is not null and c.org_id = i2.org_id)
                                     or (i2.org_id is null and c.org_id = any ((select rights.write_orgs())::uuid[])))
          group by i2.line) m
    where i.line = m.line;

    -- Cells to attribute values: unknown attributes and values that do not fit their type are errors.
    update imp i set attrs = coalesce(v.attrs, '{}'), messages = i.messages || coalesce(v.errors, '{}')
    from (select x.line,
                 jsonb_object_agg(x.key, x.val) filter (where x.problem is null) as attrs,
                 array_agg(x.problem order by x.key) filter (where x.problem is not null) as errors
          from (select y.line, y.key, y.val,
                       case when y.code is null then format('class "%s" has no attribute "%s"', y.class_code, y.key)
                            when y.val is null or not attr_value_ok(y.data_type, y.enum_values, y.ref_class_id, y.val)
                            then format('%s: "%s" is not %s', y.label, y.cell_text, case y.data_type
                                    when 'int' then 'a whole number'
                                    when 'decimal' then 'a number'
                                    when 'bool' then 'yes or no'
                                    when 'date' then 'a date (YYYY-MM-DD)'
                                    when 'timestamp' then 'a date and time (YYYY-MM-DDTHH:MM:SSZ)'
                                    when 'ip' then 'an IP address'
                                    when 'cidr' then 'a network (for example 10.0.0.0/24)'
                                    when 'mac' then 'a MAC address'
                                    when 'ci_ref' then 'the ID of a live item of the right class'
                                    when 'json' then 'valid JSON'
                                    when 'enum' then 'one of: ' || array_to_string(y.enum_values, ', ')
                                    else 'valid' end)
                       end as problem
                from (select i2.line, i2.class_code, cell.key, cell.value as cell_text, e.code, e.label, e.data_type,
                             e.enum_values, e.ref_class_id,
                             case when e.code is not null
                                  then csv_value(e.data_type, cell.value, p_decimal_comma) end as val
                      from imp i2
                      cross join lateral jsonb_each_text(i2.cells) cell
                      left join class_attr_effective e on e.class_id = i2.class_id and e.code = cell.key
                      where i2.class_id is not null and btrim(cell.value) <> ''
                      offset 0) y) x  -- offset 0: compute csv_value once per cell
          group by x.line) v
    where i.line = v.line;

    -- Required attributes, once the row is applied: every missing one is named.
    update imp i set messages = i.messages || m.missing
    from (select i2.line, array_agg(format('%s is required', e.label) order by e.code) as missing
          from imp i2 join class_attr_effective e on e.class_id = i2.class_id
          where e.is_required and not (coalesce(i2.old_attrs, '{}') || i2.attrs) ? e.code
          group by i2.line) m
    where i.line = m.line;
end $$;

-- Replaces cmdb.import_cis_organization of migration 0014: the tree starts at the organizations whose parent the
-- caller cannot see (as the organization tree of the API), not only at the roots, so a unit user names their own
-- organization and a shared one, and a path starts at the first organization the caller sees. For trusted callers
-- every parent is visible: the same as before. Otherwise the same.
create or replace function import_cis_organization()
returns void language plpgsql set search_path = cmdb, public as $$
begin
    with recursive tree(id, name, path, shown) as (
        select o.id, o.name, lower(o.name), o.name
        from party.organization_info o
        where o.active
          and (o.parent_id is null
               or not exists (select 1 from party.organization_info x where x.id = o.parent_id))
        union all
        select o.id, o.name, t.path || '/' || lower(o.name), t.shown || '/' || o.name
        from party.organization_info o join tree t on o.parent_id = t.id where o.active),
    asked as (
        select distinct i.org_text,
               lower(array_to_string(array(select btrim(s) from unnest(string_to_array(i.org_text, '/')) s), '/'))
                   as path
        from imp i where i.org_text is not null),
    matched as (
        select a.org_text,
               (select array_agg(t.id) from tree t where t.path = a.path) as by_path,
               (select array_agg(t.id) from tree t where lower(t.name) = lower(a.org_text)) as by_name,
               (select string_agg(format('"%s"', t.shown), ' or ' order by t.shown) from tree t
                where lower(t.name) = lower(a.org_text)) as by_name_paths
        from asked a)
    update imp i set
        org_id = case when cardinality(f.by_path) = 1 then f.by_path[1]
                      when cardinality(f.by_name) = 1 then f.by_name[1] end,
        messages = i.messages || case
            when cardinality(f.by_path) = 1 or cardinality(f.by_name) = 1 then '{}'::text[]
            when cardinality(f.by_name) > 1 then array[format(
                '%s active organizations are named "%s": give its path from the root: %s',
                cardinality(f.by_name), i.org_text, f.by_name_paths)]
            else array[format('unknown organization "%s"', i.org_text)] end
    from matched f
    where i.org_text = f.org_text;
end $$;

-- 8. Organizations are changed by administrators -------------------------------------------------------------------

set local search_path = party, public;

-- Replaces party.trg_grants_guard of migration 0015: while the check of writes is on, the organizations are managed
-- by administrators only (CMD03): a non-administrator (the `importer` role) may not create, change or delete an
-- organization. Moving an organization (parent_id) changes the scope of every grant above or below it: an importer
-- could move a shared organization under their own, or detach their own from its parent, and so widen their scope.
-- A rename or a new organization could also tell them, through the unique names, which names exist outside their
-- scope. Otherwise the same.
create or replace function trg_grants_guard()
returns trigger language plpgsql set search_path = party, public as $$
declare
    roles text := nullif(current_setting('cairn.roles', true), '');
    checked boolean;
    team uuid;
begin
    checked := roles is not null and not (roles::jsonb ? 'admin') and rights.scope_checked();
    -- Nested: a row of party.team_member has no `kind`.
    if tg_table_name = 'party' and checked then
        if (tg_op <> 'DELETE' and new.kind = 'organization') or (tg_op <> 'INSERT' and old.kind = 'organization') then
            raise exception 'only an administrator can create, change or delete an organization while access by '
                            'organization is checked' using errcode = 'CMD03';
        end if;
    end if;
    if tg_table_name = 'party' and tg_op = 'DELETE' then
        if (old.kind = 'organization' and rights.organization_granted(old.id))
           or (old.kind <> 'organization' and rights.party_has_grants(old.id)) then
            raise exception 'this organization, team or person has access grants: remove them first'
                using errcode = 'CMD01';
        end if;
        return old;
    end if;
    if not checked then
        return coalesce(new, old);
    end if;
    if tg_table_name = 'party' then
        if new.kind = 'person'
           and ((tg_op = 'INSERT' and new.keycloak_subject is not null)
                or (tg_op = 'UPDATE' and new.keycloak_subject is distinct from old.keycloak_subject)
                or (tg_op = 'UPDATE' and new.keycloak_subject is not null and new.active and not old.active)) then
            raise exception 'only an administrator can change the sign-in subject of a person while access by '
                            'organization is checked' using errcode = 'CMD03';
        end if;
        if tg_op = 'UPDATE' and new.kind = 'team' and new.active and not old.active
           and rights.party_has_grants(new.id) then
            raise exception 'only an administrator can make a team with access grants active again'
                using errcode = 'CMD03';
        end if;
        return new;
    end if;
    -- party.team_member: who is in a team. Changing the role of a member changes no scope.
    if tg_op = 'UPDATE' then
        return new;
    elsif tg_op = 'INSERT' then
        team := new.team_id;
    else
        team := old.team_id;
    end if;
    if rights.party_has_grants(team) then
        raise exception 'only an administrator can change the members of a team with access grants'
            using errcode = 'CMD03';
    end if;
    return coalesce(new, old);
end $$;
