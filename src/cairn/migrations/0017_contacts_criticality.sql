-- Contacts with a role on a CI, and business criticality (roadmap 2.3, ADR 0015 and ADR 0018).
--
-- Business criticality (ADR 0018) is a real column of the CI supertable, `cmdb.ci.criticality`, on a fixed scale:
-- critical, high, medium, low (or none). Any CI may have one; the demo data gives it to business services and
-- applications. The effective criticality of a CI is the highest criticality among the CI itself and the CIs its
-- failure impacts (`cmdb.effective_criticality`): a server that runs a critical service is critical. The walk is the
-- impact walk of the full graph (`cmdb.impacted_by_set_full`, migration 0016), and only the CIs the caller may read
-- count (read isolation, ADR 0017): the answer never tells a unit about the services of another unit.
--
-- Contacts (ADR 0015) are rows of `party.ci_contact (ci_id, party_id, role)`, in the party module: a person or a team
-- has a role on a CI (owner, technical owner, business owner, support team, security contact). The roles are data:
-- `party.contact_role`, a list an administrator extends with an insert, like the classes of the metamodel; a role is
-- never deleted, it becomes inactive. A contact is removed with a soft delete (`deleted_at`); its history stays.
-- - No foreign key across modules: the party module has none to the cmdb module (tests/test_party.py checks it), as
--   `cmdb.ci.org_id` has none to the party module (ADR 0017). `ci_contact.ci_id` is checked by a trigger through
--   `cmdb.check_contact_change`, which the cmdb module publishes below (the CI exists and the caller may change it:
--   rights per class and write scope), and read through the view `cmdb.ci_info`. CIs are never deleted for real
--   (soft delete), so a contact never loses its CI.
-- - Rights: changing the contacts of a CI is changing the CI: the class right `update` (ADR 0013) and write access to
--   the organization of the CI (ADR 0017, step 2). Read-only roles are refused by the API first (ADR 0011).
-- - Read isolation (ADR 0017, step 3): a contact is visible when its CI and its person or team are. A person or a team
--   the caller cannot see is unknown, as an id that does not exist. So a team of the IT department can support an
--   application of a business unit when the users of that unit can see the team: put the team in an organization
--   marked `shared_read` (the demo's Linux and Database teams are in Demo Infrastructure).
-- - History: every version of a contact goes to `party.history` (entity `ci_contact`), written by `party.trg_history`
--   with the change set of the request, as for parties and memberships. The organizations of a version are the
--   owner of its CI and the organization of its person or team when it was written (`party.history.org_ids`).
--
-- Replaces party.trg_history of migration 0013 (altered in 0016) and party.history_orgs of migration 0016, and
-- cmdb.import_cis of migration 0015 (same signatures).
--
-- Undo: drop table party.ci_contact, party.contact_role; drop the functions party.trg_ci_contact_rights,
--       party.trg_ci_contact_validate, cmdb.check_contact_change, cmdb.effective_criticality,
--       cmdb.criticality_rank and the view cmdb.ci_info; delete from party.history where entity = 'ci_contact' and
--       put back its check constraint; create party.trg_history and party.history_orgs of migrations 0013 and 0016
--       and cmdb.import_cis of migration 0015 again; alter table cmdb.attr_def drop constraint
--       attr_def_code_not_criticality; alter table cmdb.ci drop column criticality. The contacts, their history and
--       the criticality of every CI are lost.

-- 1. Business criticality (cmdb module) -------------------------------------------------------------------------------

set local search_path = cmdb, public;

-- `criticality` is a fixed column of the CSV import, like `organization`: an attribute with that code could never be
-- imported, so it is refused. A database that already has one cannot take this migration: rename the attribute first.
do $$
begin
    if exists (select 1 from cmdb.attr_def where code = 'criticality') then
        raise exception 'an attribute has the code "criticality", now reserved for the business criticality of a '
                        'CI: rename it (cmdb.attr_def) and run the migration again';
    end if;
end $$;
alter table attr_def add constraint attr_def_code_not_criticality check (code <> 'criticality');

-- Nullable, no default: no row is rewritten, no trigger runs and no version is written for the existing CIs.
alter table ci add column criticality text
    constraint ci_criticality_level check (criticality in ('critical', 'high', 'medium', 'low'));
comment on column ci.criticality is
    'Business criticality (ADR 0018): critical, high, medium or low; null when not set';
create index ci_criticality on ci (criticality) where deleted_at is null and criticality is not null;

-- The order of the scale: 4 for critical down to 1 for low; null for no criticality. Published for other modules and
-- for the ranking of vulnerabilities (roadmap 5.3). No `set search_path`: it reads no table, and without it PostgreSQL
-- inlines it into the calling statement.
create function criticality_rank(p_level text)
returns int language sql immutable as $$
    select case p_level when 'critical' then 4 when 'high' then 3 when 'medium' then 2 when 'low' then 1 end
$$;

-- The effective criticality of a CI: the highest criticality among the CI itself and every CI its failure impacts
-- (the impact walk of migration 0004, on the full graph: cmdb.impacted_by_set_full of migration 0016). `source_id` is
-- the CI that gives it, null when it is the CI's own value; on a tie the CI's own value wins, then the nearest CI,
-- then the name. `criticality`, `source_id` and `depth` are null when neither the CI nor any impacted CI the caller
-- may read has a criticality. `hidden_impacted` counts the impacted CIs the caller may not read, as the `hidden` count
-- of the impact (they are not counted in the criticality). No row when the CI is deleted or the caller may not read it.
-- Runs with the rights of the caller: the walk crosses every organization, so an item of another organization in the
-- middle of a path does not cut it, but only the CIs the caller may read count (read isolation, ADR 0017). So the
-- value is masked: it may be lower than the true one for a caller who does not read every organization (for example
-- the staff of a provider with a scope), and `hidden_impacted` says so. Deleted and non-operational CIs neither carry
-- nor receive impact, as in the impact walk. Used by the CI page. The ranking of vulnerabilities (roadmap 5.3) uses it
-- for the users of a unit only; a ranking across organizations needs a trusted evaluation of the full graph (ADR 0018).
create function effective_criticality(p_ci uuid)
returns table (criticality text, source_id uuid, depth int, hidden_impacted int)
language sql stable set search_path = cmdb, public as $$
    with self as (
        select c.id, c.name, c.criticality from cmdb.ci c where c.id = p_ci and c.deleted_at is null),
    walk as materialized (
        select i.ci_id, i.depth from cmdb.impacted_by_set_full(array[p_ci], 50) i),
    shown as materialized (
        select c.id, c.name, c.criticality, w.depth from walk w join cmdb.ci c on c.id = w.ci_id),
    top as (
        select r.id, r.name, r.criticality, r.depth
        from (select s.id, s.name, s.criticality, 0 as depth from self s
              union all
              select v.id, v.name, v.criticality, v.depth from shown v) r
        where r.criticality is not null
        order by cmdb.criticality_rank(r.criticality) desc, r.depth, lower(r.name), r.id
        limit 1)
    select t.criticality, case when t.depth > 0 then t.id end, t.depth,
           ((select count(*) from walk) - (select count(*) from shown))::int
    from self
    left join top t on true
$$;

-- The CIs as other modules may read them (ADR 0003): the party module names the CIs of contacts with it. Part of the
-- public interface of the cmdb module, like `cairn.cmdb.api`: its columns only grow. It runs with the rights of the
-- caller, so read isolation applies through it.
create view ci_info with (security_invoker = true) as
select c.id, k.code as class, k.label as class_label, c.name, c.lifecycle, c.org_id, c.criticality, c.deleted_at
from ci c join ci_class k on k.id = c.class_id;
comment on view ci_info is
    'Published interface of the cmdb module: the CIs (class, name, owner, criticality), for other modules';
grant select on ci_info to cairn_scoped;

-- May the caller change the contacts of CI p_ci? Published for the party module (ADR 0003): changing the contacts of a
-- CI is changing the CI, so it needs the class right `update` (rights.check_right, CMD03) and write access to the
-- organization of the CI (CMD03), as an update of the CI. A CI the caller may not read is unknown (CMD01), as one that
-- does not exist; a deleted CI keeps its contacts as they were (CMD01). Messages name no item and no organization.
-- Runs with the rights of the caller, so read isolation applies.
-- The CI row is locked (FOR SHARE) until the end of the transaction: a concurrent delete, move to another
-- organization or change of class waits for it, and one that came first is seen (READ COMMITTED reads the row again
-- after the wait). So a contact is never added to a CI deleted at the same time. Not STABLE: a STABLE function may
-- not lock rows.
create function check_contact_change(p_ci uuid)
returns void language plpgsql set search_path = cmdb, public as $$
declare
    cls smallint;
    org uuid;
    gone timestamptz;
begin
    select c.class_id, c.org_id, c.deleted_at into cls, org, gone from ci c where c.id = p_ci for share;
    if cls is null then
        raise exception 'unknown configuration item' using errcode = 'CMD01';
    end if;
    perform rights.check_right(cls, 'update');
    if not rights.may_write_org(org) then
        raise exception 'you have no write access to the organization of this item' using errcode = 'CMD03';
    end if;
    if gone is not null then
        raise exception 'the item is deleted: its contacts cannot change' using errcode = 'CMD01';
    end if;
end $$;

-- Replaces cmdb.import_cis of migration 0015: a row may give the business criticality of the item (column
-- `criticality`: critical, high, medium or low, case ignored). An empty cell changes nothing. A row that only changes
-- the criticality is an update. Otherwise the same.
create or replace function cmdb.import_cis(p_rows jsonb, p_apply boolean, p_decimal_comma boolean)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    failed boolean;
    grants uuid[];
begin
    create temp table imp (
        line int primary key, class_code text, class_id smallint, name text, lifecycle text, cells jsonb,
        attrs jsonb not null default '{}', ci_id uuid, old_attrs jsonb, old_lifecycle text, action text,
        messages text[] not null default '{}', org_text text, org_id uuid, old_org_id uuid, criticality text,
        old_criticality text
    ) on commit drop;

    insert into imp (line, class_code, class_id, name, lifecycle, cells, org_text, criticality, messages)
    select (r ->> 'line')::int, btrim(r ->> 'class'), k.id, btrim(r ->> 'name'), nullif(btrim(r ->> 'lifecycle'), ''),
           coalesce(r -> 'attrs', '{}'), nullif(btrim(r ->> 'organization'), ''),
           nullif(lower(btrim(r ->> 'criticality')), ''),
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
           || case when nullif(btrim(r ->> 'criticality'), '') is not null
                        and criticality_rank(lower(btrim(r ->> 'criticality'))) is null
                   then array[format('criticality: "%s" is not one of: critical, high, medium, low',
                                     btrim(r ->> 'criticality'))] else '{}' end
    from jsonb_array_elements(p_rows) r
    left join ci_class k on k.code = btrim(r ->> 'class');
    analyze imp;  -- temp tables are never analyzed on their own: give the planner row counts

    perform import_cis_organization();
    perform import_cis_check(p_decimal_comma);
    update imp i set old_org_id = c.org_id, old_criticality = c.criticality from ci c where c.id = i.ci_id;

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
             or coalesce(org_id, old_org_id) <> old_org_id
             or coalesce(criticality, old_criticality) is distinct from old_criticality then 'update'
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
            insert into ci (class_id, name, lifecycle, attrs, org_id, criticality)
            select class_id, name, coalesce(lifecycle, 'planned'), attrs, org_id, criticality from imp
            where action = 'create'
            order by line
            returning id, class_id, name)
        update imp i set ci_id = m.id from made m
        where i.action = 'create' and i.class_id = m.class_id and i.name = m.name;

        update ci c set attrs = c.attrs || i.attrs, lifecycle = coalesce(i.lifecycle, c.lifecycle),
                        org_id = coalesce(i.org_id, c.org_id), criticality = coalesce(i.criticality, c.criticality)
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

-- 2. Contact roles and contacts (party module) ------------------------------------------------------------------------

set local search_path = party, public;

-- The roles a person or a team may have on a CI. Data: an administrator adds one with an insert, and retires one by
-- making it inactive (its contacts stay). `sort_order` orders the contacts of a CI.
create table contact_role (
    code       text primary key check (code ~ '^[a-z][a-z0-9_]*$'),
    label      text not null check (btrim(label) <> '' and char_length(label) <= 100),
    sort_order smallint not null default 100,
    active     boolean not null default true
);
comment on table contact_role is
    'Roles of contacts on CIs (owner, support team...). Data: add a role with an insert; never delete one, deactivate it';
insert into contact_role (code, label, sort_order) values
    ('owner', 'Owner', 10),
    ('business_owner', 'Business owner', 20),
    ('technical_owner', 'Technical owner', 30),
    ('support_team', 'Support team', 40),
    ('security_contact', 'Security contact', 50);

-- A person or a team with a role on a CI. A contact never moves to another CI or party: remove it and add a new one.
-- Removing sets `deleted_at`; its history stays.
create table ci_contact (
    id          uuid primary key default uuidv7(),
    ci_id       uuid not null,  -- a cmdb.ci_info; no foreign key across modules, checked by ci_contact_0_rights
    party_id    uuid not null references party,
    role        text not null references contact_role,
    row_version int not null default 1,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    deleted_at  timestamptz
);
comment on table ci_contact is
    'Contacts: a person or a team with a role on a CI (ADR 0015). Removed with a soft delete (deleted_at)';
create unique index ci_contact_uniq on ci_contact (ci_id, party_id, role) where deleted_at is null;
create index ci_contact_party on ci_contact (party_id, role) where deleted_at is null;
comment on column ci_contact.ci_id is
    'The CI (cmdb.ci_info). No foreign key across modules: checked by the trigger ci_contact_0_rights';

-- The versions of contacts, by CI (the contact history of a CI page).
create index history_ci_contact on history ((snapshot ->> 'ci_id')) where entity = 'ci_contact';

alter table history drop constraint history_entity_check;
alter table history add constraint history_entity_check check (entity in ('party', 'team_member', 'ci_contact'));

-- The CI exists and the caller may change it (cmdb.check_contact_change: class right `update` and write access to its
-- organization). With no roles set (sign-in off, trusted callers) only the CI must exist.
create function trg_ci_contact_rights()
returns trigger language plpgsql set search_path = party, public as $$
begin
    perform cmdb.check_contact_change(coalesce(new.ci_id, old.ci_id));
    return coalesce(new, old);
end $$;

-- Check a contact before it is written: it never moves to another CI or party and a removed one stays removed; the
-- role is an active role (when set or changed); the party is an active person or team the caller may see (a party
-- the caller cannot see is unknown, as one that does not exist). Messages name no one: names are personal data.
-- The party row is locked (FOR SHARE) until the end of the transaction, so a contact is never added to a person or
-- team made inactive at the same time.
create function trg_ci_contact_validate()
returns trigger language plpgsql set search_path = party, public as $$
declare
    ref_kind text;
    ref_active boolean;
begin
    if tg_op = 'UPDATE' then
        if (new.ci_id, new.party_id) is distinct from (old.ci_id, old.party_id) then
            raise exception 'a contact cannot move: remove it and add a new one' using errcode = 'CMD01';
        end if;
        if old.deleted_at is not null then
            raise exception 'this contact was removed: add it again' using errcode = 'CMD01';
        end if;
    end if;
    if tg_op = 'INSERT' or new.role is distinct from old.role then
        select r.active into ref_active from contact_role r where r.code = new.role;
        if ref_active is null then
            raise exception 'unknown contact role' using errcode = 'CMD01';
        elsif not ref_active then
            raise exception 'this contact role is no longer used' using errcode = 'CMD01';
        end if;
    end if;
    if tg_op = 'INSERT' then
        select p.kind, p.active into ref_kind, ref_active from party p where p.id = new.party_id for share;
        if ref_kind is null then
            raise exception 'unknown person or team' using errcode = 'CMD01';
        elsif ref_kind not in ('person', 'team') then
            raise exception 'a contact is a person or a team, not an organization' using errcode = 'CMD01';
        elsif not ref_active then
            raise exception 'the person or team is inactive' using errcode = 'CMD01';
        end if;
    end if;
    return new;
end $$;

-- Triggers of one event run in name order: rights, then rules, then the version (party.trg_version of migration 0013),
-- and after the write the history (party.trg_history, below).
create trigger ci_contact_0_rights before insert or update or delete on ci_contact
    for each row execute function trg_ci_contact_rights();
create trigger ci_contact_1_validate before insert or update on ci_contact
    for each row execute function trg_ci_contact_validate();
create trigger ci_contact_2_version before update on ci_contact
    for each row execute function trg_version();
create trigger ci_contact_history after insert or update or delete on ci_contact
    for each row execute function trg_history();

-- Replaces party.trg_history of migration 0013 (made SECURITY DEFINER by migration 0016): it also writes the versions
-- of contacts (entity `ci_contact`, about their person or team); removing a contact (setting deleted_at) is a `D`.
-- Otherwise the same.
create or replace function trg_history()
returns trigger language plpgsql security definer set search_path = party, public, pg_temp as $$
declare
    cs bigint := cmdb.current_change_set();
    ts timestamptz := clock_timestamp();
    entity text := case tg_table_name when 'party' then 'party' when 'team_member' then 'team_member'
                                      else 'ci_contact' end;
    snap jsonb;
begin
    if tg_op = 'UPDATE' and new.row_version = old.row_version then
        return null;
    end if;
    if tg_op <> 'INSERT' then
        update history h set valid_to = ts where h.entity_id = old.id and h.valid_to = 'infinity';
    end if;
    snap := to_jsonb(case when tg_op = 'DELETE' then old else new end);
    insert into history (entity, entity_id, parties, row_version, valid_from, valid_to, op, change_set_id, snapshot,
                         diff)
    values (entity, (snap ->> 'id')::uuid,
            case entity when 'party' then array[(snap ->> 'id')::uuid]
                        when 'team_member' then array[(snap ->> 'team_id')::uuid, (snap ->> 'person_id')::uuid]
                        else array[(snap ->> 'party_id')::uuid] end,
            case tg_op when 'DELETE' then old.row_version + 1 else new.row_version end,
            ts, case tg_op when 'DELETE' then ts else 'infinity' end,
            case when tg_op = 'UPDATE' and to_jsonb(old) ->> 'deleted_at' is null and snap ->> 'deleted_at' is not null
                 then 'D' else left(tg_op, 1) end,
            cs, snap,
            case tg_op when 'INSERT' then row_diff(null, to_jsonb(new))
                       when 'UPDATE' then row_diff(to_jsonb(old), to_jsonb(new))
                       else row_diff(to_jsonb(old), null) end);
    return null;
end $$;

-- Replaces party.history_orgs of migration 0016: a version of a contact belongs to the owner of its CI and to the
-- organization of its person or team when it was written (none for a person of no organization). Runs inside
-- party.trg_history (SECURITY DEFINER), so it sees every CI and party. Otherwise the same.
create or replace function history_orgs(p_entity text, p_snapshot jsonb)
returns uuid[] language sql stable set search_path = party, public as $$
    select case
        when p_entity = 'party' and p_snapshot ->> 'kind' = 'organization' then '{}'::uuid[]
        when p_entity = 'party' then array_remove(array[(p_snapshot ->> 'parent_id')::uuid], null)
        when p_entity = 'ci_contact' then
            array_remove(array[(select c.org_id from cmdb.ci_info c where c.id = (p_snapshot ->> 'ci_id')::uuid),
                               (select p.parent_id from party p where p.id = (p_snapshot ->> 'party_id')::uuid)],
                         null)
        else array_remove(array[(select p.parent_id from party p where p.id = (p_snapshot ->> 'team_id')::uuid),
                                (select p.parent_id from party p where p.id = (p_snapshot ->> 'person_id')::uuid)],
                          null) end
$$;

-- 3. Read isolation (ADR 0017, step 3) --------------------------------------------------------------------------------

-- What a scoped request may touch: read the roles and the contacts, add and change (remove) contacts. History is
-- written by party.trg_history as the owner.
grant select on contact_role to cairn_scoped;
grant select, insert, update on ci_contact to cairn_scoped;

-- A contact is visible when its CI and its person or team are (the policies of cmdb.ci and party.party apply in the
-- subqueries). The same rule checks the rows a scoped caller writes.
alter table ci_contact enable row level security;
create policy ci_contact_scoped on ci_contact to cairn_scoped
    using (exists (select 1 from cmdb.ci_info c where c.id = ci_id)
           and exists (select 1 from party p where p.id = party_id));

-- The roles hold no data of an organization: every row is visible. The policy is there so that every table that
-- cairn_scoped reads has row level security, as tests/test_tenancy_rls.py checks; it lets everything through.
alter table contact_role enable row level security;
create policy contact_role_all on contact_role for select to cairn_scoped using (true);
