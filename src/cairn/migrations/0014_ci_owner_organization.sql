-- Tenancy, step 1 (ADR 0017): every CI belongs to one organization of the party tree, its owner. A tenant is an
-- organization with its sub-organizations; the IT department that runs the shared infrastructure is an organization
-- too. This migration only records the owner: who may see and change what comes in later steps (write scope with
-- grants, then read isolation with row level security).
--
-- - `cmdb.ci.org_id` (required) is the owner. ADR 0003 allows no foreign key across modules except to the CI
--   supertable, so it has none: a trigger of the cmdb module checks it through `party.check_owner()`, a function the
--   party module publishes, and the party module refuses to deactivate or delete an organization that still owns
--   CIs, through `cmdb.organization_in_use()`, a function the cmdb module publishes. Both checks lock the
--   organization row (`for share` and the update itself), so a CI cannot land in an organization being deactivated.
-- - A CI written without an owner gets the default organization (`party.default_organization()`), so every client
--   that does not know organizations yet keeps working. The default is kept in `party.setting`. When none is set,
--   the first CI that needs it makes an active root organization named "IT department" the default, and creates it
--   when it does not exist (a one-time step that any writer of CIs may cause, whatever its roles).
-- - Existing CIs get the default organization. The column is added with that value as its default, so no trigger
--   runs and no version is written for them: their older versions have no `org_id`. Every later change of the owner
--   is a new version with `org_id` in its snapshot and diff, as for any other column.
-- - `party.party.shared_read`: an organization whose CIs every tenant may read (the provider's shared
--   infrastructure). Data only for now: read isolation (a later step) uses it.
-- - The CSV import takes an optional `organization` column, so `organization` is no longer allowed as the code of an
--   attribute (`cmdb.attr_def`).
--
-- Undo: drop trigger cmdb.ci_1_owner; alter table cmdb.ci drop column org_id; drop function cmdb.trg_ci_owner(),
--       cmdb.organization_in_use(uuid, boolean), cmdb.import_cis_organization(); drop trigger party_1_validate_owner
--       on party.party; drop function party.trg_organization_owner(), party.check_owner(uuid),
--       party.default_organization(), party.default_lock_key(), party.organization_subtree(uuid),
--       party.organization_name(uuid); drop view party.organization_info; drop table party.setting; alter table
--       party.party drop column shared_read; alter table cmdb.attr_def drop constraint
--       attr_def_code_not_organization; create cmdb.import_cis of migration 0011 again. The owners of the CIs
--       are lost; the "IT department" organization, if created, stays.

-- 1. Published by the party module -----------------------------------------------------------------------------------

set local search_path = party, public;

alter table party add column shared_read boolean not null default false;
alter table party add constraint party_shared_read_organization check (kind = 'organization' or not shared_read);
comment on column party.shared_read is
    'Only for an organization: every tenant may read its CIs (the shared infrastructure of the IT department)';

-- Settings of the tenancy. One row at most.
create table setting (
    singleton               boolean primary key default true check (singleton),
    default_organization_id uuid not null references party
);
comment on table setting is 'Settings of the party module (one row): the default owner organization of new CIs';

-- The organizations as other modules may read them (ADR 0003). Part of the public interface of the party module,
-- like `cairn.party.api`: its columns only grow.
create view organization_info as
select p.id, p.name, p.parent_id, p.active, p.shared_read
from party p
where p.kind = 'organization';
comment on view organization_info is
    'Published interface of the party module: the organizations (a tree), for other modules';

-- An organization and every organization under it, inactive ones included; nothing when p_root is not an
-- organization. Published for other modules: a tenant is an organization with its subtree.
create function organization_subtree(p_root uuid)
returns setof uuid language sql stable set search_path = party, public as $$
    with recursive subtree(id) as (
        select o.id from party o where o.id = p_root and o.kind = 'organization'
        union
        select o.id from party o join subtree s on o.parent_id = s.id where o.kind = 'organization')
    select id from subtree
$$;

-- The name of an organization; null when p_id is not one (published for other modules). Volatile on purpose: it reads
-- with a fresh snapshot, so the answer of a statement that inserted a CI also names a default organization that the
-- insert has just created (the rest of that statement cannot see it).
create function organization_name(p_id uuid)
returns text language plpgsql volatile set search_path = party, public as $$
begin
    return (select o.name from party o where o.id = p_id and o.kind = 'organization');
end $$;

-- The key of the advisory lock taken while the default organization is chosen, so two first CIs at the same time
-- choose (or create) the same one.
create function default_lock_key() returns bigint language sql immutable as $$ select 7061727480::bigint $$;

-- The default owner organization of new CIs (published for other modules). When none is set, an active root
-- organization named "IT department" becomes the default; it is created first when it does not exist. That creation
-- is a system step: it does not check the roles of the caller (a product owner may create the first CI), and it is
-- written in the history with the change set of the caller. A caller without a change set (a bulk load with the CI
-- triggers off) gets one of its own for this creation only: the transaction still has none afterwards, so its own
-- writes are still refused without one.
create function default_organization()
returns uuid language plpgsql set search_path = party, public as $$
declare
    org uuid;
    roles text;
    change_set text;
begin
    select s.default_organization_id into org from setting s;
    if org is not null then
        return org;
    end if;
    perform pg_advisory_xact_lock(default_lock_key());
    select s.default_organization_id into org from setting s;  -- set by a transaction that held the lock before
    if org is not null then
        return org;
    end if;
    select o.id into org from party o
    where o.kind = 'organization' and o.parent_id is null and o.active and lower(o.name) = 'it department';
    if org is null then
        roles := current_setting('cairn.roles', true);
        change_set := nullif(current_setting('cmdb.change_set_id', true), '');
        if change_set is null then
            perform cmdb.begin_change('cairn', 'Default owner organization of configuration items', null, null, 'job');
        end if;
        perform set_config('cairn.roles', '', true);
        insert into party (kind, name) values ('organization', 'IT department') returning id into org;
        perform set_config('cairn.roles', coalesce(roles, ''), true);
        perform set_config('cmdb.change_set_id', coalesce(change_set, ''), true);
    end if;
    insert into setting (default_organization_id) values (org);
    return org;
end $$;

-- Check that a CI may belong to p_org: an active organization. Raises CMD01 otherwise (published for the cmdb
-- module). `for share` waits for a deactivation of that organization running at the same time, then sees it; and a
-- deactivation started after it waits for this transaction, then sees its CI.
create function check_owner(p_org uuid)
returns void language plpgsql set search_path = party, public as $$
declare
    ref_kind text;
    ref_active boolean;
begin
    select p.kind, p.active into ref_kind, ref_active from party p where p.id = p_org for share;
    if ref_kind is null then
        raise exception 'unknown organization' using errcode = 'CMD01';
    elsif ref_kind <> 'organization' then
        raise exception 'a configuration item belongs to an organization, not to a team or a person'
            using errcode = 'CMD01';
    elsif not ref_active then
        raise exception 'the organization is inactive' using errcode = 'CMD01';
    end if;
end $$;

-- 2. The party module guards the owners ------------------------------------------------------------------------------

-- An organization that owns live CIs, or that is the default owner, cannot be deactivated; one that owns CIs (even
-- deleted ones, whose history names it) or is the default cannot be deleted. Runs after trg_party_validate (name
-- order), so a deactivation holds the tree lock and the row lock here: a CI being added to it either committed
-- before (and is seen) or waits and then sees it inactive (party.check_owner).
create function trg_organization_owner()
returns trigger language plpgsql set search_path = party, public as $$
begin
    if tg_op = 'DELETE' then
        if old.kind = 'organization'
           and (exists (select 1 from setting s where s.default_organization_id = old.id)
                or cmdb.organization_in_use(old.id, false)) then
            raise exception 'the organization owns configuration items or is the default owner: it cannot be deleted'
                using errcode = 'CMD01';
        end if;
        return old;
    end if;
    if new.kind = 'organization' and old.active and not new.active then
        if exists (select 1 from setting s where s.default_organization_id = new.id) then
            raise exception 'the organization is the default owner of new configuration items: it cannot be '
                            'deactivated' using errcode = 'CMD01';
        end if;
        if cmdb.organization_in_use(new.id, true) then
            raise exception 'the organization still owns configuration items: move them to another organization '
                            'first' using errcode = 'CMD01';
        end if;
    end if;
    return new;
end $$;

create trigger party_1_validate_owner before update or delete on party
    for each row execute function trg_organization_owner();

-- 3. The owner of every CI -------------------------------------------------------------------------------------------

set local search_path = cmdb, public;

-- Existing CIs belong to the default organization. With CIs, the default is chosen (or created) first, in a change
-- set of this migration; the column is added with that value as a constant default, so no row is rewritten and no
-- trigger runs. Without CIs nothing is chosen: the first CI does it.
do $$
declare
    org uuid;
begin
    if exists (select 1 from cmdb.ci) then
        perform cmdb.begin_change('cairn-migrate', 'Migration 0014: existing configuration items get an owner '
                                  'organization', null, null, 'job');
        org := party.default_organization();
        execute format('alter table cmdb.ci add column org_id uuid not null default %L', org);
    else
        alter table cmdb.ci add column org_id uuid not null;
    end if;
end $$;
-- An insert that does not name the owner gets the default organization, also when the CI triggers are off (bulk
-- loads); the trigger below does the same for an explicit null.
alter table ci alter column org_id set default party.default_organization();
comment on column ci.org_id is
    'The organization that owns the CI (party.organization_info, ADR 0017). No foreign key across modules: '
    'checked by the trigger ci_1_owner';

create index ci_org_class on ci (org_id, class_id);

-- Published by the cmdb module (ADR 0003)

-- Does an organization own CIs? Live ones only, or deleted ones too. Published for the party module (ADR 0003): its
-- signature only grows. Served by the index ci_org_class.
create function organization_in_use(p_org uuid, p_live_only boolean default true)
returns boolean language sql stable set search_path = cmdb, public as $$
    select exists (select 1 from ci c where c.org_id = p_org and (not p_live_only or c.deleted_at is null))
$$;

-- The owner of a CI: an insert without one gets the default organization; the owner must be an active organization
-- when a CI is created, moved to another organization, or restored. An update cannot remove the owner.
create function trg_ci_owner()
returns trigger language plpgsql set search_path = cmdb, public as $$
begin
    if new.org_id is null then
        if tg_op = 'UPDATE' then
            raise exception 'a configuration item must belong to an organization' using errcode = 'CMD01';
        end if;
        new.org_id := party.default_organization();
    end if;
    if tg_op = 'INSERT' or new.org_id is distinct from old.org_id
       or (old.deleted_at is not null and new.deleted_at is null) then
        perform party.check_owner(new.org_id);
    end if;
    return new;
end $$;

-- Before ci_1_validate and ci_2_version (name order), after the rights (ci_0_rights): a change of owner is a change
-- like any other, with a new version and history.
create trigger ci_1_owner before insert or update on ci
    for each row execute function trg_ci_owner();

-- 4. CSV import with an owner organization ---------------------------------------------------------------------------

-- `organization` is a fixed column of the CSV import, like class, name and lifecycle: an attribute with that code
-- could never be imported, so it is refused. A database that already has one cannot take this migration: rename the
-- attribute first.
do $$
begin
    if exists (select 1 from cmdb.attr_def where code = 'organization') then
        raise exception 'an attribute has the code "organization", now reserved for the owner organization: rename it '
                        '(cmdb.attr_def) and run the migration again';
    end if;
end $$;
alter table attr_def add constraint attr_def_code_not_organization check (code <> 'organization');

-- The owner named by each row of `imp` (a column `organization`, optional): an active organization, by its path
-- (names from the root, separated by "/", e.g. "Group/Retail") or by its name. A name that several active
-- organizations have must be given as a path: the message lists the paths of those organizations, with their names
-- as written. Each problem is added to the row's messages.
create function import_cis_organization()
returns void language plpgsql set search_path = cmdb, public as $$
begin
    with recursive tree(id, name, path, shown) as (
        select o.id, o.name, lower(o.name), o.name
        from party.organization_info o where o.parent_id is null and o.active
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

-- Replaces cmdb.import_cis of migration 0011: a row may name the organization that owns the item (`organization`,
-- see import_cis_organization). An empty cell keeps the owner of an existing item, and gives a new item the default
-- organization. A row that only moves an item to another organization is an update. Otherwise the same.
create or replace function cmdb.import_cis(p_rows jsonb, p_apply boolean, p_decimal_comma boolean)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    failed boolean;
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
