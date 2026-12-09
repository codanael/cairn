-- Attributes on relationships, such as the protocol and the port of a data flow (roadmap 3.4, ADR 0024).
--
-- A relationship type declares typed attributes in `cmdb.rel_attr_def`, as a class does in `cmdb.attr_def`: the same
-- types and the same check (`cmdb.attr_value_ok`), lookup lists included (ADR 0021). Only `ci_ref` is left out: a
-- reference from a relationship to a third item is a relationship of its own. The values stay where they always were,
-- in `cmdb.ci_rel.attrs` (migration 0002), which nothing checked until now. A trigger checks them on every write that
-- changes them: no attribute the type does not define, every value of its type, every required attribute present.
--
-- Rights, tenancy and history are those of the relationship: a change of the attributes is an update of `ci_rel`, so
-- the triggers of migrations 0011, 0015 and 0016 check the `link` right and the write scope of the two ends, row level
-- security shows a relationship only when both ends are readable, and each change is a version in
-- `cmdb.ci_rel_history` (diff keys `attrs.<code>`), shown in the history of both items.
--
-- The definitions are part of the metamodel: only administrators change them (CMD03), their code and their type of
-- relationship never change, a new type must fit every live value, and an attribute becomes required only when every
-- live relationship of the type has a value. Every change is kept in `metamodel.history` (kind `rel_attribute`). The
-- codes of the columns of the CSV import of relationships are reserved. A lookup list used by a relationship attribute
-- cannot be deleted.
--
-- CSV import of relationships: columns after the five fixed ones are attribute codes of the relationship type of the
-- row. A relationship that is already live gets the values given (an empty cell changes nothing).
--
-- Seed: a relationship type `data_flow` (an application sends data to another one or to a database) with a protocol
-- (lookup list `protocol`), a port and a direction, and a type `cabled_to` (a cable between two hosts) with the ports
-- at both ends and the label of the cable. Neither carries impact: they document; `depends_on` and `connected_to` keep
-- doing that. An administrator can change it.
--
-- Replaces (same signatures, each from its latest definition): cmdb.metamodel_row and cmdb.trg_lookup_delete of
-- migration 0020; cmdb.trg_metamodel_history and cmdb.metamodel_rel_type of migration 0019;
-- cmdb.import_relationships of migration 0015 is dropped and created again with a third parameter (decimal comma,
-- with a default).
--
-- Undo: drop the trigger ci_rel_1_attrs and the function cmdb.trg_ci_rel_attrs; drop the table cmdb.rel_attr_def and
-- the new functions; delete the rows of kind `rel_attribute` from metamodel.history and put back its check of kinds;
-- create the functions above of migrations 0015, 0019 and 0020 again; delete the seeded relationship types (after
-- their relationships and rules) and the list `protocol`, unless an administrator made them before this migration
-- (the seed then used them as they were). The values stay in cmdb.ci_rel.attrs, unchecked.
set local search_path = cmdb, public;

-- 1. Definitions --------------------------------------------------------------------------------------------------

create table rel_attr_def (
    rel_type_id    smallint not null references rel_type,
    code           text not null check (code ~ '^[a-z][a-z0-9_]*$' and char_length(code) <= 50),
    label          text not null check (btrim(label) <> '' and char_length(label) <= 200),
    data_type      text not null check (data_type in
                   ('string', 'text', 'int', 'decimal', 'bool', 'date', 'timestamp', 'enum', 'ip', 'cidr', 'mac',
                    'json', 'url', 'email', 'phone', 'duration', 'markdown', 'lookup')),
    enum_values    text[],
    lookup_list_id smallint references catalog.lookup_list,
    is_required    boolean not null default false,
    help_text      text check (char_length(help_text) <= 2000),
    primary key (rel_type_id, code),
    constraint rel_attr_def_enum check ((data_type = 'enum') = (enum_values is not null)),
    constraint rel_attr_def_lookup_list check ((data_type = 'lookup') = (lookup_list_id is not null)),
    -- The columns of the CSV import of relationships (cmdb.import_relationships).
    constraint rel_attr_def_code_not_reserved
        check (code not in ('source_class', 'source_name', 'rel_type', 'target_class', 'target_name'))
);
comment on table rel_attr_def is
    'Typed attributes of the relationships of a type (ADR 0024); the values are in cmdb.ci_rel.attrs';

-- The history of the metamodel names the definitions of relationship attributes too.
alter table metamodel.history drop constraint history_kind_check;
alter table metamodel.history add constraint history_kind_check
    check (kind in ('class', 'attribute', 'rel_type', 'rel_rule', 'rel_attribute'));

-- 2. Values on relationships --------------------------------------------------------------------------------------

-- Integrity guard of the attributes of a relationship: defined by its type, well typed, required ones present. Runs
-- only when the attributes (or the type) change, so a soft delete, or the cascade of a deleted CI, never fails on
-- them. Runs as the caller (not SECURITY DEFINER): it reads only the metamodel and the lookup lists.
create function trg_ci_rel_attrs() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    rt text;
    bad text;
begin
    if tg_op = 'UPDATE' and new.attrs = old.attrs and new.rel_type_id = old.rel_type_id then
        return new;
    end if;
    select code into rt from rel_type where id = new.rel_type_id;
    select string_agg(k, ', ' order by k) into bad
    from jsonb_object_keys(new.attrs) k
    where not exists (select 1 from rel_attr_def d where d.rel_type_id = new.rel_type_id and d.code = k);
    if bad is not null then
        raise exception 'relationship type % does not define attribute(s): %', rt, bad using errcode = 'CMD01';
    end if;
    select string_agg(d.code || ' (expected ' || d.data_type || ')', ', ' order by d.code) into bad
    from rel_attr_def d
    join jsonb_each(new.attrs) a on a.key = d.code
    where d.rel_type_id = new.rel_type_id
      and not attr_value_ok(d.data_type, d.enum_values, null, a.value, d.lookup_list_id);
    if bad is not null then
        raise exception 'wrong value type for attribute(s): %', bad using errcode = 'CMD01';
    end if;
    select string_agg(d.code, ', ' order by d.code) into bad
    from rel_attr_def d
    where d.rel_type_id = new.rel_type_id and d.is_required and not new.attrs ? d.code;
    if bad is not null then
        raise exception 'relationship type % requires attribute(s): %', rt, bad using errcode = 'CMD01';
    end if;
    return new;
end $$;
-- After ci_rel_0_rights, ci_rel_0_scope and ci_rel_0_visible, before ci_rel_symmetric and ci_rel_validate (name
-- order): the rights are checked first, the version is bumped last.
create trigger ci_rel_1_attrs before insert or update on ci_rel
    for each row execute function trg_ci_rel_attrs();

-- 3. The metamodel keeps the definitions ----------------------------------------------------------------------------

-- Replaces cmdb.metamodel_row of migration 0020: a relationship attribute names its type and its lookup list.
-- Otherwise the same. A row of a metamodel table as JSON, with the codes of the classes, types and lists it refers
-- to, for the history.
create or replace function metamodel_row(p_kind text, r jsonb) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select case p_kind
        when 'class' then jsonb_build_object(
            'code', r -> 'code', 'label', r -> 'label',
            'parent', (select to_jsonb(p.code) from ci_class p where p.id = (r ->> 'parent_id')::smallint),
            'description', r -> 'description', 'is_abstract', r -> 'is_abstract', 'deprecated', r -> 'deprecated')
        when 'attribute' then jsonb_build_object(
            'class', (select to_jsonb(k.code) from ci_class k where k.id = (r ->> 'class_id')::smallint),
            'code', r -> 'code', 'label', r -> 'label', 'data_type', r -> 'data_type',
            'enum_values', r -> 'enum_values',
            'ref_class', (select to_jsonb(k.code) from ci_class k where k.id = (r ->> 'ref_class_id')::smallint),
            'is_required', r -> 'is_required', 'help_text', r -> 'help_text',
            'lookup_list', (select to_jsonb(l.code) from catalog.lookup_list l
                            where l.id = (r ->> 'lookup_list_id')::smallint))
        when 'rel_attribute' then jsonb_build_object(
            'rel_type', (select to_jsonb(t.code) from rel_type t where t.id = (r ->> 'rel_type_id')::smallint),
            'code', r -> 'code', 'label', r -> 'label', 'data_type', r -> 'data_type',
            'enum_values', r -> 'enum_values', 'is_required', r -> 'is_required', 'help_text', r -> 'help_text',
            'lookup_list', (select to_jsonb(l.code) from catalog.lookup_list l
                            where l.id = (r ->> 'lookup_list_id')::smallint))
        when 'rel_type' then r - 'id'
        else jsonb_build_object(
            'rel_type', (select to_jsonb(t.code) from rel_type t where t.id = (r ->> 'rel_type_id')::smallint),
            'source_class', (select to_jsonb(k.code) from ci_class k where k.id = (r ->> 'source_class_id')::smallint),
            'target_class', (select to_jsonb(k.code) from ci_class k where k.id = (r ->> 'target_class_id')::smallint),
            'max_targets', r -> 'max_targets', 'impact_flows', r -> 'impact_flows')
    end
$$;

-- Replaces cmdb.trg_metamodel_history of migration 0019: the table rel_attr_def is kind `rel_attribute`, its item
-- `<relationship type>.<code>`. Otherwise the same.
-- Keep every change of ci_class, attr_def, rel_type, rel_rule and rel_attr_def in metamodel.history, with the change
-- set of the transaction when there is one. A change that changes nothing kept (only `path`, `is_indexed`) is not
-- written.
create or replace function trg_metamodel_history() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    v_kind text := case tg_table_name when 'ci_class' then 'class' when 'attr_def' then 'attribute'
                                      when 'rel_attr_def' then 'rel_attribute' else tg_table_name end;
    v_old jsonb := case when tg_op <> 'INSERT' then metamodel_row(v_kind, to_jsonb(old)) end;
    v_new jsonb := case when tg_op <> 'DELETE' then metamodel_row(v_kind, to_jsonb(new)) end;
    r jsonb := coalesce(v_new, v_old);
    v_diff jsonb := row_diff(v_old, v_new);
begin
    if tg_op = 'UPDATE' and v_diff = '{}'::jsonb then
        return null;
    end if;
    insert into metamodel.history (change_set_id, kind, item, op, diff)
    values (nullif(current_setting('cmdb.change_set_id', true), '')::bigint, v_kind,
            case v_kind when 'class' then r ->> 'code'
                      when 'attribute' then concat(r ->> 'class', '.', r ->> 'code')
                      when 'rel_attribute' then concat(r ->> 'rel_type', '.', r ->> 'code')
                      when 'rel_type' then r ->> 'code'
                      else format('%s: %s to %s', r ->> 'rel_type', r ->> 'source_class', r ->> 'target_class') end,
            left(tg_op, 1), v_diff);
    return null;
end $$;

-- The code and the relationship type of an attribute never change. A new type (or list of values, or lookup list)
-- must fit every live value; an attribute becomes required only when every live relationship of the type has a
-- value. Up to 3 relationships are named, by their two ends. Before counting, `lock table ci_rel in share mode` waits
-- for the transactions that write relationships and holds new writes until this one ends (ADR 0020).
create function trg_rel_attr_def_rules() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    retyped boolean;
    n bigint;
    names text;
begin
    if tg_op = 'UPDATE' and (new.rel_type_id <> old.rel_type_id or new.code <> old.code) then
        raise exception 'the code and the relationship type of an attribute cannot change: attribute %', old.code
            using errcode = 'CMD01';
    end if;
    retyped := tg_op = 'UPDATE'
               and (new.data_type, new.enum_values, new.lookup_list_id)
                   is distinct from (old.data_type, old.enum_values, old.lookup_list_id);
    if retyped or (new.is_required and (tg_op = 'INSERT' or not old.is_required)) then
        lock table ci_rel in share mode;
    end if;
    if retyped then
        select count(*), string_agg(b.what, ', ' order by b.what) filter (where b.rn <= 3) into n, names
        from (select concat(s.name, ' to ', t.name) as what, row_number() over (order by s.name, t.name) as rn
              from ci_rel r join ci s on s.id = r.source_ci_id join ci t on t.id = r.target_ci_id
              where r.rel_type_id = new.rel_type_id and r.deleted_at is null and r.attrs ? new.code
                and not attr_value_ok(new.data_type, new.enum_values, null, r.attrs -> new.code,
                                      new.lookup_list_id)) b;
        if n > 0 then
            raise exception '% live relationship(s) have a value of % that does not fit the new type %: %', n,
                new.code, new.data_type, names using errcode = 'CMD01';
        end if;
    end if;
    if new.is_required and (tg_op = 'INSERT' or not old.is_required) then
        select count(*), string_agg(b.what, ', ' order by b.what) filter (where b.rn <= 3) into n, names
        from (select concat(s.name, ' to ', t.name) as what, row_number() over (order by s.name, t.name) as rn
              from ci_rel r join ci s on s.id = r.source_ci_id join ci t on t.id = r.target_ci_id
              where r.rel_type_id = new.rel_type_id and r.deleted_at is null and not r.attrs ? new.code) b;
        if n > 0 then
            raise exception '% live relationship(s) have no value for %, so it cannot be required: give them a '
                            'value first: %', n, new.code, names using errcode = 'CMD01';
        end if;
    end if;
    return new;
end $$;

-- Triggers of one event run in name order: the administrator check first, the history last (as migration 0019).
create trigger rel_attr_def_0_admin before insert or update or delete on rel_attr_def
    for each row execute function trg_metamodel_admin();
create trigger rel_attr_def_1_rules before insert or update on rel_attr_def
    for each row execute function trg_rel_attr_def_rules();
create trigger rel_attr_def_9_history after insert or update or delete on rel_attr_def
    for each row execute function trg_metamodel_history();

-- Replaces cmdb.trg_lookup_delete of migration 0020: a list that an attribute of a relationship type uses cannot be
-- deleted either. Otherwise the same.
-- A value is never deleted (its items keep it); a list is deleted only when no attribute uses it.
create or replace function trg_lookup_delete() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    used text;
begin
    if tg_table_name = 'lookup_value' then
        -- The values of a list deleted with it go too (on delete cascade): only a value deleted alone is refused.
        if exists (select 1 from catalog.lookup_list where id = old.list_id) then
            raise exception 'a value is never deleted: make it inactive' using errcode = 'CMD01';
        end if;
        return old;
    end if;
    select string_agg(u.item, ', ' order by u.item) into used
    from (select k.code || '.' || a.code as item
          from attr_def a join ci_class k on k.id = a.class_id where a.lookup_list_id = old.id
          union all
          select t.code || '.' || d.code
          from rel_attr_def d join rel_type t on t.id = d.rel_type_id where d.lookup_list_id = old.id) u;
    if used is not null then
        raise exception 'the list % is used by the attribute(s) %: change them first', old.code, used
            using errcode = 'CMD01';
    end if;
    -- Its values go with it (on delete cascade) after the list is gone: their history (trg_catalog_history) takes the
    -- code of the list from this setting of the transaction.
    perform set_config('catalog.deleted_list_' || old.id, old.code, true);
    return old;
end $$;

-- 4. Reading the definitions -----------------------------------------------------------------------------------------

-- An attribute of a relationship type as the metamodel API gives it (the shape of an attribute of a class; a
-- relationship attribute refers to no class).
create function metamodel_rel_attribute(p_type smallint, p_code text) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select jsonb_build_object(
        'code', d.code, 'label', d.label, 'data_type', d.data_type, 'enum_values', to_jsonb(d.enum_values),
        'ref_class', null, 'is_required', d.is_required, 'help_text', d.help_text, 'lookup_list', l.code)
    from rel_attr_def d
    left join catalog.lookup_list l on l.id = d.lookup_list_id
    where d.rel_type_id = p_type and d.code = p_code
$$;

-- Replaces cmdb.metamodel_rel_type of migration 0019: the attributes of the type (`attributes`, by code). Otherwise
-- the same. A relationship type as the API gives it, with its number of live relationships (as the caller, like the
-- items).
create or replace function metamodel_rel_type(p_id smallint) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select jsonb_build_object(
        'code', t.code, 'forward_label', t.forward_label, 'reverse_label', t.reverse_label,
        'impact_flows', t.impact_flows, 'provider_mode', t.provider_mode, 'is_symmetric', t.is_symmetric,
        'is_containment', t.is_containment,
        'relationships', (select count(*) from ci_rel r where r.rel_type_id = t.id and r.deleted_at is null),
        'attributes', (select coalesce(jsonb_agg(metamodel_rel_attribute(d.rel_type_id, d.code) order by d.code),
                                       '[]'::jsonb)
                       from rel_attr_def d where d.rel_type_id = t.id))
    from rel_type t
    where t.id = p_id
$$;

-- The attributes of a relationship type for a form (the shape of `GET /classes/{code}/attributes`): a lookup gives
-- the values of its list, inactive ones too (a relationship may still have one). By code.
create function rel_attributes(p_type smallint) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select coalesce(jsonb_agg(jsonb_build_object(
        'code', d.code, 'label', d.label, 'data_type', d.data_type, 'enum_values', to_jsonb(d.enum_values),
        'ref_class', null, 'is_required', d.is_required, 'help_text', d.help_text, 'lookup_list', l.code,
        'lookup_values', case when l.id is not null then
            (select coalesce(jsonb_agg(jsonb_build_object('code', v.code, 'label', v.label, 'active', v.active)
                                       order by v.sort_order, v.label, v.code), '[]'::jsonb)
             from catalog.lookup_value v where v.list_id = l.id) end)
        order by d.code), '[]'::jsonb)
    from rel_attr_def d
    left join catalog.lookup_list l on l.id = d.lookup_list_id
    where d.rel_type_id = p_type
$$;

-- 5. Changing the definitions --------------------------------------------------------------------------------------
-- As the functions of migration 0019: the caller first (CMD03), then the input (CMD01), then the write. A code that
-- exists already raises unique_violation (409). An unknown relationship type or attribute: null (404).

-- Check the type of a relationship attribute and its lists; return the id of its lookup list. Every type of an
-- attribute of a class, except `ci_ref`.
create function metamodel_check_rel_attr_type(p_type text, p_enum text[], p_list text) returns smallint
language plpgsql stable set search_path = cmdb, public as $$
begin
    if p_type = 'ci_ref' then
        raise exception 'an attribute of a relationship cannot refer to an item: link the item with a relationship'
            using errcode = 'CMD01';
    end if;
    perform metamodel_check_type(p_type, p_enum, null);
    return metamodel_check_list(p_type, p_list);
end $$;

-- Add an attribute to the relationship type p_type: p_attr has code, label, data_type, enum_values, lookup_list,
-- is_required and help_text. A required attribute is refused while live relationships of the type exist without a
-- value (the trigger checks it). Null when the type does not exist.
create function metamodel_create_rel_attribute(p_type text, p_attr jsonb)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    t rel_type;
    v_code text := p_attr ->> 'code';
    v_type text := p_attr ->> 'data_type';
    v_enum text[] := metamodel_text_array(p_attr -> 'enum_values');
    v_list smallint;
begin
    perform metamodel_check_admin();
    select * into t from rel_type where code = p_type;
    if t.id is null then
        return null;
    end if;
    perform metamodel_check_code(v_code);
    if v_code in ('source_class', 'source_name', 'rel_type', 'target_class', 'target_name') then
        raise exception 'the code % is reserved: it is a column of the CSV import of relationships', v_code
            using errcode = 'CMD01';
    end if;
    perform metamodel_check_label(p_attr ->> 'label');
    v_list := metamodel_check_rel_attr_type(v_type, v_enum, p_attr ->> 'lookup_list');
    if exists (select 1 from rel_attr_def where rel_type_id = t.id and code = v_code) then
        raise exception 'relationship type % has an attribute % already', t.code, v_code
            using errcode = 'unique_violation';
    end if;
    insert into rel_attr_def (rel_type_id, code, label, data_type, enum_values, lookup_list_id, is_required,
                              help_text)
    values (t.id, v_code, btrim(p_attr ->> 'label'), v_type, v_enum, v_list,
            coalesce((p_attr ->> 'is_required')::boolean, false), nullif(btrim(p_attr ->> 'help_text'), ''));
    return metamodel_rel_attribute(t.id, v_code);
end $$;

-- Change an attribute of the relationship type p_type: the keys of p_changes that are present, among label,
-- data_type, enum_values, lookup_list, is_required and help_text. A new type that is not enum (or lookup) drops the
-- list of values (or the list) unless they are given. Null when the type or the attribute does not exist.
create function metamodel_update_rel_attribute(p_type text, p_code text, p_changes jsonb)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    t rel_type;
    d rel_attr_def;
    v_type text;
    v_enum text[];
    v_list_code text;
    v_list smallint;
begin
    perform metamodel_check_admin();
    select * into t from rel_type where code = p_type;
    if t.id is null then
        return null;
    end if;
    select * into d from rel_attr_def where rel_type_id = t.id and code = p_code for update;
    if d.rel_type_id is null then
        return null;
    end if;
    if p_changes ? 'label' then
        perform metamodel_check_label(p_changes ->> 'label');
    end if;
    v_type := coalesce(p_changes ->> 'data_type', d.data_type);
    v_enum := case when p_changes ? 'enum_values' then metamodel_text_array(p_changes -> 'enum_values')
                   when v_type = 'enum' then d.enum_values end;
    v_list_code := case when p_changes ? 'lookup_list' then p_changes ->> 'lookup_list'
                        when v_type = 'lookup'
                        then (select l.code from catalog.lookup_list l where l.id = d.lookup_list_id) end;
    v_list := metamodel_check_rel_attr_type(v_type, v_enum, v_list_code);
    update rel_attr_def set
        label = case when p_changes ? 'label' then btrim(p_changes ->> 'label') else label end,
        data_type = v_type,
        enum_values = v_enum,
        lookup_list_id = v_list,
        is_required = coalesce((p_changes ->> 'is_required')::boolean, is_required),
        help_text = case when p_changes ? 'help_text' then nullif(btrim(p_changes ->> 'help_text'), '')
                         else help_text end
    where rel_type_id = t.id and code = p_code;
    return metamodel_rel_attribute(t.id, p_code);
end $$;

-- 6. CSV import of relationships ---------------------------------------------------------------------------------

-- What a CSV cell must be for an attribute of type p_type, in words, for the messages of an import.
create function csv_expected(p_type text, p_enum text[], p_list smallint) returns text
language sql stable set search_path = cmdb, public as $$
    select case p_type
        when 'int' then 'a whole number'
        when 'decimal' then 'a number'
        when 'bool' then 'yes or no'
        when 'date' then 'a date (YYYY-MM-DD)'
        when 'timestamp' then 'a date and time (YYYY-MM-DDTHH:MM:SSZ)'
        when 'ip' then 'an IP address'
        when 'cidr' then 'a network (for example 10.0.0.0/24)'
        when 'mac' then 'a MAC address'
        when 'json' then 'valid JSON'
        when 'enum' then 'one of: ' || array_to_string(p_enum, ', ')
        when 'lookup' then format('a value of the list "%s" (its code or its label)',
                                  (select l.label from catalog.lookup_list l where l.id = p_list))
        when 'url' then 'a web address that starts with http:// or https://'
        when 'email' then 'an email address'
        when 'phone' then 'a phone number in international format (for example +33 1 23 45 67 89)'
        when 'duration' then 'a duration in ISO 8601 format (for example PT4H or P2D)'
        when 'markdown' then 'a text of at most 20,000 characters'
        else 'valid' end
$$;

-- A step of import_relationships() on its temp table `imp_rel`: the cells of each row to attribute values (`attrs`).
-- An unknown attribute, and a value that does not fit its type, are added to the row's messages. With
-- p_decimal_comma a decimal number may use a comma.
create function import_relationships_values(p_decimal_comma boolean)
returns void language plpgsql set search_path = cmdb, public as $$
begin
    update imp_rel i set attrs = coalesce(v.attrs, '{}'), messages = i.messages || coalesce(v.errors, '{}')
    from (select x.line,
                 jsonb_object_agg(x.key, x.val) filter (where x.problem is null) as attrs,
                 array_agg(x.problem order by x.key) filter (where x.problem is not null) as errors
          from (select y.line, y.key, y.val,
                       case when y.code is null
                            then format('relationship type "%s" has no attribute "%s"', y.rel_code, y.key)
                            when y.val is null
                                 or not attr_value_ok(y.data_type, y.enum_values, null, y.val, y.lookup_list_id)
                            then format('%s: "%s" is not %s', y.label, y.cell_text,
                                        csv_expected(y.data_type, y.enum_values, y.lookup_list_id))
                       end as problem
                from (select i2.line, i2.rel_code, cell.key, cell.value as cell_text, d.code, d.label, d.data_type,
                             d.enum_values, d.lookup_list_id,
                             case when d.code is null then null
                                  -- A lookup cell: the code of a value, or its label (case ignored).
                                  when d.data_type = 'lookup' then coalesce(
                                      (select to_jsonb(lv.code) from catalog.lookup_value lv
                                       where lv.list_id = d.lookup_list_id
                                         and (lv.code = btrim(cell.value) or lower(lv.label) = lower(btrim(cell.value)))
                                       order by lv.code = btrim(cell.value) desc, lv.code limit 1),
                                      to_jsonb(btrim(cell.value)))
                                  else csv_value(d.data_type, cell.value, p_decimal_comma) end as val
                      from imp_rel i2
                      cross join lateral jsonb_each_text(i2.cells) cell
                      left join rel_attr_def d on d.rel_type_id = i2.rel_type_id and d.code = cell.key
                      where i2.rel_type_id is not null and btrim(cell.value) <> ''
                      offset 0) y) x  -- offset 0: compute csv_value once per cell
          group by x.line) v
    where i.line = v.line;
end $$;

-- Replaces cmdb.import_relationships of migration 0015 (dropped first: a third parameter, with a default): the
-- attributes of the relationships. Each row may give `attrs` (cells by attribute code); a cell is read as for the
-- attributes of items (cmdb.csv_value, a lookup by its code or its label), and with p_decimal_comma a decimal number
-- may use a comma. An unknown attribute, a value that does not fit, or a required attribute missing is an error of the
-- row. A relationship that is already live gets the values given: it is `update` when one changes (with the `link`
-- right and the write scope of a new relationship), else `unchanged`. Otherwise the same.
-- Check, and with p_apply write, relationships from CSV rows: [{"line", "source_class", "source_name", "rel_type",
-- "target_class", "target_name", "attrs", "error"}]. A relationship that is already live, in either direction for a
-- symmetric type, is matched. Returns the outcome of every row.
drop function import_relationships(jsonb, boolean);
create function import_relationships(p_rows jsonb, p_apply boolean, p_decimal_comma boolean default false)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    failed boolean;
begin
    create temp table imp_rel (
        line int primary key, source_class text, source_name text, rel_code text, target_class text,
        target_name text, rel_type_id smallint, is_symmetric boolean, source_id uuid, target_id uuid, rel_id uuid,
        cells jsonb not null default '{}', attrs jsonb not null default '{}', old_attrs jsonb,
        action text, messages text[] not null default '{}'
    ) on commit drop;

    insert into imp_rel (line, source_class, source_name, rel_code, target_class, target_name, rel_type_id,
                         is_symmetric, cells, messages)
    select (r ->> 'line')::int, btrim(r ->> 'source_class'), btrim(r ->> 'source_name'), btrim(r ->> 'rel_type'),
           btrim(r ->> 'target_class'), btrim(r ->> 'target_name'), t.id, t.is_symmetric,
           case when jsonb_typeof(r -> 'attrs') = 'object' then r -> 'attrs' else '{}' end,
           case when r ->> 'error' is not null then array[r ->> 'error'] else '{}' end
           || case when t.id is null then array[format('unknown relationship type "%s"', btrim(r ->> 'rel_type'))]
                   else '{}' end
    from jsonb_array_elements(p_rows) r
    left join rel_type t on t.code = btrim(r ->> 'rel_type');

    perform import_relationships_check();

    perform import_relationships_values(p_decimal_comma);

    -- The values a live relationship has; an empty cell keeps a value.
    update imp_rel i set old_attrs = r.attrs from ci_rel r where r.id = i.rel_id;

    -- Required attributes, once the row is applied: every missing one is named.
    update imp_rel i set messages = i.messages || m.missing
    from (select i2.line, array_agg(format('%s is required', d.label) order by d.code) as missing
          from imp_rel i2 join rel_attr_def d on d.rel_type_id = i2.rel_type_id
          where d.is_required and not (coalesce(i2.old_attrs, '{}') || i2.attrs) ? d.code
          group by i2.line) m
    where i.line = m.line;

    update imp_rel set action = case when cardinality(messages) > 0 then 'error'
                                     when rel_id is null then 'create'
                                     when old_attrs || attrs <> old_attrs then 'update'
                                     else 'unchanged' end;

    -- Rights, once per class: importing, then linking, the class of either end (a new relationship or new values).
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
      and (not (sk.may_import or tk.may_import)
           or (i.action in ('create', 'update') and not (sk.may_link or tk.may_link)));

    -- Write scope (ADR 0017): write access to the organization of one end and read access to the other.
    if not rights.scope_all() then
        update imp_rel i set action = 'error',
            messages = i.messages || 'linking these items needs write access to the organization of one of them and '
                                     'read access to the other'::text
        from ci s, ci t
        where s.id = i.source_id and t.id = i.target_id and i.action in ('create', 'update')
          and not rights.may_link_orgs(s.org_id, t.org_id);
    end if;

    failed := exists (select 1 from imp_rel where action = 'error');
    if p_apply and not failed then
        with made as (
            insert into ci_rel (rel_type_id, source_ci_id, target_ci_id, attrs)
            select rel_type_id, source_id, target_id, attrs from imp_rel where action = 'create' order by line
            returning id, rel_type_id, source_ci_id, target_ci_id)
        update imp_rel i set rel_id = m.id from made m
        where i.action = 'create' and i.rel_type_id = m.rel_type_id and i.source_id = m.source_ci_id
          and i.target_id = m.target_ci_id;
        update ci_rel r set attrs = r.attrs || i.attrs
        from imp_rel i
        where i.action = 'update' and r.id = i.rel_id;
    end if;

    return (select jsonb_build_object(
        'applied', p_apply and not failed,
        'total', count(*),
        'created', count(*) filter (where action = 'create'),
        'updated', count(*) filter (where action = 'update'),
        'unchanged', count(*) filter (where action = 'unchanged'),
        'errors', count(*) filter (where action = 'error'),
        'rows', coalesce(jsonb_agg(jsonb_build_object(
            'line', line, 'action', action, 'id', rel_id,
            'item', concat_ws(' ', source_name, coalesce(t.forward_label, rel_code), target_name),
            'messages', to_jsonb(messages)) order by line), '[]'::jsonb))
    from imp_rel left join rel_type t on t.id = imp_rel.rel_type_id);
end $$;

-- 7. Who reads and writes (ADR 0017) ---------------------------------------------------------------------------------

-- The definitions hold no data of an organization: every signed-in caller reads them, also as cairn_scoped. The
-- policy lets every row through; it is there so that every table cairn_scoped reads has row level security. Writes
-- are granted so that the trigger refuses a non-administrator with a plain message (CMD03), as in migration 0020.
grant select, insert, update on rel_attr_def to cairn_scoped;
alter table rel_attr_def enable row level security;
create policy rel_attr_def_all on rel_attr_def for all to cairn_scoped using (true) with check (true);

-- 8. Seed data -------------------------------------------------------------------------------------------------------

-- The seed comes with Cairn, like the metamodel of migrations 0003 to 0018 written before the history existed: it is
-- not a change of the metamodel, so its history triggers are off while it is written (the version of the metamodel
-- stays 0 until a first change). It is still built-in for cmdb.metamodel_builtin, which looks for an insert with a
-- change set. Lists keep their history (catalog.history), as in migration 0020.
--
-- An administrator may have made a lookup list `protocol` (lists exist since migration 0020) or a relationship type
-- `data_flow` or `cabled_to` (types since migration 0019) before this migration. Such a list is used as it is: its
-- label and its values stay those of the administrator, and no value is added to it. Such a type is used as it is
-- (labels, impact and rules unchanged) and gets the attributes below, when its shape fits them: not a containment and
-- not symmetric, because the attributes name a source and a target side. Otherwise the migration stops with a plain
-- message instead of a duplicate key error.
do $$
declare
    t record;
begin
    for t in select r.code from rel_type r
             where r.code in ('data_flow', 'cabled_to') and (r.is_containment or r.is_symmetric)
             order by r.code loop
        raise exception 'a relationship type % exists already and is a containment or symmetric type, which does not '
                        'fit the attributes this migration adds to it (cmdb.rel_type): rename it, then run the '
                        'migration again', t.code;
    end loop;
end $$;

alter table rel_type disable trigger rel_type_9_history;
alter table rel_rule disable trigger rel_rule_9_history;
alter table rel_attr_def disable trigger rel_attr_def_9_history;

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('protocol', 'Protocol', 'Network protocols of data flows')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('https', 'HTTPS', 10), ('http', 'HTTP', 20), ('tcp', 'TCP', 30), ('udp', 'UDP', 40),
             ('ssh', 'SSH', 50), ('sftp', 'SFTP', 60), ('ldaps', 'LDAPS', 70), ('smtp', 'SMTP', 80))
    as v(code, label, sort_order)
cross join list;

-- The rules go only to a type this migration creates: the rules of a type an administrator made stay theirs.
with created as (
    insert into rel_type (code, forward_label, reverse_label, is_containment, is_symmetric, impact_flows) values
        ('data_flow', 'sends data to', 'receives data from', false, false, 'none'),
        ('cabled_to', 'is cabled to', 'has a cable from', false, false, 'none')
    on conflict (code) do nothing
    returning id, code
)
insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, null
from (values
    ('data_flow', 'application', 'application'),
    ('data_flow', 'application_instance', 'application_instance'),
    ('data_flow', 'application_instance', 'database_instance'),
    ('cabled_to', 'host', 'host')
) as v(rel, source, target)
join created t on t.code = v.rel
join ci_class s on s.code = v.source
join ci_class g on g.code = v.target;

insert into rel_attr_def (rel_type_id, code, label, data_type, enum_values, lookup_list_id, help_text)
select t.id, v.code, v.label, v.data_type, v.enum_values, l.id, v.help_text
from (values
    ('data_flow', 'protocol', 'Protocol', 'lookup', null::text[], 'protocol', null::text),
    ('data_flow', 'port', 'Port', 'int', null, null, 'The port the receiving side listens on, for example 443'),
    ('data_flow', 'direction', 'Direction', 'enum', array['one way', 'both ways'], null,
     'One way: only the source sends data'),
    ('cabled_to', 'source_port', 'Source port', 'string', null, null,
     'The port on the item the cable goes from, for example eth0'),
    ('cabled_to', 'target_port', 'Target port', 'string', null, null,
     'The port on the item the cable goes to, for example Gi1/0/12'),
    ('cabled_to', 'cable', 'Cable label', 'string', null, null, null)
) as v(rel, code, label, data_type, enum_values, list, help_text)
join rel_type t on t.code = v.rel
left join catalog.lookup_list l on l.code = v.list;

alter table rel_type enable trigger rel_type_9_history;
alter table rel_rule enable trigger rel_rule_9_history;
alter table rel_attr_def enable trigger rel_attr_def_9_history;

-- Values written before this migration were never checked: refuse to go on while a live relationship has values its
-- type does not allow, so that the next change of it does not fail on an old value.
do $$
declare
    n bigint;
    found text;
begin
    with bad as (
        select r.id, t.code as rel_type, a.key
        from cmdb.ci_rel r
        join cmdb.rel_type t on t.id = r.rel_type_id
        cross join lateral jsonb_each(r.attrs) a
        where r.deleted_at is null and r.attrs <> '{}'::jsonb
          and not exists (select 1 from cmdb.rel_attr_def d
                          where d.rel_type_id = r.rel_type_id and d.code = a.key
                            and cmdb.attr_value_ok(d.data_type, d.enum_values, null, a.value, d.lookup_list_id))
    )
    select (select count(distinct id) from bad),
           (select string_agg(format('%s (attribute %s)', x.rel_type, x.key), ', ' order by x.rel_type, x.key)
            from (select distinct b.rel_type, b.key from bad b order by b.rel_type, b.key limit 3) x)
    into n, found;
    if n > 0 then
        raise exception '% live relationship(s) have attributes their type does not define, or values it does not '
                        'allow (cmdb.ci_rel.attrs), for example: %. Remove them, then run the migration again',
                        n, found;
    end if;
end $$;
