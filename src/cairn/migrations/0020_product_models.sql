-- Lookup lists, product models (manufacturer, model) and end-of-life dates (roadmap 3.2, ADR 0021).
--
-- Lookup lists: lists of values that administrators edit as data (`catalog.lookup_list`, `catalog.lookup_value`),
-- such as the OS families. A new attribute type `lookup` takes its values from one list (`attr_def.lookup_list_id`);
-- the stored value is the code of the value. A value is never deleted: it becomes inactive. Forms no longer offer an
-- inactive value, but the items that have it stay valid. Codes never change; labels may.
--
-- Product models (docs/data-model.md principle 3, "the model is not the instance"): `catalog.manufacturer` and
-- `catalog.product_model` (manufacturer, name, version, kind, end of sale, end of support, end of extended support).
-- A CI points to its product model with a real column of the CI supertable, `cmdb.ci.product_model_id`, and a host to
-- its operating system with `cmdb.ci.os_model_id` (principle 2: common fields are real columns; the reference schema
-- has `ci.model_id`). Which kinds of model each class takes, in each of the two fields, is data too:
-- `catalog.class_model_rule`, inherited down the class tree like the relationship rules. The kind of a model never
-- changes, so a rule checked when a CI points to a model stays true.
--
-- End of life: the end of support of a CI is the earliest end of support of its two models. Its status
-- (`cmdb.eol_status`) is `ended` when that date has passed, `ending_soon` within 180 days, `supported` after, and
-- `unknown` without a date.
--
-- Tenancy (ADR 0017): lists, manufacturers, product models and rules hold no data of an organization: every role
-- reads them, also as cairn_scoped. Administrators change the lists and the rules; administrators and importers
-- change manufacturers and product models (CMD03 for the others). The end of support of the CIs follows the read
-- scope of the caller, as the CIs.
--
-- History: every change of a list, a value, a manufacturer, a product model or a rule goes to
-- `catalog.history`, with the change set of the transaction (null for a migration). A CI that changes its models
-- gets a version, as for any column.
--
-- CSV import: the columns `product_model` and `os` name a model as `manufacturer/model` or
-- `manufacturer/model/version`. So the attribute codes `product_model` and `os` are reserved.
--
-- Replaces (same signatures, each from its latest definition): cmdb.trg_ci_validate, cmdb.import_cis_check,
-- cmdb.trg_attr_def_rules, cmdb.metamodel_fill, cmdb.metamodel_attribute, cmdb.metamodel_check_type,
-- cmdb.metamodel_create_attribute, cmdb.metamodel_update_attribute and cmdb.metamodel_row of migration 0019,
-- cmdb.import_cis of migration 0017, and the view cmdb.class_attr_effective of migration 0002 (one more column).
-- cmdb.attr_value_ok of migration 0019 is dropped and created again with a fifth parameter (the list of a `lookup`),
-- which has a default: calls with four arguments keep working.
--
-- Undo: alter table cmdb.ci drop column product_model_id, drop column os_model_id; change the attributes of type
-- lookup to another type; drop the tables catalog.history, catalog.class_model_rule, catalog.product_model,
-- catalog.manufacturer, then (after alter table cmdb.attr_def drop column lookup_list_id) catalog.lookup_value and
-- catalog.lookup_list, and the schema catalog; drop the new functions; create the functions and the view above of
-- migrations 0002, 0017 and 0019 again; put back the data type check and drop attr_def_code_not_model. The models
-- of the CIs, the lists and their history are lost.
set local search_path = cmdb, public;

-- Its own schema, owned by the cmdb module like `metamodel` and `rights`: the schema `cmdb` keeps the tables of the
-- data model.
create schema catalog;
grant usage on schema catalog to cairn_scoped;

-- 1. Lookup lists ----------------------------------------------------------------------------------------------------

create table catalog.lookup_list (
    id          smallint generated always as identity primary key,
    code        text not null unique check (code ~ '^[a-z][a-z0-9_]*$' and char_length(code) <= 50),
    label       text not null check (btrim(label) <> '' and char_length(label) <= 200),
    description text check (char_length(description) <= 2000)
);
comment on table catalog.lookup_list is
    'Lists of values that administrators edit (ADR 0021); an attribute of type lookup takes its values from one';

create table catalog.lookup_value (
    list_id    smallint not null references catalog.lookup_list on delete cascade,
    code       text not null check (code ~ '^[a-z0-9][a-z0-9_.-]*$' and char_length(code) <= 50),
    label      text not null check (btrim(label) <> '' and char_length(label) <= 200),
    active     boolean not null default true,
    sort_order int not null default 100,
    primary key (list_id, code)
);
comment on table catalog.lookup_value is
    'The values of a list. Never deleted: an inactive value is not offered any more, the items that have it stay valid';

-- The codes `product_model` and `os` are columns of the CSV import (section 6): an attribute with one of these codes
-- could never be imported.
do $$
begin
    if exists (select 1 from cmdb.attr_def where code in ('product_model', 'os')) then
        raise exception 'an attribute has the code "product_model" or "os", now reserved for the product models of a '
                        'CI: rename it (cmdb.attr_def) and run the migration again';
    end if;
end $$;
alter table attr_def add constraint attr_def_code_not_model check (code not in ('product_model', 'os'));

alter table attr_def drop constraint attr_def_data_type_check;
alter table attr_def add constraint attr_def_data_type_check check (data_type in
    ('string', 'text', 'int', 'decimal', 'bool', 'date', 'timestamp', 'enum', 'ip', 'cidr', 'mac', 'ci_ref', 'json',
     'url', 'email', 'phone', 'duration', 'markdown', 'lookup'));
alter table attr_def add column lookup_list_id smallint references catalog.lookup_list;
alter table attr_def add constraint attr_def_lookup_list check ((data_type = 'lookup') = (lookup_list_id is not null));
comment on column attr_def.lookup_list_id is 'For an attribute of type lookup: the list of its values';

-- Replaces the view of migration 0002: one more column, lookup_list_id (at the end). It keeps running with the rights
-- of the caller (migration 0016).
create or replace view class_attr_effective with (security_invoker = true) as
select c.id as class_id, c.code as class_code, a.code, a.label, a.data_type, a.enum_values,
       a.ref_class_id, a.is_required, a.class_id as defined_on, a.lookup_list_id
from ci_class c
join ci_class anc on anc.path @> c.path
join attr_def a on a.class_id = anc.id;

-- Replaces cmdb.attr_value_ok of migration 0019 (dropped first: one more parameter, with a default): the type lookup,
-- whose value is the code of a value of the list p_list, active or not. Otherwise the same. Does a JSON value fit an
-- attribute definition?
-- The web UI checks the types with the same rules (ui/src/app/edit.ts). `ws` is the white space of `\s` in
-- JavaScript, written out: the `\s` of PostgreSQL follows the locale and may miss U+00A0 or U+2028.
drop function attr_value_ok(text, text[], smallint, jsonb);
create function attr_value_ok(p_type text, p_enum text[], p_ref smallint, p_value jsonb, p_list smallint default null)
returns boolean language plpgsql stable set search_path = cmdb, public as $$
declare
    kind text := jsonb_typeof(p_value);
    txt  text := p_value #>> '{}';
    ws   constant text := '\u0009-\u000d\u0020\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff';
begin
    case p_type
        when 'string', 'text' then return kind = 'string';
        -- At most 20,000 characters: the web UI renders it on every view.
        when 'markdown' then return kind = 'string' and length(txt) <= 20000;
        when 'int' then return kind = 'number' and (txt::numeric) = trunc(txt::numeric);
        when 'decimal' then return kind = 'number';
        when 'bool' then return kind = 'boolean';
        when 'json' then return kind <> 'null';
        when 'enum' then return kind = 'string' and txt = any (p_enum);
        -- The code of a value of the list; an inactive value stays valid (it is only not offered any more).
        when 'lookup' then
            return kind = 'string'
                   and exists (select 1 from catalog.lookup_value v where v.list_id = p_list and v.code = txt);
        when 'date' then return kind = 'string' and txt ~ '^\d{4}-\d{2}-\d{2}$' and txt::date is not null;
        when 'timestamp' then return kind = 'string' and txt ~ '^\d{4}-\d{2}-\d{2}[T ]' and txt::timestamptz is not null;
        when 'ip' then return kind = 'string' and txt !~ '/' and txt::inet is not null;
        when 'cidr' then return kind = 'string' and txt::cidr is not null;
        when 'mac' then return kind = 'string' and txt::macaddr is not null;
        when 'ci_ref' then
            return kind = 'string' and exists (
                select 1 from ci t join ci_class tc on tc.id = t.class_id
                where t.id = txt::uuid and t.deleted_at is null
                  and (p_ref is null or tc.path <@ (select path from ci_class where id = p_ref)));
        -- A web address: http or https, a host, no space or control character, no user name before the host.
        when 'url' then
            return kind = 'string' and length(txt) <= 2048 and txt !~ '[\u0001-\u001f\u007f-\u009f]'
                   and txt ~* ('^https?://[^/?#@' || ws || ']+([/?#][^' || ws || ']*)?$');
        -- An email address, as browsers check it (HTML, input type=email).
        when 'email' then
            return kind = 'string' and length(txt) <= 254
                   and txt ~ ('^[A-Za-z0-9.!#$%&''*+/=?^_`{|}~-]+'
                              '@[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*$');
        -- A phone number in international format (E.164 with spaces, dots, dashes or brackets): +, then 7 to 15 digits.
        when 'phone' then
            return kind = 'string' and txt ~ '^\+[1-9][0-9 ().-]*[0-9]$'
                   and length(regexp_replace(txt, '[^0-9]', '', 'g')) between 7 and 15;
        -- An ISO 8601 duration: P1Y2M3D, P2W, PT4H30M, PT0.5S. At least one part; T only before a time part.
        when 'duration' then
            return kind = 'string' and txt ~ '^P(\d+Y)?(\d+M)?(\d+W)?(\d+D)?(T(\d+H)?(\d+M)?(\d+([.,]\d+)?S)?)?$'
                   and txt !~ '^PT?$' and txt !~ 'T$';
        else return false;
    end case;
exception when others then
    return false;
end $$;

-- Replaces cmdb.trg_ci_validate of migration 0019: the list of a lookup attribute goes to attr_value_ok. Otherwise the
-- same. Integrity guard of CIs: concrete class, not deprecated for a new item, attributes defined by the class and
-- well typed, required attributes present.
create or replace function trg_ci_validate() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    cls ci_class;
    bad text;
begin
    select * into cls from ci_class where id = new.class_id;
    if cls.is_abstract then
        raise exception 'class % is abstract and cannot be instantiated', cls.code using errcode = 'CMD01';
    end if;
    if tg_op = 'INSERT' and exists (select 1 from ci_class d where d.path @> cls.path and d.deprecated) then
        raise exception 'class % is deprecated: no new items can be created in it', cls.code using errcode = 'CMD01';
    end if;
    if tg_op = 'UPDATE' and new.class_id <> old.class_id then
        raise exception 'the class of a CI cannot change' using errcode = 'CMD01';
    end if;
    select string_agg(k, ', ' order by k) into bad
    from jsonb_object_keys(new.attrs) k
    where not exists (select 1 from class_attr_effective e where e.class_id = new.class_id and e.code = k);
    if bad is not null then
        raise exception 'class % does not define attribute(s): %', cls.code, bad using errcode = 'CMD01';
    end if;
    select string_agg(e.code || ' (expected ' || e.data_type || ')', ', ' order by e.code) into bad
    from class_attr_effective e
    join jsonb_each(new.attrs) a on a.key = e.code
    where e.class_id = new.class_id
      and not attr_value_ok(e.data_type, e.enum_values, e.ref_class_id, a.value, e.lookup_list_id);
    if bad is not null then
        raise exception 'wrong value type for attribute(s): %', bad using errcode = 'CMD01';
    end if;
    select string_agg(e.code, ', ' order by e.code) into bad
    from class_attr_effective e
    where e.class_id = new.class_id and e.is_required and not new.attrs ? e.code;
    if bad is not null then
        raise exception 'class % requires attribute(s): %', cls.code, bad using errcode = 'CMD01';
    end if;
    return new;
end $$;

-- Replaces cmdb.trg_attr_def_rules of migration 0019: a change of the list of a lookup attribute is a change of type
-- (every live value must be in the new list). Otherwise the same.
-- The code and the class of an attribute never change, and a code is defined once along a branch of the class tree.
-- A new type (or list of values, or class of a reference, or lookup list) must fit every live value; an attribute
-- becomes required only when every live item of the class (and its subclasses) has a value. Up to 3 items are named.
-- Before counting, `lock table ci in share mode` waits for the transactions that write items and holds new writes
-- until this one ends (ADR 0020), so an item written at the same time cannot slip past the count.
create or replace function trg_attr_def_rules() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    cls ci_class;
    other text;
    n bigint;
    names text;
    retyped boolean;
begin
    if tg_op = 'UPDATE' and (new.class_id <> old.class_id or new.code <> old.code) then
        raise exception 'the code and the class of an attribute cannot change: attribute %', old.code
            using errcode = 'CMD01';
    end if;
    select * into cls from ci_class where id = new.class_id;
    if tg_op = 'INSERT' then
        select k.code into other
        from attr_def a join ci_class k on k.id = a.class_id
        where a.code = new.code and (k.path @> cls.path or k.path <@ cls.path)
        limit 1;
        if other is not null then
            raise exception 'attribute % is already defined on class %, above or below class %', new.code, other,
                cls.code using errcode = 'CMD01';
        end if;
    end if;
    retyped := tg_op = 'UPDATE'
               and (new.data_type, new.enum_values, new.ref_class_id, new.lookup_list_id)
                   is distinct from (old.data_type, old.enum_values, old.ref_class_id, old.lookup_list_id);
    if retyped or (new.is_required and (tg_op = 'INSERT' or not old.is_required)) then
        lock table ci in share mode;
    end if;
    if retyped then
        select count(*), string_agg(b.name, ', ' order by b.name) filter (where b.rn <= 3) into n, names
        from (select c.name, row_number() over (order by c.name) as rn
              from ci c join ci_class k on k.id = c.class_id
              where k.path <@ cls.path and c.deleted_at is null and c.attrs ? new.code
                and not attr_value_ok(new.data_type, new.enum_values, new.ref_class_id, c.attrs -> new.code,
                                      new.lookup_list_id)) b;
        if n > 0 then
            raise exception '% live item(s) have a value of % that does not fit the new type %: %', n, new.code,
                new.data_type, names using errcode = 'CMD01';
        end if;
    end if;
    if new.is_required and (tg_op = 'INSERT' or not old.is_required) then
        select count(*), string_agg(b.name, ', ' order by b.name) filter (where b.rn <= 3) into n, names
        from (select c.name, row_number() over (order by c.name) as rn
              from ci c join ci_class k on k.id = c.class_id
              where k.path <@ cls.path and c.deleted_at is null and not c.attrs ? new.code) b;
        if n > 0 then
            raise exception '% live item(s) have no value for %, so it cannot be required: give a value to fill them, '
                            'or fill them first: %', n, new.code, names using errcode = 'CMD01';
        end if;
    end if;
    return new;
end $$;

-- Replaces cmdb.metamodel_fill of migration 0019: the list of a lookup attribute goes to attr_value_ok. Otherwise the
-- same. Give p_value to every live item of the class p_class_id (and its subclasses) that has no value for p_code, so
-- the attribute can become required. Each item gets a new version in the change set of the transaction. Nothing when
-- p_value is null. The lock (share row exclusive: share mode, and only one at a time, so two fills do not deadlock)
-- holds new items until the transaction ends, so none is left without a value when the attribute becomes required.
create or replace function metamodel_fill(p_class_id smallint, p_code text, p_value jsonb) returns void
language plpgsql set search_path = cmdb, public as $$
declare
    a attr_def;
begin
    if p_value is null or p_value = 'null'::jsonb then
        return;
    end if;
    select * into a from attr_def where class_id = p_class_id and code = p_code;
    if not attr_value_ok(a.data_type, a.enum_values, a.ref_class_id, p_value, a.lookup_list_id) then
        raise exception 'the value to fill is not a valid % value', a.data_type using errcode = 'CMD01';
    end if;
    lock table ci in share row exclusive mode;
    update ci c set attrs = c.attrs || jsonb_build_object(p_code, p_value)
    where c.deleted_at is null and not c.attrs ? p_code
      and c.class_id in (select k.id from ci_class k
                         where k.path <@ (select path from ci_class where id = p_class_id));
end $$;

-- Replaces cmdb.metamodel_attribute of migration 0019: the code of the list of a lookup attribute (`lookup_list`,
-- null for other types). Otherwise the same. An attribute as the API gives it.
create or replace function metamodel_attribute(p_class_id smallint, p_code text) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select jsonb_build_object(
        'code', a.code, 'label', a.label, 'data_type', a.data_type, 'enum_values', to_jsonb(a.enum_values),
        'ref_class', rc.code, 'is_required', a.is_required, 'help_text', a.help_text, 'lookup_list', l.code)
    from attr_def a
    left join ci_class rc on rc.id = a.ref_class_id
    left join catalog.lookup_list l on l.id = a.lookup_list_id
    where a.class_id = p_class_id and a.code = p_code
$$;

-- Replaces cmdb.metamodel_row of migration 0019: an attribute names its lookup list. Otherwise the same.
-- A row of a metamodel table as JSON, with the codes of the classes, types and lists it refers to, for the history.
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
        when 'rel_type' then r - 'id'
        else jsonb_build_object(
            'rel_type', (select to_jsonb(t.code) from rel_type t where t.id = (r ->> 'rel_type_id')::smallint),
            'source_class', (select to_jsonb(k.code) from ci_class k where k.id = (r ->> 'source_class_id')::smallint),
            'target_class', (select to_jsonb(k.code) from ci_class k where k.id = (r ->> 'target_class_id')::smallint),
            'max_targets', r -> 'max_targets', 'impact_flows', r -> 'impact_flows')
    end
$$;

-- Replaces cmdb.metamodel_check_type of migration 0019: the type lookup is known (its list is checked by
-- metamodel_check_list). Otherwise the same.
-- Check the type of an attribute, its list of values and the class of a reference; return the id of that class.
create or replace function metamodel_check_type(p_type text, p_enum text[], p_ref text) returns smallint
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_ref smallint;
begin
    if p_type is null or p_type not in ('string', 'text', 'markdown', 'int', 'decimal', 'bool', 'date', 'timestamp',
                                        'enum', 'ip', 'cidr', 'mac', 'ci_ref', 'json', 'url', 'email', 'phone',
                                        'duration', 'lookup') then
        raise exception 'unknown attribute type "%"', coalesce(p_type, '') using errcode = 'CMD01';
    end if;
    if p_type = 'enum' then
        if coalesce(cardinality(p_enum), 0) = 0 then
            raise exception 'a list of values needs at least one value' using errcode = 'CMD01';
        end if;
        if exists (select 1 from unnest(p_enum) v where coalesce(btrim(v), '') = '') then
            raise exception 'a value of the list is empty' using errcode = 'CMD01';
        end if;
        if (select count(distinct v) from unnest(p_enum) v) <> cardinality(p_enum) then
            raise exception 'the list has the same value twice' using errcode = 'CMD01';
        end if;
    elsif p_enum is not null then
        raise exception 'only an attribute of type enum has a list of values' using errcode = 'CMD01';
    end if;
    if p_ref is not null then
        if p_type <> 'ci_ref' then
            raise exception 'only an attribute of type ci_ref refers to a class' using errcode = 'CMD01';
        end if;
        select id into v_ref from ci_class where code = p_ref;
        if v_ref is null then
            raise exception 'unknown class "%"', p_ref using errcode = 'CMD01';
        end if;
    end if;
    return v_ref;
end $$;

-- Check the lookup list of an attribute of type p_type: required for a lookup, refused for other types. Return its id.
create function metamodel_check_list(p_type text, p_list text) returns smallint
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_list smallint;
begin
    if p_type = 'lookup' then
        if p_list is null then
            raise exception 'an attribute of type lookup needs a list (lookup_list)' using errcode = 'CMD01';
        end if;
        select id into v_list from catalog.lookup_list where code = p_list;
        if v_list is null then
            raise exception 'unknown list "%"', p_list using errcode = 'CMD01';
        end if;
    elsif p_list is not null then
        raise exception 'only an attribute of type lookup takes its values from a list' using errcode = 'CMD01';
    end if;
    return v_list;
end $$;

-- Replaces cmdb.metamodel_create_attribute of migration 0019: the list of a lookup attribute (`lookup_list` in
-- p_attr), and the codes `product_model` and `os` are reserved. Otherwise the same.
-- Add an attribute to class p_class: p_attr has code, label, data_type, enum_values, ref_class, lookup_list,
-- is_required, help_text and fill_value. When it is required and live items of the class have no value, fill_value is
-- given to them first (else the trigger refuses). Null when the class does not exist.
create or replace function metamodel_create_attribute(p_class text, p_attr jsonb)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    k ci_class;
    v_code text := p_attr ->> 'code';
    v_type text := p_attr ->> 'data_type';
    v_enum text[] := metamodel_text_array(p_attr -> 'enum_values');
    v_required boolean := coalesce((p_attr ->> 'is_required')::boolean, false);
    v_fill jsonb := nullif(p_attr -> 'fill_value', 'null'::jsonb);
    v_ref smallint;
    v_list smallint;
    v_other text;
begin
    perform metamodel_check_admin();
    select * into k from ci_class where code = p_class;
    if k.id is null then
        return null;
    end if;
    perform metamodel_check_code(v_code);
    if v_code in ('class', 'name', 'lifecycle', 'organization', 'criticality', 'product_model', 'os') then
        raise exception 'the code % is reserved: it is a column of every item', v_code using errcode = 'CMD01';
    end if;
    perform metamodel_check_label(p_attr ->> 'label');
    v_ref := metamodel_check_type(v_type, v_enum, p_attr ->> 'ref_class');
    v_list := metamodel_check_list(v_type, p_attr ->> 'lookup_list');
    select c.code into v_other
    from attr_def a join ci_class c on c.id = a.class_id
    where a.code = v_code and (c.path @> k.path or c.path <@ k.path)
    limit 1;
    if v_other = k.code then
        raise exception 'class % has an attribute % already', k.code, v_code using errcode = 'unique_violation';
    elsif v_other is not null then
        raise exception 'attribute % is already defined on class %, above or below class %', v_code, v_other, k.code
            using errcode = 'CMD01';
    end if;
    if v_fill is not null and not v_required then
        raise exception 'a value to fill is only used when the attribute is required' using errcode = 'CMD01';
    end if;
    insert into attr_def (class_id, code, label, data_type, enum_values, ref_class_id, is_required, help_text,
                          lookup_list_id)
    values (k.id, v_code, btrim(p_attr ->> 'label'), v_type, v_enum, v_ref, v_required and v_fill is null,
            nullif(btrim(p_attr ->> 'help_text'), ''), v_list);
    if v_required and v_fill is not null then
        perform metamodel_fill(k.id, v_code, v_fill);
        update attr_def set is_required = true where class_id = k.id and code = v_code;
    end if;
    return metamodel_attribute(k.id, v_code);
end $$;

-- Replaces cmdb.metamodel_update_attribute of migration 0019: the list of a lookup attribute (`lookup_list`). A new
-- type that is not lookup drops the list unless it is given. Otherwise the same.
-- Change an attribute of class p_class (defined on that class, not inherited): the keys of p_changes that are present,
-- among label, data_type, enum_values, ref_class, lookup_list, is_required, help_text and fill_value. A new type that
-- is not enum (or ci_ref, or lookup) drops the list of values (or the class, or the list) unless they are given. Null
-- when the class or the attribute does not exist.
create or replace function metamodel_update_attribute(p_class text, p_code text, p_changes jsonb)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    k ci_class;
    a attr_def;
    v_type text;
    v_enum text[];
    v_ref_code text;
    v_ref smallint;
    v_list_code text;
    v_list smallint;
    v_required boolean;
    v_fill jsonb := nullif(p_changes -> 'fill_value', 'null'::jsonb);
    v_filling boolean;
begin
    perform metamodel_check_admin();
    select * into k from ci_class where code = p_class;
    if k.id is null then
        return null;
    end if;
    select * into a from attr_def where class_id = k.id and code = p_code for update;
    if a.class_id is null then
        return null;
    end if;
    if p_changes ? 'label' then
        perform metamodel_check_label(p_changes ->> 'label');
    end if;
    v_type := coalesce(p_changes ->> 'data_type', a.data_type);
    v_enum := case when p_changes ? 'enum_values' then metamodel_text_array(p_changes -> 'enum_values')
                        when v_type = 'enum' then a.enum_values end;
    v_ref_code := case when p_changes ? 'ref_class' then p_changes ->> 'ref_class'
                     when v_type = 'ci_ref' then (select c.code from ci_class c where c.id = a.ref_class_id) end;
    v_ref := metamodel_check_type(v_type, v_enum, v_ref_code);
    v_list_code := case when p_changes ? 'lookup_list' then p_changes ->> 'lookup_list'
                        when v_type = 'lookup'
                        then (select l.code from catalog.lookup_list l where l.id = a.lookup_list_id) end;
    v_list := metamodel_check_list(v_type, v_list_code);
    v_required := coalesce((p_changes ->> 'is_required')::boolean, a.is_required);
    v_filling := v_fill is not null;
    if v_filling and not (v_required and not a.is_required) then
        raise exception 'a value to fill is only used when the attribute becomes required' using errcode = 'CMD01';
    end if;
    if v_filling then
        -- The lock of metamodel_fill, before the trigger takes a weaker one: a lock is never upgraded (deadlocks).
        lock table ci in share row exclusive mode;
    end if;
    update attr_def set
        label = case when p_changes ? 'label' then btrim(p_changes ->> 'label') else label end,
        data_type = v_type,
        enum_values = v_enum,
        ref_class_id = v_ref,
        lookup_list_id = v_list,
        help_text = case when p_changes ? 'help_text' then nullif(btrim(p_changes ->> 'help_text'), '')
                         else help_text end,
        is_required = case when v_filling then a.is_required else v_required end
    where class_id = k.id and code = p_code;
    if v_filling then
        perform metamodel_fill(k.id, p_code, v_fill);
        update attr_def set is_required = true where class_id = k.id and code = p_code;
    end if;
    return metamodel_attribute(k.id, p_code);
end $$;

-- The codes and labels of lists and values: final codes, labels not empty. Raised as CMD01, before the checks of the
-- table, so the API gives a plain message.
create function trg_lookup_rules() returns trigger
language plpgsql set search_path = cmdb, public as $$
begin
    if tg_table_name = 'lookup_list' then
        perform metamodel_check_code(new.code);
    elsif new.code is null or new.code !~ '^[a-z0-9][a-z0-9_.-]*$' or char_length(new.code) > 50 then
        raise exception 'the code of a value has only lower-case letters, digits, _, . and - (at most 50), and starts '
                        'with a letter or a digit: "%"', coalesce(new.code, '') using errcode = 'CMD01';
    end if;
    if tg_op = 'UPDATE' and new.code <> old.code then
        raise exception 'a code cannot change: %', old.code using errcode = 'CMD01';
    end if;
    -- Nested: the fields of `new` exist only for their own table.
    if tg_table_name = 'lookup_value' and tg_op = 'UPDATE' then
        if new.list_id <> old.list_id then
            raise exception 'a value cannot move to another list' using errcode = 'CMD01';
        end if;
    end if;
    perform metamodel_check_label(new.label);
    new.label := btrim(new.label);
    if char_length(new.label) > 200 then
        raise exception 'the label is too long (at most 200 characters)' using errcode = 'CMD01';
    end if;
    return new;
end $$;

-- A value is never deleted (its items keep it); a list is deleted only when no attribute uses it.
create function trg_lookup_delete() returns trigger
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
    select string_agg(k.code || '.' || a.code, ', ' order by k.code, a.code) into used
    from attr_def a join ci_class k on k.id = a.class_id where a.lookup_list_id = old.id;
    if used is not null then
        raise exception 'the list % is used by the attribute(s) %: change them first', old.code, used
            using errcode = 'CMD01';
    end if;
    -- Its values go with it (on delete cascade) after the list is gone: their history (trg_catalog_history) takes the
    -- code of the list from this setting of the transaction.
    perform set_config('catalog.deleted_list_' || old.id, old.code, true);
    return old;
end $$;

-- Lists and values are part of the data model: only administrators change them (trg_metamodel_admin, migration 0019).
create trigger lookup_list_0_admin before insert or update or delete on catalog.lookup_list
    for each row execute function trg_metamodel_admin();
create trigger lookup_value_0_admin before insert or update or delete on catalog.lookup_value
    for each row execute function trg_metamodel_admin();
create trigger lookup_list_1_rules before insert or update on catalog.lookup_list
    for each row execute function trg_lookup_rules();
create trigger lookup_value_1_rules before insert or update on catalog.lookup_value
    for each row execute function trg_lookup_rules();
create trigger lookup_list_1_delete before delete on catalog.lookup_list
    for each row execute function trg_lookup_delete();
create trigger lookup_value_1_delete before delete on catalog.lookup_value
    for each row execute function trg_lookup_delete();

-- 2. Manufacturers and product models --------------------------------------------------------------------------------

create table catalog.manufacturer (
    id          uuid primary key default uuidv7(),
    name        text not null check (btrim(name) <> '' and char_length(name) <= 200),
    notes       text check (char_length(notes) <= 2000),
    row_version int not null default 1,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now()
);
create unique index manufacturer_name on catalog.manufacturer (lower(name));
comment on table catalog.manufacturer is
    'Who makes a product model: a hardware vendor, a software publisher (ADR 0021)';

create table catalog.product_model (
    id                      uuid primary key default uuidv7(),
    manufacturer_id         uuid not null references catalog.manufacturer,
    name                    text not null check (btrim(name) <> '' and char_length(name) <= 200),
    version                 text not null default '' check (char_length(version) <= 100),
    kind                    text not null check (kind in ('hardware', 'os', 'software', 'appliance')),
    end_of_sale             date,
    end_of_support          date,
    end_of_extended_support date,
    notes                   text check (char_length(notes) <= 2000),
    row_version             int not null default 1,
    created_at              timestamptz not null default now(),
    updated_at              timestamptz not null default now(),
    constraint product_model_sale_before_support
        check (end_of_sale is null or end_of_support is null or end_of_sale <= end_of_support),
    constraint product_model_support_before_extended
        check (end_of_support is null or end_of_extended_support is null
               or end_of_support <= end_of_extended_support)
);
create unique index product_model_name on catalog.product_model (manufacturer_id, lower(name), lower(version));
create index product_model_end_of_support on catalog.product_model (end_of_support) where end_of_support is not null;
comment on table catalog.product_model is
    'The model of an item, not the item (docs/data-model.md principle 3): manufacturer, name, version, kind and '
    'end-of-life dates (ADR 0021)';
comment on column catalog.product_model.version is 'Empty when the model has no version (most hardware)';
comment on column catalog.product_model.kind is 'hardware, os, software or appliance: never changes';
comment on column catalog.product_model.end_of_support is
    'End of standard support (end of life): drives the status of items';

-- Which kinds of model a CI of a class (and of its subclasses) may point to, in each field.
create table catalog.class_model_rule (
    class_id smallint not null references ci_class on delete cascade,
    field    text not null check (field in ('product_model', 'os_model')),
    kind     text not null check (kind in ('hardware', 'os', 'software', 'appliance')),
    primary key (class_id, field, kind)
);
comment on table catalog.class_model_rule is
    'The kinds of product model the items of a class and its subclasses may point to, per field (ADR 0021)';

-- The CI supertable points to its models (principle 2: common fields are real columns). Nullable, no default: no row
-- is rewritten and no version is written for the existing CIs. The indexes serve "which items use this model", the
-- report of end of support and the check of the foreign key when a model is deleted (deleted items count).
alter table ci add column product_model_id uuid references catalog.product_model;
alter table ci add column os_model_id uuid references catalog.product_model;
comment on column ci.product_model_id is 'What the item is: its hardware, appliance or software model (ADR 0021)';
comment on column ci.os_model_id is 'The operating system the item runs (ADR 0021)';
create index ci_product_model on ci (product_model_id) where product_model_id is not null;
create index ci_os_model on ci (os_model_id) where os_model_id is not null;

-- Raise CMD03 unless the caller of this transaction is an administrator or an importer. Callers without roles (sign-in
-- off, migrations, the database administrator) are trusted, as for the rights (migration 0011).
create function catalog_check_writer() returns void
language plpgsql stable set search_path = cmdb, public as $$
declare
    roles text[] := rights.current_roles();
begin
    if roles is not null and not roles && array['admin', 'importer'] then
        raise exception 'only an administrator or an importer can change manufacturers and product models'
            using errcode = 'CMD03';
    end if;
end $$;

create function trg_catalog_writer() returns trigger
language plpgsql set search_path = cmdb, public as $$
begin
    perform catalog_check_writer();
    return coalesce(new, old);
end $$;

-- Names without spaces around and not empty; the kind of a model never changes; dates in order. Raised as CMD01,
-- before the checks of the table, so the API gives a plain message.
create function trg_product_model_rules() returns trigger
language plpgsql set search_path = cmdb, public as $$
begin
    new.name := btrim(new.name);
    if coalesce(new.name, '') = '' then
        raise exception 'the name is empty' using errcode = 'CMD01';
    end if;
    if char_length(new.name) > 200 then
        raise exception 'the name is too long (at most 200 characters)' using errcode = 'CMD01';
    end if;
    if tg_table_name = 'manufacturer' then
        return new;
    end if;
    new.version := btrim(coalesce(new.version, ''));
    if char_length(new.version) > 100 then
        raise exception 'the version is too long (at most 100 characters)' using errcode = 'CMD01';
    end if;
    if new.kind is null or new.kind not in ('hardware', 'os', 'software', 'appliance') then
        raise exception 'the kind of a product model is hardware, os, software or appliance' using errcode = 'CMD01';
    end if;
    if tg_op = 'UPDATE' and new.kind <> old.kind then
        raise exception 'the kind of a product model cannot change: add another model' using errcode = 'CMD01';
    end if;
    if new.end_of_sale > new.end_of_support then
        raise exception 'the end of sale comes after the end of support' using errcode = 'CMD01';
    end if;
    if new.end_of_support > new.end_of_extended_support then
        raise exception 'the end of support comes after the end of extended support' using errcode = 'CMD01';
    end if;
    return new;
end $$;

create trigger manufacturer_0_writer before insert or update or delete on catalog.manufacturer
    for each row execute function trg_catalog_writer();
create trigger product_model_0_writer before insert or update or delete on catalog.product_model
    for each row execute function trg_catalog_writer();
create trigger manufacturer_1_rules before insert or update on catalog.manufacturer
    for each row execute function trg_product_model_rules();
create trigger product_model_1_rules before insert or update on catalog.product_model
    for each row execute function trg_product_model_rules();
-- row_version and updated_at, as for the CIs (trg_ci_version of migration 0002 only reads the two rows).
create trigger manufacturer_2_version before update on catalog.manufacturer
    for each row execute function trg_ci_version();
create trigger product_model_2_version before update on catalog.product_model
    for each row execute function trg_ci_version();

-- Delete a manufacturer (p_kind 'manufacturer') or a product model (p_kind 'product_model'). Returns its id; null when
-- it does not exist. One that is still used (a model by any item, deleted items too; a manufacturer by a model) is
-- refused with CMD01: the foreign keys see every row, also those of organizations the caller may not read, and the
-- message names none of them.
create function catalog_delete(p_kind text, p_id uuid) returns uuid
language plpgsql set search_path = cmdb, public as $$
declare
    gone uuid;
begin
    if p_kind = 'manufacturer' then
        delete from catalog.manufacturer where id = p_id returning id into gone;
    else
        delete from catalog.product_model where id = p_id returning id into gone;
    end if;
    return gone;
exception when foreign_key_violation then
    raise exception '%', case p_kind when 'manufacturer' then 'this manufacturer has product models: delete them first'
                                     else 'items use this product model (deleted items count too): it cannot be '
                                          'deleted' end
        using errcode = 'CMD01';
end $$;

-- 3. Rules: which kinds of model a class takes -----------------------------------------------------------------------

-- The kinds of model a CI of class p_class_id may point to in field p_field: the rules of the class and of the classes
-- above it.
create function model_kinds(p_class_id smallint, p_field text) returns text[]
language sql stable set search_path = cmdb, public as $$
    select coalesce(array_agg(distinct r.kind order by r.kind), '{}'::text[])
    from catalog.class_model_rule r
    join ci_class a on a.id = r.class_id
    join ci_class k on k.id = p_class_id
    where r.field = p_field and a.path @> k.path
$$;

-- Why a model of kind p_kind cannot be in field p_field of a CI of class p_class_id; null when it can.
create function model_problem(p_class_id smallint, p_field text, p_kind text) returns text
language sql stable set search_path = cmdb, public as $$
    select case
        when p_kind = any (allowed) then null
        when cardinality(allowed) = 0 then format('items of class %s have no %s', k.label,
                                                   case p_field when 'os_model' then 'operating system'
                                                                else 'product model' end)
        else format('a model of kind %s cannot be the %s of an item of class %s (allowed: %s)', p_kind,
                    case p_field when 'os_model' then 'operating system' else 'product model' end, k.label,
                    array_to_string(allowed, ', '))
    end
    from ci_class k, lateral (select model_kinds(p_class_id, p_field) as allowed) x
    where k.id = p_class_id
$$;

-- A CI may point only to models of a kind its class takes (class_model_rule). Checked when a model is set or changes:
-- a rule is removed only when no live item needs it, and the kind of a model never changes.
create function trg_ci_models() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    k text;
    problem text;
begin
    if new.product_model_id is not null
       and (tg_op = 'INSERT' or new.product_model_id is distinct from old.product_model_id) then
        select kind into k from catalog.product_model where id = new.product_model_id;
        problem := case when k is null then 'unknown product model'
                        else model_problem(new.class_id, 'product_model', k) end;
        if problem is not null then
            raise exception '%', problem using errcode = 'CMD01';
        end if;
    end if;
    if new.os_model_id is not null and (tg_op = 'INSERT' or new.os_model_id is distinct from old.os_model_id) then
        select kind into k from catalog.product_model where id = new.os_model_id;
        problem := case when k is null then 'unknown operating system model'
                        else model_problem(new.class_id, 'os_model', k) end;
        if problem is not null then
            raise exception '%', problem using errcode = 'CMD01';
        end if;
    end if;
    return new;
end $$;
create trigger ci_1_models before insert or update of product_model_id, os_model_id on ci
    for each row when (new.product_model_id is not null or new.os_model_id is not null)
    execute function trg_ci_models();

-- A rule is removed only when no live item of the class (or of a subclass) points, in its field, to a model of its
-- kind that no other rule allows. The lock in share mode holds new writes of items until this transaction ends, as
-- for the metamodel (ADR 0020).
create function trg_class_model_rule_delete() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    n bigint;
begin
    lock table ci in share mode;
    select count(*) into n
    from ci c
    join ci_class k on k.id = c.class_id
    join catalog.product_model m on m.id = case old.field when 'os_model' then c.os_model_id else c.product_model_id end
    where c.deleted_at is null and m.kind = old.kind
      and k.path <@ (select path from ci_class where id = old.class_id)
      and not exists (select 1 from catalog.class_model_rule r join ci_class a on a.id = r.class_id
                      where r.field = old.field and r.kind = old.kind and r.class_id <> old.class_id
                        and a.path @> k.path);
    if n > 0 then
        raise exception '% live item(s) need this rule: change their model first', n using errcode = 'CMD01';
    end if;
    return old;
end $$;

-- Rules are part of the data model: only administrators change them.
create trigger class_model_rule_0_admin before insert or update or delete on catalog.class_model_rule
    for each row execute function trg_metamodel_admin();
create trigger class_model_rule_1_delete before delete on catalog.class_model_rule
    for each row execute function trg_class_model_rule_delete();

-- 4. History ---------------------------------------------------------------------------------------------------------

-- Every change of a list, a value, a manufacturer, a product model or a rule. Append-only. `item_id` is the id or the
-- code of the item; `item` names it in words. `diff` is {"field": [old, new]}.
create table catalog.history (
    id            bigint generated always as identity primary key,
    change_set_id bigint references change_set,  -- null: written without a change set (a migration, the DBA)
    at            timestamptz not null default clock_timestamp(),
    kind          text not null
        check (kind in ('lookup_list', 'lookup_value', 'manufacturer', 'product_model', 'model_rule')),
    item_id       text not null,
    item          text not null,
    op            char(1) not null check (op in ('I', 'U', 'D')),
    diff          jsonb not null
);
create index catalog_history_item on catalog.history (kind, item_id, id);

create function trg_catalog_history() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    v_old jsonb := case when tg_op <> 'INSERT' then to_jsonb(old) end;
    v_new jsonb := case when tg_op <> 'DELETE' then to_jsonb(new) end;
    r jsonb := coalesce(v_new, v_old);
    v_diff jsonb := row_diff(v_old, v_new) - 'created_at';
    v_kind text := case tg_table_name when 'class_model_rule' then 'model_rule' else tg_table_name end;
    v_item text;
    v_item_id text;
begin
    if tg_op = 'UPDATE' and v_diff = '{}'::jsonb then
        return null;
    end if;
    case tg_table_name
        when 'lookup_list' then
            v_item_id := r ->> 'code';
            v_item := r ->> 'code';
        when 'lookup_value' then
            -- A value deleted with its list: the list is gone, trg_lookup_delete kept its code.
            v_item_id := concat(coalesce((select l.code from catalog.lookup_list l
                                          where l.id = (r ->> 'list_id')::smallint),
                                         current_setting('catalog.deleted_list_' || (r ->> 'list_id'), true)),
                                '.', r ->> 'code');
            v_item := v_item_id;
        when 'manufacturer' then
            v_item_id := r ->> 'id';
            v_item := r ->> 'name';
        when 'product_model' then
            v_item_id := r ->> 'id';
            v_item := concat_ws(' ', (select f.name from catalog.manufacturer f
                                      where f.id = (r ->> 'manufacturer_id')::uuid),
                                r ->> 'name', nullif(r ->> 'version', ''));
        else
            v_item_id := concat((select k.code from ci_class k where k.id = (r ->> 'class_id')::smallint), ':',
                                r ->> 'field', ':', r ->> 'kind');
            v_item := v_item_id;
    end case;
    insert into catalog.history (change_set_id, kind, item_id, item, op, diff)
    values (nullif(current_setting('cmdb.change_set_id', true), '')::bigint, v_kind, v_item_id, v_item,
            left(tg_op, 1), v_diff);
    return null;
end $$;

create trigger lookup_list_9_history after insert or update or delete on catalog.lookup_list
    for each row execute function trg_catalog_history();
create trigger lookup_value_9_history after insert or update or delete on catalog.lookup_value
    for each row execute function trg_catalog_history();
create trigger manufacturer_9_history after insert or update or delete on catalog.manufacturer
    for each row execute function trg_catalog_history();
create trigger product_model_9_history after insert or update or delete on catalog.product_model
    for each row execute function trg_catalog_history();
create trigger class_model_rule_9_history after insert or update or delete on catalog.class_model_rule
    for each row execute function trg_catalog_history();

-- The latest changes, newest first, with their change set (null when written without one).
create function catalog_history_list(p_limit int) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select coalesce(jsonb_agg(jsonb_build_object(
        'id', h.id, 'at', h.at, 'kind', h.kind, 'item_id', h.item_id, 'item', h.item, 'op', h.op, 'diff', h.diff,
        'change_set', case when cs.id is not null then jsonb_build_object(
            'id', cs.id, 'actor', cs.actor, 'actor_subject', cs.actor_subject, 'origin', cs.origin,
            'reason', cs.reason, 'ticket_ref', cs.ticket_ref, 'request_id', cs.request_id) end)
        order by h.id desc), '[]'::jsonb)
    from (select * from catalog.history order by id desc limit p_limit) h
    left join change_set cs on cs.id = h.change_set_id
$$;

-- 5. End of life -----------------------------------------------------------------------------------------------------

-- The status of an end of support date: `ended` once passed, `ending_soon` within p_days days, `supported` after,
-- `unknown` without a date. No `set search_path`: it reads no table, so PostgreSQL inlines it.
create function eol_status(p_end date, p_days int default 180) returns text
language sql stable as $$
    select case when p_end is null then 'unknown'
                when p_end < current_date then 'ended'
                when p_end < current_date + p_days then 'ending_soon'
                else 'supported' end
$$;

-- The end of support of a CI: the earliest end of support of its product model and of its operating system. Null when
-- neither has one. PostgreSQL does not inline it (it reads a table and aggregates): it is one lookup of at most two
-- models by primary key per CI. Schema-qualified names, so it needs no `set search_path`.
create function ci_end_of_support(p_model uuid, p_os uuid) returns date
language sql stable as $$
    select min(m.end_of_support) from catalog.product_model m where m.id in (p_model, p_os)
$$;

-- A product model as an item gives it: its id, manufacturer, name, version, kind, end of support and status. Null for
-- no model.
create function product_model_ref(p_id uuid) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'id', m.id, 'manufacturer', f.name, 'name', m.name, 'version', m.version, 'kind', m.kind,
        'end_of_support', m.end_of_support, 'end_of_extended_support', m.end_of_extended_support,
        'eol_status', cmdb.eol_status(m.end_of_support))
    from catalog.product_model m join catalog.manufacturer f on f.id = m.manufacturer_id
    where m.id = p_id
$$;

-- The product model a CSV cell names: `manufacturer/model` or `manufacturer/model/version`, case ignored, spaces
-- around each part ignored. Null when no model or more than 3 parts.
create function product_model_by_text(p_text text) returns uuid
language sql stable set search_path = cmdb, public as $$
    select m.id
    from catalog.product_model m join catalog.manufacturer f on f.id = m.manufacturer_id
    where cardinality(string_to_array(p_text, '/')) between 2 and 3
      and lower(f.name) = lower(btrim(split_part(p_text, '/', 1)))
      and lower(m.name) = lower(btrim(split_part(p_text, '/', 2)))
      and lower(m.version) = lower(btrim(split_part(p_text, '/', 3)))
$$;

-- 6. CSV import ------------------------------------------------------------------------------------------------------

-- Replaces cmdb.import_cis_check of migration 0019: a cell of a lookup attribute may hold the code or the label of a
-- value (case ignored for the label), and the message names the list. Otherwise the same: for a scoped caller (read
-- isolation on), a row matches a live CI of its class and name only in the organization of the row, or, without one,
-- in the organizations the caller may write (ADR 0017); a row that would create an item in a deprecated class is an
-- error.
-- The checks of import_cis() on its temp table `imp`: duplicates in the file, the live CI of each row, the attribute
-- values and the required attributes. Each problem is added to the row's messages.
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

    -- A new item in a deprecated class (ADR 0020); the items the class has may still change.
    update imp i set messages = i.messages || format('class "%s" is deprecated: no new items', i.class_code)
    where i.ci_id is null and i.name <> ''
      and exists (select 1 from ci_class k join ci_class d on d.path @> k.path
                  where k.id = i.class_id and d.deprecated);

    -- Cells to attribute values: unknown attributes and values that do not fit their type are errors.
    update imp i set attrs = coalesce(v.attrs, '{}'), messages = i.messages || coalesce(v.errors, '{}')
    from (select x.line,
                 jsonb_object_agg(x.key, x.val) filter (where x.problem is null) as attrs,
                 array_agg(x.problem order by x.key) filter (where x.problem is not null) as errors
          from (select y.line, y.key, y.val,
                       case when y.code is null then format('class "%s" has no attribute "%s"', y.class_code, y.key)
                            when y.val is null
                                 or not attr_value_ok(y.data_type, y.enum_values, y.ref_class_id, y.val,
                                                      y.lookup_list_id)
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
                                    when 'lookup' then format('a value of the list "%s" (its code or its label)',
                                        (select l.label from catalog.lookup_list l where l.id = y.lookup_list_id))
                                    when 'url' then 'a web address that starts with http:// or https://'
                                    when 'email' then 'an email address'
                                    when 'phone' then 'a phone number in international format (for example '
                                                      '+33 1 23 45 67 89)'
                                    when 'duration' then 'a duration in ISO 8601 format (for example PT4H or P2D)'
                                    when 'markdown' then 'a text of at most 20,000 characters'
                                    else 'valid' end)
                       end as problem
                from (select i2.line, i2.class_code, cell.key, cell.value as cell_text, e.code, e.label, e.data_type,
                             e.enum_values, e.ref_class_id, e.lookup_list_id,
                             case when e.code is null then null
                                  -- A lookup cell: the code of a value, or its label (case ignored).
                                  when e.data_type = 'lookup' then coalesce(
                                      (select to_jsonb(lv.code) from catalog.lookup_value lv
                                       where lv.list_id = e.lookup_list_id
                                         and (lv.code = btrim(cell.value) or lower(lv.label) = lower(btrim(cell.value)))
                                       order by lv.code = btrim(cell.value) desc, lv.code limit 1),
                                      to_jsonb(btrim(cell.value)))
                                  else csv_value(e.data_type, cell.value, p_decimal_comma) end as val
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

-- The product models of the rows of import_cis() (columns `product_model` and `os`): the model each cell names, and a
-- message when there is none or when its kind does not fit the class of the row.
create function import_cis_models()
returns void language plpgsql set search_path = cmdb, public as $$
begin
    update imp i set model_id = product_model_by_text(i.model_text) where i.model_text is not null;
    update imp i set os_id = product_model_by_text(i.os_text) where i.os_text is not null;
    update imp i set messages = i.messages || array_remove(array[
        case when i.model_text is not null and i.model_id is null
             then format('product model "%s" is unknown: write manufacturer/model, or manufacturer/model/version',
                         i.model_text)
             when i.model_id is not null
             then model_problem(i.class_id, 'product_model',
                                (select kind from catalog.product_model where id = i.model_id))
        end,
        case when i.os_text is not null and i.os_id is null
             then format('operating system "%s" is unknown: write manufacturer/model, or manufacturer/model/version',
                         i.os_text)
             when i.os_id is not null
             then model_problem(i.class_id, 'os_model', (select kind from catalog.product_model where id = i.os_id))
        end], null)
    where i.class_id is not null and (i.model_text is not null or i.os_text is not null);
end $$;

-- Replaces cmdb.import_cis of migration 0017: a row may name the product model of the item (column `product_model`)
-- and its operating system (column `os`), as `manufacturer/model` or `manufacturer/model/version`. An empty cell
-- changes nothing. A row that only changes a model is an update. Otherwise the same.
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
        old_criticality text, model_text text, model_id uuid, old_model_id uuid, os_text text, os_id uuid,
        old_os_id uuid
    ) on commit drop;

    insert into imp (line, class_code, class_id, name, lifecycle, cells, org_text, criticality, model_text, os_text,
                     messages)
    select (r ->> 'line')::int, btrim(r ->> 'class'), k.id, btrim(r ->> 'name'), nullif(btrim(r ->> 'lifecycle'), ''),
           coalesce(r -> 'attrs', '{}'), nullif(btrim(r ->> 'organization'), ''),
           nullif(lower(btrim(r ->> 'criticality')), ''),
           nullif(btrim(r ->> 'product_model'), ''), nullif(btrim(r ->> 'os'), ''),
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
    if exists (select 1 from imp where model_text is not null or os_text is not null) then
        perform import_cis_models();
    end if;
    update imp i set old_org_id = c.org_id, old_criticality = c.criticality, old_model_id = c.product_model_id,
                     old_os_id = c.os_model_id
    from ci c where c.id = i.ci_id;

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
             or coalesce(criticality, old_criticality) is distinct from old_criticality
             or coalesce(model_id, old_model_id) is distinct from old_model_id
             or coalesce(os_id, old_os_id) is distinct from old_os_id then 'update'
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
        -- Fresh row counts: with the counts of the first analyze (no action yet) the planner expects one new item
        -- and matches the new items to their rows with a nested loop, which grows with the square of the rows.
        analyze imp;
        with made as (
            insert into ci (class_id, name, lifecycle, attrs, org_id, criticality, product_model_id, os_model_id)
            select class_id, name, coalesce(lifecycle, 'planned'), attrs, org_id, criticality, model_id, os_id
            from imp
            where action = 'create'
            order by line
            returning id, class_id, name)
        update imp i set ci_id = m.id from made m
        where i.action = 'create' and i.class_id = m.class_id and i.name = m.name;

        update ci c set attrs = c.attrs || i.attrs, lifecycle = coalesce(i.lifecycle, c.lifecycle),
                        org_id = coalesce(i.org_id, c.org_id), criticality = coalesce(i.criticality, c.criticality),
                        product_model_id = coalesce(i.model_id, c.product_model_id),
                        os_model_id = coalesce(i.os_id, c.os_model_id)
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

-- 7. Who reads and writes (ADR 0017) ---------------------------------------------------------------------------------

-- The tables hold no data of an organization: every signed-in caller reads them, also as cairn_scoped (migration
-- 0016). The policies let every row through; they are there so that every table cairn_scoped reads has row level
-- security. Importers under read isolation run as cairn_scoped and write manufacturers and product models (the
-- triggers check their roles), and, through the history trigger that runs as them, the history of their changes.
-- Administrators keep the owner role (migration 0016).
grant select on catalog.lookup_list, catalog.lookup_value, catalog.manufacturer, catalog.product_model,
    catalog.class_model_rule, catalog.history to cairn_scoped;
-- Writes of lists, values and rules are granted too, so that the trigger refuses a non-administrator with a plain
-- message (CMD03, the API answers 403) instead of a missing privilege.
grant insert, update, delete on catalog.manufacturer, catalog.product_model, catalog.lookup_list,
    catalog.lookup_value, catalog.class_model_rule to cairn_scoped;
-- The history trigger runs as the caller (it is not security definer: the tenancy tests keep a short list of those),
-- so cairn_scoped needs the insert privilege; the policy catalog_history_write below limits it to that trigger.
grant insert on catalog.history to cairn_scoped;
grant usage on sequence catalog.history_id_seq, catalog.lookup_list_id_seq to cairn_scoped;

alter table catalog.lookup_list enable row level security;
create policy lookup_list_all on catalog.lookup_list for all to cairn_scoped using (true) with check (true);
alter table catalog.lookup_value enable row level security;
create policy lookup_value_all on catalog.lookup_value for all to cairn_scoped using (true) with check (true);
alter table catalog.class_model_rule enable row level security;
create policy class_model_rule_all on catalog.class_model_rule for all to cairn_scoped using (true) with check (true);
alter table catalog.manufacturer enable row level security;
create policy manufacturer_all on catalog.manufacturer for all to cairn_scoped using (true) with check (true);
alter table catalog.product_model enable row level security;
create policy product_model_all on catalog.product_model for all to cairn_scoped using (true) with check (true);
alter table catalog.history enable row level security;
create policy catalog_history_read on catalog.history for select to cairn_scoped using (true);
-- A history row only from inside a trigger (trg_catalog_history), with the change set of this transaction: a plain
-- `insert into catalog.history` of a scoped caller is refused.
create policy catalog_history_write on catalog.history for insert to cairn_scoped
    with check (pg_trigger_depth() > 0
                and change_set_id is not distinct from nullif(current_setting('cmdb.change_set_id', true), '')::bigint);

-- 8. Seed data -------------------------------------------------------------------------------------------------------

insert into catalog.lookup_list (code, label, description) values
    ('os_family', 'OS family', 'Families of operating systems');
insert into catalog.lookup_value (list_id, code, label, sort_order)
select l.id, v.code, v.label, v.sort_order
from (values ('windows', 'Windows', 10), ('rhel', 'RHEL', 20), ('aix', 'AIX', 30), ('linux_other', 'Linux (other)', 40))
    as v(code, label, sort_order)
join catalog.lookup_list l on l.code = 'os_family';

-- Hardware vendors and software publishers: a start, edited as data.
insert into catalog.manufacturer (name) values
    ('Cisco'), ('Dell'), ('HPE'), ('IBM'), ('Lenovo'), ('Microsoft'), ('Oracle'), ('Red Hat'), ('VMware');

-- What each class takes: a server is hardware (or an appliance), a host runs an operating system, a virtual machine
-- may be a virtual appliance, software and database instances are software.
insert into catalog.class_model_rule (class_id, field, kind)
select k.id, v.field, v.kind
from (values
    ('host', 'os_model', 'os'),
    ('server', 'product_model', 'hardware'),
    ('server', 'product_model', 'appliance'),
    ('virtual_machine', 'product_model', 'appliance'),
    ('software', 'product_model', 'software'),
    ('software', 'product_model', 'os'),
    ('database_instance', 'product_model', 'software')
) as v(class_code, field, kind)
join ci_class k on k.code = v.class_code;
