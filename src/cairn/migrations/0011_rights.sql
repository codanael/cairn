-- Rights per role, class and action, checked in the database (roadmap 1.3, ADR 0013).
-- A right is data: (role, class, action, allowed). A right on a class covers its subclasses (ltree path); the right
-- on the deepest class wins for one role, and a user may do an action when any of their roles may.
-- The API tells PostgreSQL the caller's roles in the transaction setting `cairn.roles` (a JSON array), through
-- cmdb.begin_change() for writes and cmdb.set_roles() for a CSV check without writes. Without that setting (sign-in
-- off, migrations, the demo loader, the worker), nothing is checked: those callers are trusted.
-- A refused write raises SQLSTATE 'CMD03' with a plain message; the API answers 403.
-- Replaces cmdb.begin_change of migration 0010 (new parameter p_roles, so the old signature is dropped first), and
-- cmdb.import_cis and cmdb.import_relationships of migration 0008 (same signatures, new rights checks).
-- The rights live in their own schema `rights`, owned by the cmdb module: the `cmdb` schema keeps the tables of the
-- data model only, and the rights can move to their own module later.
-- Undo: drop the triggers cmdb.ci_0_rights and cmdb.ci_rel_0_rights and the schema rights (cascade); create the 0010
-- begin_change and the 0008 import functions again. The rights and their history are lost.
create schema rights;
set local search_path = rights, cmdb, public;

-- 1. Roles, actions and rights -------------------------------------------------------------------------------------

-- Cairn's roles (ADR 0007). They come from Keycloak; this table gives their order and says which may write at all:
-- the API refuses every write of a role with can_write false (ADR 0011), so such a role has no rights here.
create table user_role (
    code       text primary key check (code ~ '^[a-z][a-z-]*$'),
    label      text not null,
    can_write  boolean not null,
    sort_order smallint not null
);
insert into user_role (code, label, can_write, sort_order) values
    ('admin', 'Administrator', true, 10),
    ('importer', 'Importer', true, 20),
    ('product-owner', 'Product owner', true, 30),
    ('risk-manager', 'Risk manager', false, 40),
    ('rssi', 'RSSI', false, 50),
    ('it-manager', 'IT manager', false, 60);

create table right_action (
    code       text primary key,
    label      text not null,
    verb       text not null,  -- for messages: "your roles do not allow <verb> ..."
    sort_order smallint not null
);
insert into right_action (code, label, verb, sort_order) values
    ('create', 'Create', 'creating', 10),
    ('update', 'Change', 'changing', 20),
    ('delete', 'Delete', 'deleting', 30),
    ('link', 'Link', 'linking', 40),
    ('import', 'Import', 'importing', 50);

-- The rights. No row for a role, class and action: the right of the nearest ancestor class counts; none at all
-- means not allowed.
create table class_right (
    role     text not null references user_role,
    class_id smallint not null references ci_class,
    action   text not null references right_action,
    allowed  boolean not null,
    primary key (role, class_id, action)
);

-- Only roles that may write have rights: a right for a read-only role would never be used.
create function trg_class_right_role()
returns trigger language plpgsql set search_path = rights, cmdb, public as $$
begin
    if not (select can_write from user_role where code = new.role) then
        raise exception 'role % can only read: it has no rights to change', new.role using errcode = 'CMD01';
    end if;
    return new;
end $$;
create trigger class_right_role before insert or update on class_right
    for each row execute function trg_class_right_role();

-- Defaults (ADR 0007): the administrator does everything; the importer creates, changes, links and imports every
-- class; the product owner creates, changes, deletes and links the application side. Product owners may also create,
-- change, link and import every class for now, as in roadmap 1.1, because tests of 1.1 rely on it: removing their
-- rights on `ci` (the root class) leaves only the application side. Ownership (roadmap 2.4) will narrow them more.
-- Risk manager, RSSI and IT manager only read.
insert into class_right (role, class_id, action, allowed)
select v.role, k.id, a.code, true
from (values
    ('admin', 'ci', array['create', 'update', 'delete', 'link', 'import']),
    ('importer', 'ci', array['create', 'update', 'link', 'import']),
    ('product-owner', 'ci', array['create', 'update', 'link', 'import']),
    ('product-owner', 'application', array['create', 'update', 'delete', 'link']),
    ('product-owner', 'application_instance', array['create', 'update', 'delete', 'link']),
    ('product-owner', 'business_service', array['create', 'update', 'delete', 'link']),
    ('product-owner', 'database_instance', array['create', 'update', 'delete', 'link']),
    ('product-owner', 'software', array['create', 'update', 'delete', 'link'])
) as v(role, class_code, actions)
join ci_class k on k.code = v.class_code
join right_action a on a.code = any (v.actions);

-- Every change of a right, with its change set (who, when, why). Append-only; the seed above has no history.
create table class_right_history (
    id            bigint generated always as identity primary key,
    change_set_id bigint not null references change_set,
    at            timestamptz not null default clock_timestamp(),
    role          text not null,
    class_id      smallint not null references ci_class,
    action        text not null,
    old_allowed   boolean,  -- null: no row before (the class inherited)
    new_allowed   boolean   -- null: row removed (the class inherits again)
);
create index class_right_history_at on class_right_history (at desc, id desc);

create function trg_class_right_history()
returns trigger language plpgsql set search_path = rights, cmdb, public as $$
declare
    cs bigint := current_change_set();
begin
    if tg_op = 'INSERT' then
        insert into class_right_history (change_set_id, role, class_id, action, old_allowed, new_allowed)
        values (cs, new.role, new.class_id, new.action, null, new.allowed);
    elsif tg_op = 'UPDATE' then
        if new.allowed is distinct from old.allowed then
            insert into class_right_history (change_set_id, role, class_id, action, old_allowed, new_allowed)
            values (cs, new.role, new.class_id, new.action, old.allowed, new.allowed);
        end if;
    else
        insert into class_right_history (change_set_id, role, class_id, action, old_allowed, new_allowed)
        values (cs, old.role, old.class_id, old.action, old.allowed, null);
    end if;
    return null;
end $$;
create trigger class_right_history after insert or update or delete on class_right
    for each row execute function trg_class_right_history();

-- 2. The caller's roles and the check --------------------------------------------------------------------------------

-- Tell this transaction the caller's roles. Called by the API when sign-in is on; local to the transaction, so a
-- pooled connection forgets it at commit or rollback.
create function set_roles(p_roles text[])
returns void language plpgsql set search_path = rights, cmdb, public as $$
begin
    perform set_config('cairn.roles', to_jsonb(coalesce(p_roles, '{}'::text[]))::text, true);
end $$;

-- The roles of this transaction; null when nobody set them (sign-in off, or a trusted caller): then nothing is
-- checked. An empty array means a caller with no role, who may do nothing.
create function current_roles()
returns text[] language plpgsql stable set search_path = rights, cmdb, public as $$
declare
    v text := nullif(current_setting('cairn.roles', true), '');
begin
    if v is null then
        return null;
    end if;
    return array(select jsonb_array_elements_text(v::jsonb));
end $$;

-- May one of p_roles do p_action on a CI of class p_class_id? For each role the right on the deepest class on the
-- path from the root to that class counts; no right means no.
create function roles_allow(p_roles text[], p_class_id smallint, p_action text)
returns boolean language sql stable set search_path = rights, cmdb, public as $$
    select coalesce(bool_or(nearest.allowed), false)
    from unnest(p_roles) as r(role)
    cross join lateral (
        select cr.allowed
        from class_right cr
        join ci_class anc on anc.id = cr.class_id
        join ci_class target on target.id = p_class_id
        where cr.role = r.role and cr.action = p_action and anc.path @> target.path
        order by nlevel(anc.path) desc
        limit 1) nearest
$$;

-- May the caller of this transaction do p_action on class p_class_id? Always true when no roles were set.
create function may(p_class_id smallint, p_action text) returns boolean
language plpgsql stable set search_path = rights, cmdb, public as $$
declare
    roles text[] := current_roles();
begin
    return roles is null or roles_allow(roles, p_class_id, p_action);
end $$;

-- Raise CMD03 (the API answers 403) unless the caller may do p_action on class p_class_id.
create function check_right(p_class_id smallint, p_action text) returns void
language plpgsql stable set search_path = rights, cmdb, public as $$
begin
    if not may(p_class_id, p_action) then
        raise exception 'your roles do not allow % items of class %',
            (select verb from right_action where code = p_action), (select label from ci_class where id = p_class_id)
            using errcode = 'CMD03';
    end if;
end $$;

-- Writes to CIs: insert is `create`, setting deleted_at (or a real delete) is `delete`, any other update `update`.
create function trg_ci_rights()
returns trigger language plpgsql set search_path = rights, cmdb, public as $$
begin
    if tg_op = 'INSERT' then
        perform check_right(new.class_id, 'create');
        return new;
    elsif tg_op = 'DELETE' then
        perform check_right(old.class_id, 'delete');
        return old;
    elsif old.deleted_at is null and new.deleted_at is not null then
        perform check_right(old.class_id, 'delete');
    else
        perform check_right(old.class_id, 'update');
    end if;
    return new;
end $$;
-- Named to run before ci_1_validate and ci_2_version (triggers of one event run in name order).
create trigger ci_0_rights before insert or update or delete on cmdb.ci
    for each row execute function trg_ci_rights();

-- Raise CMD03 unless the caller may link the class of one of the two CIs. A missing CI is reported by
-- ci_rel_validate (CMD01).
create function check_link(p_source uuid, p_target uuid) returns void
language plpgsql stable set search_path = rights, cmdb, public as $$
declare
    src smallint := (select class_id from ci where id = p_source);
    tgt smallint := (select class_id from ci where id = p_target);
begin
    if src is not null and tgt is not null and not (may(src, 'link') or may(tgt, 'link')) then
        raise exception 'your roles do not allow linking items of class % and %',
            (select label from ci_class where id = src), (select label from ci_class where id = tgt)
            using errcode = 'CMD03';
    end if;
end $$;

-- Writes to relationships (create, change, delete) are `link`: allowed when the caller may link the class of either
-- end, so a product owner can place an application instance on a server. A change of the ends needs that right on the
-- old ends and on the new ends. Writes made by another trigger are not checked here: deleting a CI soft-deletes its
-- relationships (ci_3_delete_cascade, migration 0004), and the delete of the CI was checked already.
create function trg_ci_rel_rights()
returns trigger language plpgsql set search_path = rights, cmdb, public as $$
begin
    if pg_trigger_depth() > 1 then
        return coalesce(new, old);
    end if;
    if current_roles() is not null then
        if tg_op in ('UPDATE', 'DELETE') then
            perform check_link(old.source_ci_id, old.target_ci_id);
        end if;
        if tg_op = 'INSERT' or (tg_op = 'UPDATE' and (new.source_ci_id, new.target_ci_id)
                                                  is distinct from (old.source_ci_id, old.target_ci_id)) then
            perform check_link(new.source_ci_id, new.target_ci_id);
        end if;
    end if;
    return coalesce(new, old);
end $$;
-- Named to run before ci_rel_validate.
create trigger ci_rel_0_rights before insert or update or delete on cmdb.ci_rel
    for each row execute function trg_ci_rel_rights();

-- 3. Change sets carry the roles ----------------------------------------------------------------------------------

drop function cmdb.begin_change(text, text, uuid, text, text, text);

-- Open the change set of the current transaction; every write to ci, ci_rel or class_right must follow it.
-- With p_roles (sign-in on), the writes of this transaction are checked against the rights of those roles.
create function cmdb.begin_change(p_actor text, p_reason text default null, p_request uuid default null,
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
        perform rights.set_roles(p_roles);
    end if;
    return cs;
end $$;

-- 4. Reading and changing the rights -------------------------------------------------------------------------------

-- The version of the stored rights: the id of their latest change, 0 before any change. It grows with every change,
-- so a client that sends back the version it read learns when someone changed the rights in the meantime.
create function rights_version()
returns bigint language sql stable set search_path = rights, cmdb, public as $$
    select coalesce(max(id), 0) from class_right_history
$$;

-- The whole matrix: its version, actions, roles, classes (parents first), the stored rights, and for every role and
-- class the actions it allows once inheritance is applied.
create function rights_matrix()
returns jsonb language sql stable set search_path = rights, cmdb, public as $$
    with effective as (
        select ro.code as role, k.code as class, ro.sort_order, k.path,
               coalesce(jsonb_agg(a.code order by a.sort_order)
                            filter (where roles_allow(array[ro.code], k.id, a.code)), '[]'::jsonb) as actions
        from user_role ro cross join ci_class k cross join right_action a
        group by ro.code, k.code, ro.sort_order, k.path)
    select jsonb_build_object(
        'version', rights_version(),
        'actions', (select jsonb_agg(jsonb_build_object('code', a.code, 'label', a.label) order by a.sort_order)
                    from right_action a),
        'roles', (select jsonb_agg(jsonb_build_object('code', ro.code, 'label', ro.label, 'can_write', ro.can_write)
                                   order by ro.sort_order)
                  from user_role ro),
        'classes', (select jsonb_agg(jsonb_build_object('code', k.code, 'label', k.label, 'parent', p.code,
                                                        'depth', nlevel(k.path) - 1, 'is_abstract', k.is_abstract)
                                     order by k.path)
                    from ci_class k left join ci_class p on p.id = k.parent_id),
        'rules', (select coalesce(jsonb_agg(jsonb_build_object('role', cr.role, 'class', k.code, 'action', cr.action,
                                                               'allowed', cr.allowed)
                                            order by ro.sort_order, k.path, a.sort_order), '[]'::jsonb)
                  from class_right cr
                  join user_role ro on ro.code = cr.role
                  join ci_class k on k.id = cr.class_id
                  join right_action a on a.code = cr.action),
        'effective', (select jsonb_agg(jsonb_build_object('role', e.role, 'class', e.class, 'actions', e.actions)
                                       order by e.sort_order, e.path)
                      from effective e))
$$;

-- The actions p_roles may do on each class, parents first. Null roles (sign-in off): every action on every class.
create function rights_of(p_roles text[])
returns jsonb language sql stable set search_path = rights, cmdb, public as $$
    select coalesce(jsonb_agg(jsonb_build_object('class', c.code, 'actions', c.actions) order by c.path), '[]'::jsonb)
    from (select k.code, k.path,
                 coalesce(jsonb_agg(a.code order by a.sort_order)
                              filter (where p_roles is null or roles_allow(p_roles, k.id, a.code)), '[]'::jsonb)
                     as actions
          from ci_class k cross join right_action a
          group by k.code, k.path) c
$$;

-- Replace the stored rights with p_rules: [{"role", "class", "action", "allowed"}]. Only an administrator may (CMD03);
-- with sign-in off everyone may. p_version is the version the caller read (rights_version): when the rights changed
-- since, nothing is written (CMD04, the API answers 409). Two changes at the same time run one after the other (table
-- lock), so the second one sees the new version and is refused: the stored rights never mix two lists. Rows that do
-- not change are not touched, so the history holds real changes only. Needs a change set. Returns the new matrix.
create function set_rights(p_rules jsonb, p_version bigint)
returns jsonb language plpgsql set search_path = rights, cmdb, public as $$
declare
    roles text[] := current_roles();
    bad text;
begin
    if roles is not null and not 'admin' = any (roles) then
        raise exception 'only an administrator can change the rights' using errcode = 'CMD03';
    end if;
    if jsonb_typeof(p_rules) <> 'array' then
        raise exception 'the rights must be a list' using errcode = 'CMD01';
    end if;

    create temp table new_right on commit drop as
    select r ->> 'role' as role, r ->> 'class' as class_code, r ->> 'action' as action,
           (r -> 'allowed') as allowed_json, k.id as class_id
    from jsonb_array_elements(p_rules) r
    left join ci_class k on k.code = r ->> 'class';

    select string_agg(distinct format('unknown role "%s"', n.role), ', ') into bad
    from new_right n where not exists (select 1 from user_role ro where ro.code = n.role);
    if bad is null then
        select string_agg(distinct format('unknown class "%s"', n.class_code), ', ') into bad
        from new_right n where n.class_id is null;
    end if;
    if bad is null then
        select string_agg(distinct format('unknown action "%s"', n.action), ', ') into bad
        from new_right n where not exists (select 1 from right_action a where a.code = n.action);
    end if;
    if bad is null then
        select string_agg(distinct format('"allowed" must be true or false (%s, %s, %s)', n.role, n.class_code,
                                          n.action), ', ') into bad
        from new_right n where jsonb_typeof(n.allowed_json) is distinct from 'boolean';
    end if;
    if bad is null then
        select string_agg(format('the same right is given twice (%s, %s, %s)', d.role, d.class_code, d.action), ', ')
        into bad
        from (select role, class_code, action from new_right group by 1, 2, 3 having count(*) > 1) d;
    end if;
    if bad is not null then
        raise exception '%', bad using errcode = 'CMD01';
    end if;

    -- Blocks other changes of the rights (and waits for them) until this transaction ends; reads still go on. The
    -- version is read after the lock, so it includes a change that was committed while this one waited.
    lock table class_right in share row exclusive mode;
    if p_version is distinct from rights_version() then
        raise exception 'the rights were changed by someone else: read them again' using errcode = 'CMD04';
    end if;

    delete from class_right cr
    where not exists (select 1 from new_right n
                      where n.role = cr.role and n.class_id = cr.class_id and n.action = cr.action);
    insert into class_right (role, class_id, action, allowed)
    select n.role, n.class_id, n.action, (n.allowed_json)::boolean from new_right n
    on conflict (role, class_id, action) do update set allowed = excluded.allowed
    where class_right.allowed is distinct from excluded.allowed;

    return rights_matrix();
end $$;

-- The latest changes of rights, newest first, with who made them.
create function rights_history(p_limit int)
returns jsonb language sql stable set search_path = rights, cmdb, public as $$
    select coalesce(jsonb_agg(jsonb_build_object(
        'at', h.at, 'role', h.role, 'class', k.code, 'action', h.action,
        'old_allowed', h.old_allowed, 'new_allowed', h.new_allowed,
        'actor', cs.actor, 'actor_subject', cs.actor_subject, 'reason', cs.reason)
        order by h.at desc, h.id desc), '[]'::jsonb)
    from (select * from class_right_history order by at desc, id desc limit p_limit) h
    join ci_class k on k.id = h.class_id
    join change_set cs on cs.id = h.change_set_id
$$;

-- 5. CSV import checks the rights ----------------------------------------------------------------------------------

-- Replaces cmdb.import_cis of migration 0008: a row is an error when the caller may not import its class, or may not
-- create (new item) or change (existing item) it. Otherwise the same.
create or replace function cmdb.import_cis(p_rows jsonb, p_apply boolean, p_decimal_comma boolean)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    failed boolean;
begin
    create temp table imp (
        line int primary key, class_code text, class_id smallint, name text, lifecycle text, cells jsonb,
        attrs jsonb not null default '{}', ci_id uuid, old_attrs jsonb, old_lifecycle text, action text,
        messages text[] not null default '{}'
    ) on commit drop;

    insert into imp (line, class_code, class_id, name, lifecycle, cells, messages)
    select (r ->> 'line')::int, btrim(r ->> 'class'), k.id, btrim(r ->> 'name'), nullif(btrim(r ->> 'lifecycle'), ''),
           coalesce(r -> 'attrs', '{}'),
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

    perform import_cis_check(p_decimal_comma);

    update imp set action = case
        when cardinality(messages) > 0 then 'error'
        when ci_id is null then 'create'
        when old_attrs || attrs <> old_attrs or coalesce(lifecycle, old_lifecycle) <> old_lifecycle then 'update'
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
            insert into ci (class_id, name, lifecycle, attrs)
            select class_id, name, coalesce(lifecycle, 'planned'), attrs from imp where action = 'create'
            order by line
            returning id, class_id, name)
        update imp i set ci_id = m.id from made m
        where i.action = 'create' and i.class_id = m.class_id and i.name = m.name;

        update ci c set attrs = c.attrs || i.attrs, lifecycle = coalesce(i.lifecycle, c.lifecycle)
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

-- Replaces cmdb.import_relationships of migration 0008: a new relationship is an error when the caller may neither
-- import nor link (create) the class of either end. Otherwise the same.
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
