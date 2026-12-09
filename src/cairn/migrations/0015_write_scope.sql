-- Tenancy, step 2 (ADR 0017): write access per organization, with grants and overseers.
--
-- A grant gives a person, a team, or a machine client (its Keycloak subject) a level on an organization and its whole
-- subtree: `read`, `write` or `overseer`. `overseer` gives the same access as `write`, but it has a name, so the web UI
-- can show "Overseer of: A, B, C". Grants say *where*; the rights per class (migration 0011) say *what*: a write needs
-- both. Grants are data in the schema `rights` (owned by the cmdb module), with their history, and only an
-- administrator changes them.
--
-- - The caller: the API gives `cmdb.begin_change()` the roles and the Keycloak subject (`sub`) of the token, as before.
--   It now also resolves the caller's write scope, once, in the same set-up statement (`rights.set_caller`): the
--   person with that subject (`party.party.keycloak_subject`), the active teams they are in, and the grants made to
--   the subject itself (machine clients). The scope is kept in transaction settings, so a pooled connection forgets it
--   at commit or rollback: `cairn.write_orgs` and `cairn.read_orgs` (an array of organization ids, or `*` for every
--   organization) and `cairn.write_grants` (the organizations of the write grants, for the default owner; a grant
--   under another of them does not count).
-- - Every organization: the `admin` role, or the check switched off (`rights.tenancy_setting`, off after this
--   migration, so an upgrade locks nobody out: an administrator writes the grants first, then switches it on).
-- - Trusted callers (no roles set: sign-in off, the worker, migrations, the demo loader) are not checked, as for the
--   rights per class.
-- - Read scope: the organizations of every grant (any level) and the organizations marked `shared_read`. Here it only
--   serves links; read isolation is step 3.
-- - Checks (SQLSTATE CMD03, the API answers 403): creating, changing, deleting or restoring a CI needs write access to
--   its organization; moving a CI needs it on the old and on the new organization. A relationship needs write access
--   to the organization of one end and read access to the other; a change of its ends needs that for the old and the
--   new ends. The CSV import reports rows outside the scope as row errors.
-- - The owner of a new CI given without one: for a caller with a scope, their only write grant; with several, the
--   caller must choose (CMD01, 422); with none, CMD03. The default organization of migration 0014 stays for callers
--   who may write everywhere.
-- - The scope comes from party data (the Keycloak subject of a person, the members of a team), which the `importer`
--   role may change: while the check is on, a change of it that can widen a scope needs `admin` (section 7). A party
--   that holds a grant, or an organization with one, cannot be deleted.
--
-- Replaces cmdb.begin_change of migration 0011 (same signature), cmdb.trg_ci_owner and cmdb.import_cis of migration
-- 0014 (same signatures), and cmdb.import_relationships of migration 0011 (same signature).
--
-- Undo: drop trigger cmdb.ci_1_scope, cmdb.ci_rel_0_scope; drop the tables rights.org_grant, rights.org_grant_history,
--       rights.tenancy_setting, rights.tenancy_setting_history and the functions of section 2 to 4; drop view
--       party.grantee_info; drop trigger party.party_0_rights_grants, party.team_member_0_rights_grants; drop
--       function party.trg_grants_guard(), party.parties_of_subject(text), party.check_grantee(uuid); create
--       cmdb.begin_change and cmdb.import_relationships of migration 0011 and cmdb.trg_ci_owner and cmdb.import_cis of
--       migration 0014 again. The grants and their history are lost.

-- 1. Published by the party module -----------------------------------------------------------------------------------

set local search_path = party, public;

-- People and teams as other modules may read them, to name who has a grant (ADR 0003). Part of the public interface
-- of the party module: its columns only grow. Names are personal data: never put them in logs or error messages.
create view grantee_info as
select p.id, p.kind, p.name, p.active, p.parent_id
from party p
where p.kind in ('person', 'team');
comment on view grantee_info is
    'Published interface of the party module: people and teams, for other modules (grants of the rights)';

-- The parties a signed-in user acts as: the active person whose Keycloak subject is p_subject, and the active teams
-- that person is in. Nothing for an unknown subject. Published for other modules.
create function parties_of_subject(p_subject text)
returns setof uuid language sql stable set search_path = party, public as $$
    with me as (
        select p.id from party p
        where p_subject is not null and p.keycloak_subject = p_subject and p.kind = 'person' and p.active)
    select id from me
    union
    select m.team_id
    from team_member m
    join me on me.id = m.person_id
    join party t on t.id = m.team_id and t.active
$$;

-- Check that a grant may be given to p_party: an active person or team. Raises CMD01 otherwise (published for other
-- modules). The message names no one: names are personal data.
create function check_grantee(p_party uuid)
returns void language plpgsql stable set search_path = party, public as $$
declare
    ref_kind text;
    ref_active boolean;
begin
    select p.kind, p.active into ref_kind, ref_active from party p where p.id = p_party;
    if ref_kind is null then
        raise exception 'unknown person or team' using errcode = 'CMD01';
    elsif ref_kind not in ('person', 'team') then
        raise exception 'access is given to a person or a team, not to an organization' using errcode = 'CMD01';
    elsif not ref_active then
        raise exception 'the person or team is inactive' using errcode = 'CMD01';
    end if;
end $$;

-- 2. Grants, the switch, and their history ---------------------------------------------------------------------------

set local search_path = rights, cmdb, public;

-- A grant: a level on an organization and its whole subtree, for a person or a team (`party_id`), or for a machine
-- client (`subject`, its Keycloak subject). No foreign key to the party module (ADR 0003): a trigger checks the
-- references through what the party module publishes.
create table org_grant (
    id          uuid primary key default uuidv7(),
    party_id    uuid,
    subject     text check (btrim(subject) <> '' and char_length(subject) <= 200),
    org_id      uuid not null,
    level       text not null check (level in ('read', 'write', 'overseer')),
    row_version int not null default 1,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    constraint org_grant_one_grantee check (num_nonnulls(party_id, subject) = 1)
);
comment on table org_grant is
    'Access by organization (ADR 0017): a level on an organization and its subtree, for a person, a team or a machine';
comment on column org_grant.party_id is 'A person or a team (party.grantee_info); no foreign key across modules';
comment on column org_grant.subject is 'A machine client (service account): the Keycloak subject of its tokens';
comment on column org_grant.org_id is 'An organization (party.organization_info); no foreign key across modules';
comment on column org_grant.level is
    'read; write; overseer (the same access as write, shown as "Overseer of" in the web UI)';
create unique index org_grant_party on org_grant (party_id, org_id) where party_id is not null;
create unique index org_grant_subject on org_grant (subject, org_id) where subject is not null;
create index org_grant_org on org_grant (org_id);

-- One row: is the write scope checked? Off after this migration, so an upgrade locks nobody out.
create table tenancy_setting (
    singleton           boolean primary key default true check (singleton),
    write_scope_checked boolean not null default false
);
comment on table tenancy_setting is
    'Settings of access by organization (one row): checked or not. Off: every signed-in writer writes everywhere';
insert into tenancy_setting (write_scope_checked) values (false);

-- Every change of a grant, with its change set (who, when, why). Append-only.
create table org_grant_history (
    id            bigint generated always as identity primary key,
    change_set_id bigint not null references change_set,
    at            timestamptz not null default clock_timestamp(),
    grant_id      uuid not null,
    party_id      uuid,
    subject       text,
    org_id        uuid not null,
    old_level     text,  -- null: a new grant
    new_level     text   -- null: the grant was removed
);
create index org_grant_history_at on org_grant_history (at desc, id desc);

-- Every change of the switch, with its change set.
create table tenancy_setting_history (
    id            bigint generated always as identity primary key,
    change_set_id bigint not null references change_set,
    at            timestamptz not null default clock_timestamp(),
    write_scope_checked boolean not null
);
create index tenancy_setting_history_at on tenancy_setting_history (at desc, id desc);

-- Published by the cmdb module for the party module (ADR 0003): their signatures only grow. The party module calls
-- them to guard the data the scope comes from (section 7).

-- Does a person or a team hold a grant?
create function party_has_grants(p_party uuid)
returns boolean language sql stable set search_path = rights, cmdb, public as $$
    select exists (select 1 from org_grant g where g.party_id = p_party)
$$;

-- Is a grant given on this organization?
create function organization_granted(p_org uuid)
returns boolean language sql stable set search_path = rights, cmdb, public as $$
    select exists (select 1 from org_grant g where g.org_id = p_org)
$$;

-- Only an administrator changes grants and the switch (CMD03); with no roles set (sign-in off, trusted callers)
-- nothing is checked.
create function trg_tenancy_admin()
returns trigger language plpgsql set search_path = rights, cmdb, public as $$
declare
    roles text[] := current_roles();
begin
    if roles is not null and not 'admin' = any (roles) then
        raise exception 'only an administrator can change access by organization' using errcode = 'CMD03';
    end if;
    return coalesce(new, old);
end $$;

-- Check a grant before it is written: the grantee is an active person or team (or a machine subject), the organization
-- an active organization. A grant never moves to another grantee or organization: remove it and add a new one. A real
-- change gets the next row_version.
create function trg_org_grant_validate()
returns trigger language plpgsql set search_path = rights, cmdb, public as $$
declare
    org_active boolean;
begin
    if tg_op = 'UPDATE' then
        if (new.party_id, new.subject, new.org_id) is distinct from (old.party_id, old.subject, old.org_id) then
            raise exception 'a grant cannot move: remove it and add a new one' using errcode = 'CMD01';
        end if;
        if new.level is distinct from old.level then
            new.row_version := old.row_version + 1;
            new.updated_at := now();
        end if;
        return new;
    end if;
    new.subject := btrim(new.subject);
    if new.party_id is not null then
        perform party.check_grantee(new.party_id);
    end if;
    select o.active into org_active from party.organization_info o where o.id = new.org_id;
    if org_active is null then
        raise exception 'unknown organization' using errcode = 'CMD01';
    elsif not org_active then
        raise exception 'the organization is inactive' using errcode = 'CMD01';
    end if;
    return new;
end $$;

-- Write the change to org_grant_history with the change set of the transaction (cmdb.current_change_set raises CMD01
-- when there is none). An update that keeps the level writes nothing.
create function trg_org_grant_history()
returns trigger language plpgsql set search_path = rights, cmdb, public as $$
declare
    cs bigint := current_change_set();
begin
    if tg_op = 'INSERT' then
        insert into org_grant_history (change_set_id, grant_id, party_id, subject, org_id, old_level, new_level)
        values (cs, new.id, new.party_id, new.subject, new.org_id, null, new.level);
    elsif tg_op = 'UPDATE' then
        if new.level is distinct from old.level then
            insert into org_grant_history (change_set_id, grant_id, party_id, subject, org_id, old_level, new_level)
            values (cs, new.id, new.party_id, new.subject, new.org_id, old.level, new.level);
        end if;
    else
        insert into org_grant_history (change_set_id, grant_id, party_id, subject, org_id, old_level, new_level)
        values (cs, old.id, old.party_id, old.subject, old.org_id, old.level, null);
    end if;
    return null;
end $$;

create function trg_tenancy_setting_history()
returns trigger language plpgsql set search_path = rights, cmdb, public as $$
begin
    if new.write_scope_checked is distinct from old.write_scope_checked then
        insert into tenancy_setting_history (change_set_id, write_scope_checked)
        values (current_change_set(), new.write_scope_checked);
    end if;
    return null;
end $$;

-- Triggers of one event run in name order: the administrator check, then the rules.
create trigger org_grant_0_admin before insert or update or delete on org_grant
    for each row execute function trg_tenancy_admin();
create trigger org_grant_1_validate before insert or update on org_grant
    for each row execute function trg_org_grant_validate();
create trigger org_grant_history after insert or update or delete on org_grant
    for each row execute function trg_org_grant_history();
create trigger tenancy_setting_0_admin before update or delete on tenancy_setting
    for each row execute function trg_tenancy_admin();
create trigger tenancy_setting_history after update on tenancy_setting
    for each row execute function trg_tenancy_setting_history();

-- 3. The caller's scope ----------------------------------------------------------------------------------------------

-- Is the write scope checked (the switch)?
create function scope_checked()
returns boolean language sql stable set search_path = rights, cmdb, public as $$
    select coalesce((select s.write_scope_checked from tenancy_setting s), false)
$$;

-- Every organization the grants of a signed-in caller cover: the organizations of the grants of their person, of
-- their teams and of the subject itself (a machine client), each with its subtree. One row per covered organization
-- and grant: `level` is the level of the grant, `grant_org_id` its organization.
create function covered_by_grants(p_subject text)
returns table (org_id uuid, level text, grant_org_id uuid)
language sql stable set search_path = rights, cmdb, public as $$
    select s.id, g.level, g.org_id
    from org_grant g
    cross join lateral party.organization_subtree(g.org_id) as s(id)
    where p_subject is not null
      and (g.subject = p_subject or g.party_id in (select party.parties_of_subject(p_subject)))
$$;

-- The organizations of p_orgs that no other organization of p_orgs is above: a write grant on Shop adds nothing to one
-- on Retail, its parent. Used to find the caller's only write grant (the owner of a new CI).
create function top_organizations(p_orgs uuid[])
returns uuid[] language sql stable set search_path = rights, cmdb, public as $$
    select coalesce(array_agg(g.id order by g.id), '{}')
    from (select distinct u.id from unnest(p_orgs) as u(id)) g
    where not exists (select 1
                      from unnest(p_orgs) as h(id)
                      cross join lateral party.organization_subtree(h.id) as s(id)
                      where h.id <> g.id and s.id = g.id)
$$;

-- Tell this transaction who the caller is: their roles (as rights.set_roles) and their scope, resolved once from the
-- grants. Called by cmdb.begin_change, and by the API before a CSV check that writes nothing. With null roles (a
-- trusted caller) nothing is set: nothing is checked.
create function set_caller(p_roles text[], p_subject text)
returns void language plpgsql set search_path = rights, cmdb, public as $$
declare
    write_orgs uuid[];
    read_orgs uuid[];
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
    into write_orgs, read_orgs, grant_orgs
    from covered_by_grants(p_subject) c
    left join party.organization_info o on o.id = c.grant_org_id;
    read_orgs := read_orgs || array(select o.id from party.organization_info o where o.shared_read);
    grant_orgs := top_organizations(grant_orgs);
    perform set_config('cairn.write_orgs', write_orgs::text, true);
    perform set_config('cairn.read_orgs', read_orgs::text, true);
    perform set_config('cairn.write_grants', grant_orgs::text, true);
end $$;

-- May the caller of this transaction write CIs of organization p_org (p_kind 'write'), or read them ('read')? Always
-- true for a trusted caller (no roles set) and for a caller with every organization (`*`). Roles set without a scope
-- (rights.set_roles alone): only when the switch is off.
create function may_org(p_org uuid, p_kind text)
returns boolean language plpgsql stable set search_path = rights, cmdb, public as $$
declare
    orgs text := nullif(current_setting(case p_kind when 'write' then 'cairn.write_orgs' else 'cairn.read_orgs' end,
                                        true), '');
begin
    if current_roles() is null or orgs = '*' then
        return true;
    end if;
    if orgs is null then
        return not scope_checked();
    end if;
    return p_org = any (orgs::uuid[]);
end $$;

create function may_write_org(p_org uuid)
returns boolean language sql stable set search_path = rights, cmdb, public as $$
    select may_org(p_org, 'write')
$$;

create function may_read_org(p_org uuid)
returns boolean language sql stable set search_path = rights, cmdb, public as $$
    select may_org(p_org, 'read')
$$;

-- May the caller write in every organization (a trusted caller, an administrator, or the switch off)?
create function scope_all()
returns boolean language plpgsql stable set search_path = rights, cmdb, public as $$
declare
    orgs text := nullif(current_setting('cairn.write_orgs', true), '');
begin
    return current_roles() is null or orgs = '*' or (orgs is null and not scope_checked());
end $$;

-- The organizations of the caller's write and overseer grants (active ones, without those another of them covers).
-- Empty when nothing was resolved.
create function caller_write_grants()
returns uuid[] language sql stable set search_path = rights, cmdb, public as $$
    select coalesce(nullif(current_setting('cairn.write_grants', true), '')::uuid[], '{}'::uuid[])
$$;

-- The owner of a new CI given without one: null for a caller who may write everywhere (the default organization of
-- migration 0014 then applies); the organization of the caller's only write grant; otherwise an error: CMD01 (422)
-- with several, the caller must choose; CMD03 (403) with none.
create function caller_default_organization()
returns uuid language plpgsql stable set search_path = rights, cmdb, public as $$
declare
    grants uuid[];
begin
    if scope_all() then
        return null;
    end if;
    grants := caller_write_grants();
    if cardinality(grants) = 1 then
        return grants[1];
    elsif cardinality(grants) = 0 then
        raise exception 'you have no write access to any organization' using errcode = 'CMD03';
    end if;
    raise exception 'you have write access to several organizations: choose the organization of the new item'
        using errcode = 'CMD01';
end $$;

-- What the caller may do per organization, for the web UI (GET /me/organizations): whether the switch is on, whether
-- the caller writes everywhere, the owner a new CI gets without a choice (their only write grant), and every active
-- organization they may read or write, with the highest level that covers it (`overseer`, then `write`, then `read`;
-- `read` for a shared organization no grant covers), and whether a grant is on that organization itself. p_roles null
-- (sign-in off): everything.
create function my_organizations(p_roles text[], p_subject text)
returns jsonb language sql stable set search_path = rights, cmdb, public as $$
    with everything as (
        select p_roles is null or 'admin' = any (p_roles) or not scope_checked() as yes),
    covered as (
        select c.org_id, c.level, c.grant_org_id
        from covered_by_grants(p_subject) c
        where not (select yes from everything)),
    write_grants as (
        select unnest(top_organizations(array(
            select c.grant_org_id
            from covered c join party.organization_info o on o.id = c.grant_org_id and o.active
            where c.level in ('write', 'overseer')))) as id),
    levels as (
        select o.id, o.name, o.shared_read,
               case when (select yes from everything) then 'write'
                    else coalesce((select c.level from covered c where c.org_id = o.id
                                   order by case c.level when 'overseer' then 1 when 'write' then 2 else 3 end
                                   limit 1),
                                  case when o.shared_read then 'read' end) end as level,
               exists (select 1 from covered c where c.grant_org_id = o.id) as granted
        from party.organization_info o
        where o.active)
    select jsonb_build_object(
        'checked', scope_checked(),
        'all', (select yes from everything),
        'default_organization_id', case when (select count(*) from write_grants) = 1
                                        then (select id from write_grants) end,
        'organizations', (select coalesce(jsonb_agg(jsonb_build_object(
                              'id', l.id, 'name', l.name, 'level', l.level, 'granted', l.granted,
                              'shared_read', l.shared_read) order by lower(l.name), l.id), '[]'::jsonb)
                          from levels l where l.level is not null))
$$;

-- Turn the check of the write scope on or off (administrators only, CMD03, also when nothing changes). Needs a change
-- set. Returns the setting.
create function set_write_scope_checked(p_checked boolean)
returns jsonb language plpgsql set search_path = rights, cmdb, public as $$
declare
    roles text[] := current_roles();
begin
    if roles is not null and not 'admin' = any (roles) then
        raise exception 'only an administrator can change access by organization' using errcode = 'CMD03';
    end if;
    update tenancy_setting set write_scope_checked = p_checked
    where write_scope_checked is distinct from p_checked;
    return (select jsonb_build_object('checked', s.write_scope_checked) from tenancy_setting s);
end $$;

-- The latest changes of grants and of the switch, newest first, with who made them. Grantees and organizations are
-- named through what the party module publishes; a grantee or organization that no longer exists has no name.
create function access_history(p_limit int)
returns jsonb language sql stable set search_path = rights, cmdb, public as $$
    with changes as (
        (select h.id, h.at, 'grant' as kind, h.change_set_id, h.party_id, h.subject, h.org_id, h.old_level,
                h.new_level, null::boolean as checked
         from org_grant_history h order by h.at desc, h.id desc limit p_limit)
        union all
        (select h.id, h.at, 'switch', h.change_set_id, null, null, null, null, null, h.write_scope_checked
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

-- 4. The checks ------------------------------------------------------------------------------------------------------

-- Writes to CIs need write access to their organization: the new one for a new CI, the old one for any change, delete
-- or restore, and both for a move. Runs after ci_1_owner (name order), which gave a new CI its owner. Messages name no
-- organization: from step 3 on, the caller may not see it.
create function trg_ci_scope()
returns trigger language plpgsql set search_path = rights, cmdb, public as $$
begin
    if current_roles() is null then
        return coalesce(new, old);
    end if;
    if tg_op = 'INSERT' then
        if not may_write_org(new.org_id) then
            raise exception 'you have no write access to the organization of the new item' using errcode = 'CMD03';
        end if;
        return new;
    end if;
    if not may_write_org(old.org_id) then
        raise exception 'you have no write access to the organization of this item' using errcode = 'CMD03';
    end if;
    if tg_op = 'UPDATE' and new.org_id is distinct from old.org_id and not may_write_org(new.org_id) then
        raise exception 'you have no write access to the organization you chose' using errcode = 'CMD03';
    end if;
    return coalesce(new, old);
end $$;
-- After ci_0_rights and ci_1_owner, before ci_1_validate (name order).
create trigger ci_1_scope before insert or update or delete on cmdb.ci
    for each row execute function trg_ci_scope();

-- May the caller link the CIs p_source and p_target: write access to the organization of one and read access to the
-- other? A missing CI is reported by ci_rel_validate (CMD01).
create function may_link_orgs(p_source_org uuid, p_target_org uuid)
returns boolean language sql stable set search_path = rights, cmdb, public as $$
    select (may_write_org(p_source_org) and may_read_org(p_target_org))
        or (may_write_org(p_target_org) and may_read_org(p_source_org))
$$;

create function check_link_scope(p_source uuid, p_target uuid)
returns void language plpgsql stable set search_path = rights, cmdb, public as $$
declare
    src uuid := (select org_id from ci where id = p_source);
    tgt uuid := (select org_id from ci where id = p_target);
begin
    if src is not null and tgt is not null and not may_link_orgs(src, tgt) then
        raise exception 'linking these items needs write access to the organization of one of them and read access '
                        'to the other' using errcode = 'CMD03';
    end if;
end $$;

-- Writes to relationships, as trg_ci_rel_rights of migration 0011: the old ends for a change or a delete, the new
-- ends for a new relationship or new ends. Writes made by another trigger (the cascade of a CI delete) are not checked
-- again.
create function trg_ci_rel_scope()
returns trigger language plpgsql set search_path = rights, cmdb, public as $$
begin
    if pg_trigger_depth() > 1 or current_roles() is null then
        return coalesce(new, old);
    end if;
    if tg_op in ('UPDATE', 'DELETE') then
        perform check_link_scope(old.source_ci_id, old.target_ci_id);
    end if;
    if tg_op = 'INSERT' or (tg_op = 'UPDATE' and (new.source_ci_id, new.target_ci_id)
                                              is distinct from (old.source_ci_id, old.target_ci_id)) then
        perform check_link_scope(new.source_ci_id, new.target_ci_id);
    end if;
    return coalesce(new, old);
end $$;
-- After ci_rel_0_rights, before ci_rel_symmetric and ci_rel_validate (name order).
create trigger ci_rel_0_scope before insert or update or delete on cmdb.ci_rel
    for each row execute function trg_ci_rel_scope();

-- 5. The change set resolves the scope -------------------------------------------------------------------------------

-- Replaces cmdb.begin_change of migration 0011: with p_roles (sign-in on), the caller's scope is resolved from
-- p_actor_subject too (rights.set_caller). Otherwise the same.
create or replace function cmdb.begin_change(p_actor text, p_reason text default null, p_request uuid default null,
                                             p_ticket text default null, p_origin text default 'api',
                                             p_actor_subject text default null, p_roles text[] default null)
returns bigint language plpgsql set search_path = cmdb, public as $$
declare
    cs bigint;
begin
    insert into change_set (actor, reason, request_id, ticket_ref, origin, actor_subject)
    values (p_actor, p_reason, p_request, p_ticket, p_origin, p_actor_subject) returning id into cs;
    perform set_config('cmdb.change_set_id', cs::text, true);
    if p_roles is not null then
        perform rights.set_caller(p_roles, p_actor_subject);
    end if;
    return cs;
end $$;

-- Replaces cmdb.trg_ci_owner of migration 0014: a new CI without an owner gets the caller's only write grant
-- (rights.caller_default_organization), and the default organization only for callers who may write everywhere.
-- Otherwise the same.
create or replace function cmdb.trg_ci_owner()
returns trigger language plpgsql set search_path = cmdb, public as $$
begin
    if new.org_id is null then
        if tg_op = 'UPDATE' then
            raise exception 'a configuration item must belong to an organization' using errcode = 'CMD01';
        end if;
        new.org_id := coalesce(rights.caller_default_organization(), party.default_organization());
    end if;
    if tg_op = 'INSERT' or new.org_id is distinct from old.org_id
       or (old.deleted_at is not null and new.deleted_at is null) then
        perform party.check_owner(new.org_id);
    end if;
    return new;
end $$;

-- 6. CSV import checks the scope -------------------------------------------------------------------------------------

-- Replaces cmdb.import_cis of migration 0014: for a caller with a scope, a new item without an organization gets the
-- caller's only write grant, and a row is an error when the caller has no write access to the organization of the
-- item (the old one and the new one for a move), or must choose the organization of a new item. Otherwise the same.
create or replace function cmdb.import_cis(p_rows jsonb, p_apply boolean, p_decimal_comma boolean)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    failed boolean;
    grants uuid[];
begin
    create temp table imp (
        line int primary key, class_code text, class_id smallint, name text, lifecycle text, cells jsonb,
        attrs jsonb not null default '{}', ci_id uuid, old_attrs jsonb, old_lifecycle text, action text,
        messages text[] not null default '{}', org_text text, org_id uuid, old_org_id uuid
    ) on commit drop;

    insert into imp (line, class_code, class_id, name, lifecycle, cells, org_text, messages)
    select (r ->> 'line')::int, btrim(r ->> 'class'), k.id, btrim(r ->> 'name'), nullif(btrim(r ->> 'lifecycle'), ''),
           coalesce(r -> 'attrs', '{}'), nullif(btrim(r ->> 'organization'), ''),
           case when r ->> 'error' is not null then array[r ->> 'error'] else '{}' end
           || case when coalesce(btrim(r ->> 'class'), '') = '' then array['the class is empty']
                   when k.id is null then array[format('unknown class "%s"', btrim(r ->> 'class'))]
                   when k.is_abstract then array[format('class "%s" groups other classes and cannot hold items',
                                                        k.code)]
                   else '{}' end
           || case when coalesce(btrim(r ->> 'name'), '') = '' then array['the name is empty'] else '{}' end
           || case when nullif(btrim(r ->> 'lifecycle'), '') is not null
                        and not exists (select 1 from lifecycle_state s where s.code = btrim(r ->> 'lifecycle'))
                   then array[format('unknown lifecycle "%s"', btrim(r ->> 'lifecycle'))] else '{}' end
    from jsonb_array_elements(p_rows) r
    left join ci_class k on k.code = btrim(r ->> 'class');
    analyze imp;  -- temp tables are never analyzed on their own: give the planner row counts

    perform import_cis_organization();
    perform import_cis_check(p_decimal_comma);
    update imp i set old_org_id = c.org_id from ci c where c.id = i.ci_id;

    -- A new item without an organization, for a caller with a scope: their only write grant.
    if not rights.scope_all() then
        grants := rights.caller_write_grants();
        if cardinality(grants) = 1 then
            update imp set org_id = grants[1] where ci_id is null and org_id is null and org_text is null;
        end if;
    end if;

    update imp set action = case
        when cardinality(messages) > 0 then 'error'
        when ci_id is null then 'create'
        when old_attrs || attrs <> old_attrs or coalesce(lifecycle, old_lifecycle) <> old_lifecycle
             or coalesce(org_id, old_org_id) <> old_org_id then 'update'
        else 'unchanged' end;

    -- Rights, once per class (few classes, many rows): importing the class, then creating or changing its items.
    update imp i set action = 'error',
        messages = i.messages || format('your roles do not allow %s items of class %s',
                                        case when not k.may_import then 'importing'
                                             when i.action = 'create' then 'creating' else 'changing' end, k.label)
    from (select id, label, rights.may(id, 'import') as may_import, rights.may(id, 'create') as may_create,
                 rights.may(id, 'update') as may_update
          from ci_class where id in (select class_id from imp)) k
    where i.class_id = k.id
      and (not k.may_import
           or (i.action = 'create' and not k.may_create)
           or (i.action = 'update' and not k.may_update));

    -- Write scope (ADR 0017): the organization of the item, old and new.
    if not rights.scope_all() then
        update imp set action = 'error', messages = messages || case
            when action = 'create' and org_id is null and cardinality(grants) = 0
                then 'you have no write access to any organization'
            when action = 'create' and org_id is null
                then 'you have write access to several organizations: choose the organization of the new item '
                     '(column organization)'
            when action = 'update' and not rights.may_write_org(old_org_id)
                then 'you have no write access to the organization of this item'
            else format('you have no write access to organization "%s"', org_text) end
        where (action = 'create' and (org_id is null or not rights.may_write_org(org_id)))
           or (action = 'update' and (not rights.may_write_org(old_org_id)
                                      or (org_id is not null and not rights.may_write_org(org_id))));
    end if;

    failed := exists (select 1 from imp where action = 'error');
    if p_apply and not failed then
        with made as (
            insert into ci (class_id, name, lifecycle, attrs, org_id)
            select class_id, name, coalesce(lifecycle, 'planned'), attrs, org_id from imp where action = 'create'
            order by line
            returning id, class_id, name)
        update imp i set ci_id = m.id from made m
        where i.action = 'create' and i.class_id = m.class_id and i.name = m.name;

        update ci c set attrs = c.attrs || i.attrs, lifecycle = coalesce(i.lifecycle, c.lifecycle),
                        org_id = coalesce(i.org_id, c.org_id)
        from imp i where i.action = 'update' and c.id = i.ci_id;
    end if;

    return (select jsonb_build_object(
        'applied', p_apply and not failed,
        'total', count(*),
        'created', count(*) filter (where action = 'create'),
        'updated', count(*) filter (where action = 'update'),
        'unchanged', count(*) filter (where action = 'unchanged'),
        'errors', count(*) filter (where action = 'error'),
        'rows', coalesce(jsonb_agg(jsonb_build_object(
            'line', line, 'action', action, 'id', ci_id,
            'item', concat_ws(' ', class_code, name), 'messages', to_jsonb(messages)) order by line), '[]'::jsonb))
    from imp);
end $$;

-- Replaces cmdb.import_relationships of migration 0011: a new relationship is also an error when the caller has no
-- write access to the organization of one end with read access to the other. Otherwise the same.
create or replace function cmdb.import_relationships(p_rows jsonb, p_apply boolean)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    failed boolean;
begin
    create temp table imp_rel (
        line int primary key, source_class text, source_name text, rel_code text, target_class text,
        target_name text, rel_type_id smallint, is_symmetric boolean, source_id uuid, target_id uuid, rel_id uuid,
        action text, messages text[] not null default '{}'
    ) on commit drop;

    insert into imp_rel (line, source_class, source_name, rel_code, target_class, target_name, rel_type_id,
                         is_symmetric, messages)
    select (r ->> 'line')::int, btrim(r ->> 'source_class'), btrim(r ->> 'source_name'), btrim(r ->> 'rel_type'),
           btrim(r ->> 'target_class'), btrim(r ->> 'target_name'), t.id, t.is_symmetric,
           case when r ->> 'error' is not null then array[r ->> 'error'] else '{}' end
           || case when t.id is null then array[format('unknown relationship type "%s"', btrim(r ->> 'rel_type'))]
                   else '{}' end
    from jsonb_array_elements(p_rows) r
    left join rel_type t on t.code = btrim(r ->> 'rel_type');

    perform import_relationships_check();

    update imp_rel set action = case when cardinality(messages) > 0 then 'error'
                                     when rel_id is not null then 'unchanged' else 'create' end;

    -- Rights, once per class: importing, then linking, the class of either end.
    with may_class as (
        select id, label, rights.may(id, 'import') as may_import, rights.may(id, 'link') as may_link
        from ci_class
        where id in (select c.class_id from ci c
                     where c.id in (select source_id from imp_rel union select target_id from imp_rel)))
    update imp_rel i set action = 'error',
        messages = i.messages || format('your roles do not allow %s items of class %s and %s',
                                        case when not (sk.may_import or tk.may_import) then 'importing'
                                             else 'linking' end, sk.label, tk.label)
    from ci s join may_class sk on sk.id = s.class_id, ci t join may_class tk on tk.id = t.class_id
    where s.id = i.source_id and t.id = i.target_id and i.action <> 'error'
      and (not (sk.may_import or tk.may_import) or (i.action = 'create' and not (sk.may_link or tk.may_link)));

    -- Write scope (ADR 0017): write access to the organization of one end and read access to the other.
    if not rights.scope_all() then
        update imp_rel i set action = 'error',
            messages = i.messages || 'linking these items needs write access to the organization of one of them and '
                                     'read access to the other'::text
        from ci s, ci t
        where s.id = i.source_id and t.id = i.target_id and i.action = 'create'
          and not rights.may_link_orgs(s.org_id, t.org_id);
    end if;

    failed := exists (select 1 from imp_rel where action = 'error');
    if p_apply and not failed then
        with made as (
            insert into ci_rel (rel_type_id, source_ci_id, target_ci_id)
            select rel_type_id, source_id, target_id from imp_rel where action = 'create' order by line
            returning id, rel_type_id, source_ci_id, target_ci_id)
        update imp_rel i set rel_id = m.id from made m
        where i.action = 'create' and i.rel_type_id = m.rel_type_id and i.source_id = m.source_ci_id
          and i.target_id = m.target_ci_id;
    end if;

    return (select jsonb_build_object(
        'applied', p_apply and not failed,
        'total', count(*),
        'created', count(*) filter (where action = 'create'),
        'updated', 0,
        'unchanged', count(*) filter (where action = 'unchanged'),
        'errors', count(*) filter (where action = 'error'),
        'rows', coalesce(jsonb_agg(jsonb_build_object(
            'line', line, 'action', action, 'id', rel_id,
            'item', concat_ws(' ', source_name, coalesce(t.forward_label, rel_code), target_name),
            'messages', to_jsonb(messages)) order by line), '[]'::jsonb))
    from imp_rel left join rel_type t on t.id = imp_rel.rel_type_id);
end $$;

-- 7. The party module guards the data the scope comes from ----------------------------------------------------------

set local search_path = party, public;

-- The write scope comes from party data: the Keycloak subject of a person, and the members of a team. The `importer`
-- role may change parties (migration 0013), so while the check is on, a change that can widen someone's scope needs
-- the `admin` role (CMD03): giving a person a Keycloak subject or changing it, making a person with a subject active
-- again, and, for a team that holds a grant (rights.party_has_grants), adding or removing a member or making it
-- active again. With no roles set (sign-in off, trusted callers) or the check off, nothing is checked.
-- A person or a team that holds a grant, or an organization with a grant on it (rights.organization_granted), cannot
-- be deleted (CMD01), whatever the roles: remove the grants first. Deactivating it is allowed: an inactive person or
-- team has no scope (party.parties_of_subject). Messages name no one: names are personal data.
create function trg_grants_guard()
returns trigger language plpgsql set search_path = party, public as $$
declare
    roles text := nullif(current_setting('cairn.roles', true), '');
    checked boolean;
    team uuid;
begin
    if tg_table_name = 'party' and tg_op = 'DELETE' then
        if (old.kind = 'organization' and rights.organization_granted(old.id))
           or (old.kind <> 'organization' and rights.party_has_grants(old.id)) then
            raise exception 'this organization, team or person has access grants: remove them first'
                using errcode = 'CMD01';
        end if;
        return old;
    end if;
    checked := roles is not null and not (roles::jsonb ? 'admin') and rights.scope_checked();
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

-- After party_0_rights and team_member_0_rights, before the rules (name order).
create trigger party_0_rights_grants before insert or update or delete on party
    for each row execute function trg_grants_guard();
create trigger team_member_0_rights_grants before insert or update or delete on team_member
    for each row execute function trg_grants_guard();
