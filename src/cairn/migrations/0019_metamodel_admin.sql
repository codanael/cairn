-- Changes to the metamodel through the API (roadmap 3.1, ADR 0020), and five new attribute types.
--
-- The metamodel is data (docs/data-model.md principle 1). Until now only migrations changed it. Here administrators
-- get functions to add and change classes, attributes, relationship types and relationship rules. The rules that keep
-- the stored items valid are triggers on the metamodel tables, so they hold for every write path:
--
-- - only an administrator changes the metamodel (CMD03, as the rights of migration 0011); callers without roles
--   (sign-in off, migrations) are trusted;
-- - the code of a class, an attribute or a relationship type never changes; the parent of a class neither (migration
--   0002);
-- - a class with live items cannot become abstract; a class with items, live or deleted, cannot be deleted: it is
--   deprecated instead (no new items, the others stay);
-- - the type of an attribute changes only when every live value fits the new type; an attribute becomes required
--   only when every live item of the class has a value (the API can fill a value first);
-- - an attribute code is defined once along a branch of the class tree (no override);
-- - a relationship rule is deleted only when no live relationship needs it, and its maximum lowered only when no item
--   has more.
--
-- Every change of the four tables is kept in `metamodel.history`, with its change set (null when it was written
-- without one: a migration or a database administrator). Its latest id is the version of the metamodel: clients that
-- keep the metamodel read it again when the version moves.
--
-- New attribute types: url (http or https only), email, phone (international format, + and 7 to 15 digits), duration
-- (ISO 8601, e.g. PT4H) and markdown (text; the web UI shows it without any HTML). The codes `class`, `name` and
-- `lifecycle` are reserved for attributes, as `organization` and `criticality` (migrations 0014 and 0017): they are
-- columns of the CSV import.
--
-- Replaces cmdb.attr_value_ok and cmdb.trg_ci_validate of migration 0002, cmdb.csv_value of migration 0008 and
-- cmdb.import_cis_check of migration 0016 (same signatures; each is the latest definition).
--
-- Undo: drop schema metamodel cascade; drop the triggers *_0_admin, *_1_rules and *_9_history of cmdb.ci_class,
-- cmdb.attr_def, cmdb.rel_type and cmdb.rel_rule, and the functions cmdb.metamodel*, cmdb.trg_metamodel_*,
-- cmdb.trg_*_rules; create the four functions above of migrations 0002, 0008 and 0016 again; delete the attributes of
-- the new types (or change their type), then put back the data type check of migration 0002; alter table cmdb.attr_def
-- drop constraint attr_def_code_not_reserved, drop column help_text; alter table cmdb.ci_class drop column
-- deprecated. The history of the metamodel changes is lost.
set local search_path = cmdb, public;

-- 1. Attribute types, reserved codes, help text, deprecated classes -------------------------------------------------

do $$
begin
    if exists (select 1 from cmdb.attr_def where code in ('class', 'name', 'lifecycle')) then
        raise exception 'an attribute has the code "class", "name" or "lifecycle", now reserved for the columns of the '
                        'CSV import: rename it (cmdb.attr_def) and run the migration again';
    end if;
end $$;
alter table attr_def add constraint attr_def_code_not_reserved check (code not in ('class', 'name', 'lifecycle'));

alter table attr_def drop constraint attr_def_data_type_check;
alter table attr_def add constraint attr_def_data_type_check check (data_type in
    ('string', 'text', 'int', 'decimal', 'bool', 'date', 'timestamp', 'enum', 'ip', 'cidr', 'mac', 'ci_ref', 'json',
     'url', 'email', 'phone', 'duration', 'markdown'));

alter table attr_def add column help_text text;
comment on column attr_def.help_text is 'What to enter, shown under the field in the web UI; null when none';

-- Nullable columns and constant defaults: no row is rewritten.
alter table ci_class add column deprecated boolean not null default false;
comment on column ci_class.deprecated is
    'No new items in this class and its subclasses; the items it has stay and may change (ADR 0020)';

-- Replaces cmdb.attr_value_ok of migration 0002: the types url, email, phone, duration and markdown. Otherwise the
-- same. Does a JSON value fit an attribute definition?
-- The web UI checks the new types with the same rules (ui/src/app/edit.ts). `ws` is the white space of `\s` in
-- JavaScript, written out: the `\s` of PostgreSQL follows the locale and may miss U+00A0 or U+2028.
create or replace function attr_value_ok(p_type text, p_enum text[], p_ref smallint, p_value jsonb)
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

-- Replaces cmdb.trg_ci_validate of migration 0002: a new item in a deprecated class (or under one) is refused.
-- Otherwise the same. Integrity guard of CIs: concrete class, attributes defined by the class and well typed, required
-- attributes present.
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
    where e.class_id = new.class_id and not attr_value_ok(e.data_type, e.enum_values, e.ref_class_id, a.value);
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

-- 2. CSV import ------------------------------------------------------------------------------------------------------

-- Replaces cmdb.csv_value of migration 0008: a markdown cell is kept as it is, like text. Otherwise the same.
-- The JSON value an attribute of type p_type stores for the text of a CSV cell; null when the text does not fit.
-- With p_decimal_comma (files separated by `;` or tab, as spreadsheets in many languages write them), a decimal
-- number may use a comma (12,5). In comma-separated files `1,234` is a thousands separator, so it is refused there.
create or replace function csv_value(p_type text, p_text text, p_decimal_comma boolean default false) returns jsonb
language plpgsql immutable set search_path = cmdb, public as $$
declare
    t text := btrim(p_text);
begin
    case p_type
        when 'int' then
            return case when t ~ '^[-+]?\d+$' then to_jsonb(t::numeric) end;
        when 'decimal' then
            t := case when p_decimal_comma and t ~ '^[-+]?\d+,\d+$' then replace(t, ',', '.') else t end;
            return case when t ~ '^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$' then to_jsonb(t::numeric) end;
        when 'bool' then
            return case when lower(t) in ('true', 'yes', 'y', '1') then 'true'::jsonb
                        when lower(t) in ('false', 'no', 'n', '0') then 'false'::jsonb end;
        when 'json' then
            return t::jsonb;
        when 'text', 'markdown' then
            return to_jsonb(p_text);
        else
            return to_jsonb(t);
    end case;
exception when others then
    return null;
end $$;

-- Replaces cmdb.import_cis_check of migration 0016: messages for the new types, and a row that would create an item
-- in a deprecated class is an error. Otherwise the same: for a scoped caller (read isolation on), a row matches a live
-- CI of its class and name only in the organization of the row, or, without one, in the organizations the caller may
-- write (ADR 0017).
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
                                    when 'url' then 'a web address that starts with http:// or https://'
                                    when 'email' then 'an email address'
                                    when 'phone' then 'a phone number in international format (for example '
                                                      '+33 1 23 45 67 89)'
                                    when 'duration' then 'a duration in ISO 8601 format (for example PT4H or P2D)'
                                    when 'markdown' then 'a text of at most 20,000 characters'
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

-- 3. History of the metamodel ----------------------------------------------------------------------------------------

-- Its own schema, owned by the cmdb module like `rights`: the schema `cmdb` keeps the tables of the data model.
create schema metamodel;

-- Every change of a class, an attribute, a relationship type or a relationship rule. Append-only. `item` names what
-- changed in words (`server`, `server.fqdn`, `runs_on`, `runs_on: application_instance to host`); `diff` is
-- {"field": [old, new]} with codes, not ids.
create table metamodel.history (
    id            bigint generated always as identity primary key,
    change_set_id bigint references change_set,  -- null: written without a change set (a migration, the DBA)
    at            timestamptz not null default clock_timestamp(),
    kind          text not null check (kind in ('class', 'attribute', 'rel_type', 'rel_rule')),
    item          text not null,
    op            char(1) not null check (op in ('I', 'U', 'D')),
    diff          jsonb not null
);

-- The metamodel holds no data of an organization: every signed-in caller reads it, also as cairn_scoped (migration
-- 0016). The policy lets every row through; it is there so that every table cairn_scoped reads has row level
-- security. Rows are written by the owner only (an administrator's request does not switch roles).
grant usage on schema metamodel to cairn_scoped;
grant select on metamodel.history to cairn_scoped;
alter table metamodel.history enable row level security;
create policy history_all on metamodel.history for select to cairn_scoped using (true);

-- A row of a metamodel table as JSON, with the codes of the classes and types it refers to, for the history.
create function metamodel_row(p_kind text, r jsonb) returns jsonb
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
            'is_required', r -> 'is_required', 'help_text', r -> 'help_text')
        when 'rel_type' then r - 'id'
        else jsonb_build_object(
            'rel_type', (select to_jsonb(t.code) from rel_type t where t.id = (r ->> 'rel_type_id')::smallint),
            'source_class', (select to_jsonb(k.code) from ci_class k where k.id = (r ->> 'source_class_id')::smallint),
            'target_class', (select to_jsonb(k.code) from ci_class k where k.id = (r ->> 'target_class_id')::smallint),
            'max_targets', r -> 'max_targets', 'impact_flows', r -> 'impact_flows')
    end
$$;

-- Keep every change of ci_class, attr_def, rel_type and rel_rule in metamodel.history, with the change set of the
-- transaction when there is one. A change that changes nothing kept (only `path`, `is_indexed`) is not written.
create function trg_metamodel_history() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    v_kind text := case tg_table_name when 'ci_class' then 'class' when 'attr_def' then 'attribute'
                                      else tg_table_name end;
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
                      when 'rel_type' then r ->> 'code'
                      else format('%s: %s to %s', r ->> 'rel_type', r ->> 'source_class', r ->> 'target_class') end,
            left(tg_op, 1), v_diff);
    return null;
end $$;

-- 4. Who may change the metamodel, and the rules that keep the items valid --------------------------------------------

-- Raise CMD03 (the API answers 403) unless the caller of this transaction is an administrator. Callers without roles
-- (sign-in off, migrations, the database administrator) are trusted, as for the rights (migration 0011).
create function metamodel_check_admin() returns void
language plpgsql stable set search_path = cmdb, public as $$
declare
    roles text[] := rights.current_roles();
begin
    if roles is not null and not 'admin' = any (roles) then
        raise exception 'only an administrator can change the data model' using errcode = 'CMD03';
    end if;
end $$;

create function trg_metamodel_admin() returns trigger
language plpgsql set search_path = cmdb, public as $$
begin
    perform metamodel_check_admin();
    return coalesce(new, old);
end $$;

-- A class with live items cannot become abstract. A class is deleted only without subclasses and without any item,
-- live or deleted (deleted items keep their history and their class): deprecate it instead.
-- Before a class becomes abstract or deprecated, `lock table ci in share mode` waits for the transactions that write
-- items and holds new writes until this one ends (ADR 0020): an item written at the same time is counted, or sees the
-- new flag in trg_ci_validate.
create function trg_ci_class_rules() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    n bigint;
begin
    if tg_op = 'UPDATE' then
        if (new.is_abstract and not old.is_abstract) or (new.deprecated and not old.deprecated) then
            lock table ci in share mode;
        end if;
        if new.is_abstract and not old.is_abstract then
            select count(*) into n from ci where class_id = new.id and deleted_at is null;
            if n > 0 then
                raise exception 'class % has % live item(s): it cannot become abstract', new.code, n
                    using errcode = 'CMD01';
            end if;
        end if;
        return new;
    end if;
    if exists (select 1 from ci_class where parent_id = old.id) then
        raise exception 'class % has subclasses: delete them first', old.code using errcode = 'CMD01';
    end if;
    if exists (select 1 from ci where class_id = old.id) then
        raise exception 'class % has items (deleted items count too): deprecate it instead', old.code
            using errcode = 'CMD01';
    end if;
    return old;
end $$;

-- The code and the class of an attribute never change, and a code is defined once along a branch of the class tree.
-- A new type (or list of values, or class of a reference) must fit every live value; an attribute becomes required
-- only when every live item of the class (and its subclasses) has a value. Up to 3 items are named. Before counting,
-- `lock table ci in share mode` waits for the transactions that write items and holds new writes until this one ends
-- (ADR 0020), so an item written at the same time cannot slip past the count.
create function trg_attr_def_rules() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    cls ci_class;
    other text;
    n bigint;
    names text;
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
    if (tg_op = 'UPDATE' and (new.data_type, new.enum_values, new.ref_class_id)
                             is distinct from (old.data_type, old.enum_values, old.ref_class_id))
       or (new.is_required and (tg_op = 'INSERT' or not old.is_required)) then
        lock table ci in share mode;
    end if;
    if tg_op = 'UPDATE' and (new.data_type, new.enum_values, new.ref_class_id)
                            is distinct from (old.data_type, old.enum_values, old.ref_class_id) then
        select count(*), string_agg(b.name, ', ' order by b.name) filter (where b.rn <= 3) into n, names
        from (select c.name, row_number() over (order by c.name) as rn
              from ci c join ci_class k on k.id = c.class_id
              where k.path <@ cls.path and c.deleted_at is null and c.attrs ? new.code
                and not attr_value_ok(new.data_type, new.enum_values, new.ref_class_id, c.attrs -> new.code)) b;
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

-- The code of a relationship type never changes. A type with live relationships keeps its symmetry: the existing
-- relationships were checked with it (migration 0007). The lock in share mode holds new relationships until this
-- transaction ends, as for the items (ADR 0020).
create function trg_rel_type_rules() returns trigger
language plpgsql set search_path = cmdb, public as $$
begin
    if new.code <> old.code then
        raise exception 'the code of a relationship type cannot change: %', old.code using errcode = 'CMD01';
    end if;
    if new.is_symmetric <> old.is_symmetric then
        lock table ci_rel in share mode;
    end if;
    if new.is_symmetric <> old.is_symmetric
       and exists (select 1 from ci_rel where rel_type_id = new.id and deleted_at is null) then
        raise exception 'relationship type % has live relationships: it cannot change between symmetric and directed',
            new.code using errcode = 'CMD01';
    end if;
    return new;
end $$;

-- The type and the classes of a rule never change (delete it and add another). A lower maximum is refused while an
-- item has more relationships of the type than the new maximum (counted as ci_rel_validate counts them); a rule is
-- deleted only when no live relationship needs it (no other rule allows it). Before counting, the lock in share mode
-- holds new relationships until this transaction ends, as for the items (ADR 0020).
create function trg_rel_rule_rules() returns trigger
language plpgsql set search_path = cmdb, public as $$
declare
    rt text := (select code from rel_type where id = old.rel_type_id);
    src ltree := (select path from ci_class where id = old.source_class_id);
    tgt ltree := (select path from ci_class where id = old.target_class_id);
    n bigint;
begin
    if tg_op = 'UPDATE' then
        if (new.rel_type_id, new.source_class_id, new.target_class_id)
           is distinct from (old.rel_type_id, old.source_class_id, old.target_class_id) then
            raise exception 'the type and the classes of a relationship rule cannot change: delete it and add another'
                using errcode = 'CMD01';
        end if;
        if new.max_targets is not null and (old.max_targets is null or new.max_targets < old.max_targets) then
            lock table ci_rel in share mode;
            select count(*) into n from (
                select r.source_ci_id
                from ci_rel r join ci s on s.id = r.source_ci_id join ci_class sk on sk.id = s.class_id
                where r.rel_type_id = old.rel_type_id and r.deleted_at is null and sk.path <@ src
                  and exists (select 1 from ci_rel r2 join ci t on t.id = r2.target_ci_id
                                                      join ci_class tk on tk.id = t.class_id
                              where r2.source_ci_id = r.source_ci_id and r2.rel_type_id = r.rel_type_id
                                and r2.deleted_at is null and tk.path <@ tgt)
                group by r.source_ci_id
                having count(*) > new.max_targets) x;
            if n > 0 then
                raise exception '% item(s) have more than % % relationship(s): remove some first', n,
                    new.max_targets, rt using errcode = 'CMD01';
            end if;
        end if;
        return new;
    end if;
    lock table ci_rel in share mode;
    select count(*) into n
    from ci_rel r
    join ci s on s.id = r.source_ci_id join ci_class sk on sk.id = s.class_id
    join ci t on t.id = r.target_ci_id join ci_class tk on tk.id = t.class_id
    where r.rel_type_id = old.rel_type_id and r.deleted_at is null and sk.path <@ src and tk.path <@ tgt
      and not exists (select 1 from rel_rule o
                      join ci_class os on os.id = o.source_class_id
                      join ci_class ot on ot.id = o.target_class_id
                      where o.rel_type_id = old.rel_type_id
                        and (o.source_class_id, o.target_class_id) <> (old.source_class_id, old.target_class_id)
                        and os.path @> sk.path and ot.path @> tk.path);
    if n > 0 then
        raise exception '% live % relationship(s) need this rule: remove them first', n, rt using errcode = 'CMD01';
    end if;
    return old;
end $$;

-- Triggers of one event run in name order: the administrator check first, the history last.
create trigger ci_class_0_admin before insert or update or delete on ci_class
    for each row execute function trg_metamodel_admin();
create trigger attr_def_0_admin before insert or update or delete on attr_def
    for each row execute function trg_metamodel_admin();
create trigger rel_type_0_admin before insert or update or delete on rel_type
    for each row execute function trg_metamodel_admin();
create trigger rel_rule_0_admin before insert or update or delete on rel_rule
    for each row execute function trg_metamodel_admin();

create trigger ci_class_1_rules before update or delete on ci_class
    for each row execute function trg_ci_class_rules();
create trigger attr_def_1_rules before insert or update on attr_def
    for each row execute function trg_attr_def_rules();
create trigger rel_type_1_rules before update on rel_type
    for each row execute function trg_rel_type_rules();
create trigger rel_rule_1_rules before update or delete on rel_rule
    for each row execute function trg_rel_rule_rules();

create trigger ci_class_9_history after insert or update or delete on ci_class
    for each row execute function trg_metamodel_history();
create trigger attr_def_9_history after insert or update or delete on attr_def
    for each row execute function trg_metamodel_history();
create trigger rel_type_9_history after insert or update or delete on rel_type
    for each row execute function trg_metamodel_history();
create trigger rel_rule_9_history after insert or update or delete on rel_rule
    for each row execute function trg_metamodel_history();

-- 5. Reading the metamodel -----------------------------------------------------------------------------------------

-- The version of the metamodel: the id of its latest change, 0 before any. It grows with every change.
create function metamodel_version() returns bigint
language sql stable set search_path = cmdb, public as $$
    select coalesce(max(id), 0) from metamodel.history
$$;

-- An attribute as the API gives it.
create function metamodel_attribute(p_class_id smallint, p_code text) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select jsonb_build_object(
        'code', a.code, 'label', a.label, 'data_type', a.data_type, 'enum_values', to_jsonb(a.enum_values),
        'ref_class', rc.code, 'is_required', a.is_required, 'help_text', a.help_text)
    from attr_def a left join ci_class rc on rc.id = a.ref_class_id
    where a.class_id = p_class_id and a.code = p_code
$$;

-- A class as the API gives it, with its own attributes (not the inherited ones) and its number of live items. Run as
-- the caller: with reading by organization on (migration 0016), only the items the caller may read are counted.
create function metamodel_class(p_id smallint) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select jsonb_build_object(
        'code', k.code, 'label', k.label, 'parent', p.code, 'description', k.description,
        'is_abstract', k.is_abstract, 'deprecated', k.deprecated, 'depth', nlevel(k.path) - 1,
        'items', (select count(*) from ci c where c.class_id = k.id and c.deleted_at is null),
        'attributes', (select coalesce(jsonb_agg(metamodel_attribute(a.class_id, a.code) order by a.code), '[]'::jsonb)
                       from attr_def a where a.class_id = k.id))
    from ci_class k left join ci_class p on p.id = k.parent_id
    where k.id = p_id
$$;

-- A relationship type as the API gives it, with its number of live relationships (as the caller, like the items).
create function metamodel_rel_type(p_id smallint) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select jsonb_build_object(
        'code', t.code, 'forward_label', t.forward_label, 'reverse_label', t.reverse_label,
        'impact_flows', t.impact_flows, 'provider_mode', t.provider_mode, 'is_symmetric', t.is_symmetric,
        'is_containment', t.is_containment,
        'relationships', (select count(*) from ci_rel r where r.rel_type_id = t.id and r.deleted_at is null))
    from rel_type t
    where t.id = p_id
$$;

-- A relationship rule as the API gives it. `impact_flows` null: the relationship type's own direction.
create function metamodel_rel_rule(p_type smallint, p_source smallint, p_target smallint) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select jsonb_build_object(
        'rel_type', t.code, 'source_class', s.code, 'target_class', g.code, 'max_targets', r.max_targets,
        'impact_flows', r.impact_flows)
    from rel_rule r
    join rel_type t on t.id = r.rel_type_id
    join ci_class s on s.id = r.source_class_id
    join ci_class g on g.id = r.target_class_id
    where r.rel_type_id = p_type and r.source_class_id = p_source and r.target_class_id = p_target
$$;

-- The whole metamodel: its version, the classes (parents first) with their own attributes, the relationship types and
-- the relationship rules.
create function metamodel() returns jsonb
language sql stable set search_path = cmdb, public as $$
    select jsonb_build_object(
        'version', metamodel_version(),
        'classes', (select coalesce(jsonb_agg(metamodel_class(k.id) order by k.path), '[]'::jsonb) from ci_class k),
        'rel_types', (select coalesce(jsonb_agg(metamodel_rel_type(t.id) order by t.code), '[]'::jsonb)
                      from rel_type t),
        'rel_rules', (select coalesce(jsonb_agg(metamodel_rel_rule(r.rel_type_id, r.source_class_id, r.target_class_id)
                                                order by t.code, s.path, g.path), '[]'::jsonb)
                      from rel_rule r
                      join rel_type t on t.id = r.rel_type_id
                      join ci_class s on s.id = r.source_class_id
                      join ci_class g on g.id = r.target_class_id))
$$;

-- The latest changes of the metamodel, newest first, with their change set (null when written without one).
create function metamodel_history(p_limit int) returns jsonb
language sql stable set search_path = cmdb, public as $$
    select coalesce(jsonb_agg(jsonb_build_object(
        'id', h.id, 'at', h.at, 'kind', h.kind, 'item', h.item, 'op', h.op, 'diff', h.diff,
        'change_set', case when cs.id is not null then jsonb_build_object(
            'id', cs.id, 'actor', cs.actor, 'actor_subject', cs.actor_subject, 'origin', cs.origin,
            'reason', cs.reason, 'ticket_ref', cs.ticket_ref, 'request_id', cs.request_id) end)
        order by h.id desc), '[]'::jsonb)
    from (select * from metamodel.history order by id desc limit p_limit) h
    left join change_set cs on cs.id = h.change_set_id
$$;

-- 6. Changing the metamodel ------------------------------------------------------------------------------------------
-- Each function checks the caller first (CMD03), then its input (CMD01, with a plain message), then writes. A code
-- that exists already raises unique_violation (the API answers 409). Unknown class or type in the path: null (404).

-- Raise CMD01 unless p_code is a valid code.
create function metamodel_check_code(p_code text) returns void
language plpgsql immutable set search_path = cmdb, public as $$
begin
    if p_code is null or p_code !~ '^[a-z][a-z0-9_]*$' or length(p_code) > 50 then
        raise exception 'a code starts with a lower-case letter and has only lower-case letters, digits and _ '
                        '(at most 50): "%"', coalesce(p_code, '') using errcode = 'CMD01';
    end if;
end $$;

-- Raise CMD01 when a label is missing or empty.
create function metamodel_check_label(p_label text, p_what text default 'the label') returns void
language plpgsql immutable set search_path = cmdb, public as $$
begin
    if coalesce(btrim(p_label), '') = '' then
        raise exception '% is empty', p_what using errcode = 'CMD01';
    end if;
end $$;

-- Check the type of an attribute, its list of values and the class of a reference; return the id of that class.
create function metamodel_check_type(p_type text, p_enum text[], p_ref text) returns smallint
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_ref smallint;
begin
    if p_type is null or p_type not in ('string', 'text', 'markdown', 'int', 'decimal', 'bool', 'date', 'timestamp',
                                        'enum', 'ip', 'cidr', 'mac', 'ci_ref', 'json', 'url', 'email', 'phone',
                                        'duration') then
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

-- Did this class, relationship type or rule come with Cairn (a migration)? Those added through the API have an
-- insert with a change set in the history; `p_item` is the item as the history names it. Code names the built-in
-- ones (impact, high availability, locations), so some of their settings stay.
create function metamodel_builtin(p_kind text, p_item text) returns boolean
language sql stable set search_path = cmdb, public as $$
    select not exists (select 1 from metamodel.history h
                       where h.kind = p_kind and h.item = p_item and h.op = 'I' and h.change_set_id is not null)
$$;

-- The text values of a JSON array, or null when it is not an array.
create function metamodel_text_array(p_value jsonb) returns text[]
language sql immutable set search_path = cmdb, public as $$
    select case when jsonb_typeof(p_value) = 'array' then array(select jsonb_array_elements_text(p_value)) end
$$;

-- Give p_value to every live item of the class p_class_id (and its subclasses) that has no value for p_code, so the
-- attribute can become required. Each item gets a new version in the change set of the transaction. Nothing when
-- p_value is null. The lock (share row exclusive: share mode, and only one at a time, so two fills do not deadlock)
-- holds new items until the transaction ends, so none is left without a value when the attribute becomes required.
create function metamodel_fill(p_class_id smallint, p_code text, p_value jsonb) returns void
language plpgsql set search_path = cmdb, public as $$
declare
    a attr_def;
begin
    if p_value is null or p_value = 'null'::jsonb then
        return;
    end if;
    select * into a from attr_def where class_id = p_class_id and code = p_code;
    if not attr_value_ok(a.data_type, a.enum_values, a.ref_class_id, p_value) then
        raise exception 'the value to fill is not a valid % value', a.data_type using errcode = 'CMD01';
    end if;
    lock table ci in share row exclusive mode;
    update ci c set attrs = c.attrs || jsonb_build_object(p_code, p_value)
    where c.deleted_at is null and not c.attrs ? p_code
      and c.class_id in (select k.id from ci_class k
                         where k.path <@ (select path from ci_class where id = p_class_id));
end $$;

-- Add a class under p_parent. Its code is final.
create function metamodel_create_class(p_code text, p_label text, p_parent text, p_description text,
                                       p_abstract boolean)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    parent ci_class;
    new_id smallint;
begin
    perform metamodel_check_admin();
    perform metamodel_check_code(p_code);
    perform metamodel_check_label(p_label);
    select * into parent from ci_class where code = p_parent;
    if parent.id is null then
        raise exception 'unknown parent class "%"', coalesce(p_parent, '') using errcode = 'CMD01';
    end if;
    if exists (select 1 from ci_class d where d.path @> parent.path and d.deprecated) then
        raise exception 'class % is deprecated: no new classes under it', parent.code using errcode = 'CMD01';
    end if;
    if exists (select 1 from ci_class where code = p_code) then
        raise exception 'a class with the code % exists already', p_code using errcode = 'unique_violation';
    end if;
    insert into ci_class (code, label, parent_id, is_abstract, description)
    values (p_code, btrim(p_label), parent.id, coalesce(p_abstract, false), nullif(btrim(p_description), ''))
    returning id into new_id;
    return metamodel_class(new_id);
end $$;

-- Change the label, the description, the abstract flag or the deprecated flag of a class: the keys of p_changes that
-- are present. Null when the class does not exist.
create function metamodel_update_class(p_code text, p_changes jsonb)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    k ci_class;
begin
    perform metamodel_check_admin();
    select * into k from ci_class where code = p_code for update;
    if k.id is null then
        return null;
    end if;
    if p_changes ? 'label' then
        perform metamodel_check_label(p_changes ->> 'label');
    end if;
    if k.parent_id is null and coalesce((p_changes ->> 'deprecated')::boolean, false) then
        raise exception 'the root class cannot be deprecated' using errcode = 'CMD01';
    end if;
    update ci_class set
        label = case when p_changes ? 'label' then btrim(p_changes ->> 'label') else label end,
        description = case when p_changes ? 'description' then nullif(btrim(p_changes ->> 'description'), '')
                           else description end,
        is_abstract = coalesce((p_changes ->> 'is_abstract')::boolean, is_abstract),
        deprecated = coalesce((p_changes ->> 'deprecated')::boolean, deprecated)
    where id = k.id;
    return metamodel_class(k.id);
end $$;

-- Delete a class that was added through the API and never used: no subclass, no item (live or deleted), no attribute
-- of another class that refers to it, no right ever set on it. Its own attributes and the rules that name it go with
-- it. Returns its code; null when it does not exist.
create function metamodel_delete_class(p_code text)
returns text language plpgsql set search_path = cmdb, public as $$
declare
    k ci_class;
begin
    perform metamodel_check_admin();
    select * into k from ci_class where code = p_code for update;
    if k.id is null then
        return null;
    end if;
    if k.parent_id is null then
        raise exception 'the root class cannot be deleted' using errcode = 'CMD01';
    end if;
    -- A class that came with a migration may be named in code (impact, high availability, locations): it stays.
    if metamodel_builtin('class', k.code) then
        raise exception 'class % comes with Cairn: deprecate it instead', k.code using errcode = 'CMD01';
    end if;
    if exists (select 1 from ci_class where parent_id = k.id) then
        raise exception 'class % has subclasses: delete them first', k.code using errcode = 'CMD01';
    end if;
    if exists (select 1 from ci where class_id = k.id) then
        raise exception 'class % has items (deleted items count too): deprecate it instead', k.code
            using errcode = 'CMD01';
    end if;
    if exists (select 1 from attr_def where ref_class_id = k.id and class_id <> k.id) then
        raise exception 'attributes of other classes refer to class %: change them first', k.code
            using errcode = 'CMD01';
    end if;
    if exists (select 1 from rights.class_right where class_id = k.id)
       or exists (select 1 from rights.class_right_history where class_id = k.id) then
        raise exception 'rights were set on class %: deprecate it instead', k.code using errcode = 'CMD01';
    end if;
    delete from rel_rule where source_class_id = k.id or target_class_id = k.id;
    delete from attr_def where class_id = k.id;
    delete from ci_class where id = k.id;
    return k.code;
end $$;

-- Add an attribute to class p_class: p_attr has code, label, data_type, enum_values, ref_class, is_required, help_text
-- and fill_value. When it is required and live items of the class have no value, fill_value is given to them first
-- (else the trigger refuses). Null when the class does not exist.
create function metamodel_create_attribute(p_class text, p_attr jsonb)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    k ci_class;
    v_code text := p_attr ->> 'code';
    v_type text := p_attr ->> 'data_type';
    v_enum text[] := metamodel_text_array(p_attr -> 'enum_values');
    v_required boolean := coalesce((p_attr ->> 'is_required')::boolean, false);
    v_fill jsonb := nullif(p_attr -> 'fill_value', 'null'::jsonb);
    v_ref smallint;
    v_other text;
begin
    perform metamodel_check_admin();
    select * into k from ci_class where code = p_class;
    if k.id is null then
        return null;
    end if;
    perform metamodel_check_code(v_code);
    if v_code in ('class', 'name', 'lifecycle', 'organization', 'criticality') then
        raise exception 'the code % is reserved: every item has a %', v_code, v_code using errcode = 'CMD01';
    end if;
    perform metamodel_check_label(p_attr ->> 'label');
    v_ref := metamodel_check_type(v_type, v_enum, p_attr ->> 'ref_class');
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
    insert into attr_def (class_id, code, label, data_type, enum_values, ref_class_id, is_required, help_text)
    values (k.id, v_code, btrim(p_attr ->> 'label'), v_type, v_enum, v_ref, v_required and v_fill is null,
            nullif(btrim(p_attr ->> 'help_text'), ''));
    if v_required and v_fill is not null then
        perform metamodel_fill(k.id, v_code, v_fill);
        update attr_def set is_required = true where class_id = k.id and code = v_code;
    end if;
    return metamodel_attribute(k.id, v_code);
end $$;

-- Change an attribute of class p_class (defined on that class, not inherited): the keys of p_changes that are present,
-- among label, data_type, enum_values, ref_class, is_required, help_text and fill_value. A new type that is not enum
-- (or ci_ref) drops the list of values (or the class) unless they are given. Null when the class or the attribute
-- does not exist.
create function metamodel_update_attribute(p_class text, p_code text, p_changes jsonb)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    k ci_class;
    a attr_def;
    v_type text;
    v_enum text[];
    v_ref_code text;
    v_ref smallint;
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

-- Raise CMD01 unless p_value is a direction of impact (null allowed when p_nullable).
create function metamodel_check_flow(p_value text, p_nullable boolean) returns void
language plpgsql immutable set search_path = cmdb, public as $$
begin
    if (p_value is null and not p_nullable)
       or (p_value is not null and p_value not in ('none', 'to_source', 'to_target', 'both')) then
        raise exception 'the direction of impact is none, to_source, to_target or both' using errcode = 'CMD01';
    end if;
end $$;

-- Add a relationship type: p has code, forward_label, reverse_label, impact_flows, provider_mode, is_symmetric and
-- is_containment. Its code is final.
create function metamodel_create_rel_type(p jsonb)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    new_id smallint;
    v_flows text := coalesce(p ->> 'impact_flows', 'to_source');
    v_mode text := coalesce(p ->> 'provider_mode', 'all_required');
begin
    perform metamodel_check_admin();
    perform metamodel_check_code(p ->> 'code');
    perform metamodel_check_label(p ->> 'forward_label', 'the label from the source');
    perform metamodel_check_label(p ->> 'reverse_label', 'the label from the target');
    perform metamodel_check_flow(v_flows, false);
    if v_mode not in ('all_required', 'any_of') then
        raise exception 'the provider mode is all_required or any_of' using errcode = 'CMD01';
    end if;
    if exists (select 1 from rel_type where code = p ->> 'code') then
        raise exception 'a relationship type with the code % exists already', p ->> 'code'
            using errcode = 'unique_violation';
    end if;
    insert into rel_type (code, forward_label, reverse_label, impact_flows, provider_mode, is_symmetric,
                          is_containment)
    values (p ->> 'code', btrim(p ->> 'forward_label'), btrim(p ->> 'reverse_label'), v_flows, v_mode,
            coalesce((p ->> 'is_symmetric')::boolean, false), coalesce((p ->> 'is_containment')::boolean, false))
    returning id into new_id;
    return metamodel_rel_type(new_id);
end $$;

-- Change a relationship type: the keys of p_changes that are present, among forward_label, reverse_label,
-- impact_flows, provider_mode, is_symmetric and is_containment. Null when it does not exist.
create function metamodel_update_rel_type(p_code text, p_changes jsonb)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    t rel_type;
begin
    perform metamodel_check_admin();
    select * into t from rel_type where code = p_code for update;
    if t.id is null then
        return null;
    end if;
    if p_changes ? 'forward_label' then
        perform metamodel_check_label(p_changes ->> 'forward_label', 'the label from the source');
    end if;
    if p_changes ? 'reverse_label' then
        perform metamodel_check_label(p_changes ->> 'reverse_label', 'the label from the target');
    end if;
    if p_changes ? 'impact_flows' then
        perform metamodel_check_flow(p_changes ->> 'impact_flows', false);
    end if;
    if p_changes ? 'provider_mode' and coalesce(p_changes ->> 'provider_mode', '') not in ('all_required', 'any_of')
    then
        raise exception 'the provider mode is all_required or any_of' using errcode = 'CMD01';
    end if;
    -- Impact, high availability and the location tree read these of the built-in types.
    if (coalesce((p_changes ->> 'is_symmetric')::boolean, t.is_symmetric) <> t.is_symmetric
        or coalesce((p_changes ->> 'is_containment')::boolean, t.is_containment) <> t.is_containment)
       and metamodel_builtin('rel_type', t.code) then
        raise exception 'relationship type % comes with Cairn: its symmetry and containment cannot change', t.code
            using errcode = 'CMD01';
    end if;
    update rel_type set
        forward_label = case when p_changes ? 'forward_label' then btrim(p_changes ->> 'forward_label')
                             else forward_label end,
        reverse_label = case when p_changes ? 'reverse_label' then btrim(p_changes ->> 'reverse_label')
                             else reverse_label end,
        impact_flows = coalesce(p_changes ->> 'impact_flows', impact_flows),
        provider_mode = coalesce(p_changes ->> 'provider_mode', provider_mode),
        is_symmetric = coalesce((p_changes ->> 'is_symmetric')::boolean, is_symmetric),
        is_containment = coalesce((p_changes ->> 'is_containment')::boolean, is_containment)
    where id = t.id;
    return metamodel_rel_type(t.id);
end $$;

-- Raise CMD01 unless a maximum number of targets is null (no limit) or a whole number from 1.
create function metamodel_check_max(p_value jsonb) returns int
language plpgsql immutable set search_path = cmdb, public as $$
begin
    if p_value is null or p_value = 'null'::jsonb then
        return null;
    end if;
    if jsonb_typeof(p_value) <> 'number' or (p_value #>> '{}')::numeric <> trunc((p_value #>> '{}')::numeric)
       or (p_value #>> '{}')::numeric not between 1 and 2147483647 then
        raise exception 'the maximum number of targets is a whole number from 1, or none' using errcode = 'CMD01';
    end if;
    return (p_value #>> '{}')::int;
end $$;

-- Allow a relationship type between two classes (and their subclasses): p has rel_type, source_class, target_class,
-- max_targets (null: no limit) and impact_flows (null: the type's own direction).
create function metamodel_create_rel_rule(p jsonb)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    v_type smallint := (select id from rel_type where code = p ->> 'rel_type');
    v_source smallint := (select id from ci_class where code = p ->> 'source_class');
    v_target smallint := (select id from ci_class where code = p ->> 'target_class');
    v_max int;
begin
    perform metamodel_check_admin();
    if v_type is null then
        raise exception 'unknown relationship type "%"', coalesce(p ->> 'rel_type', '') using errcode = 'CMD01';
    end if;
    if v_source is null or v_target is null then
        raise exception 'unknown class "%"', case when v_source is null then coalesce(p ->> 'source_class', '')
                                                  else coalesce(p ->> 'target_class', '') end
            using errcode = 'CMD01';
    end if;
    v_max := metamodel_check_max(p -> 'max_targets');
    perform metamodel_check_flow(p ->> 'impact_flows', true);
    if exists (select 1 from rel_rule
               where rel_type_id = v_type and source_class_id = v_source and target_class_id = v_target) then
        raise exception 'this rule exists already' using errcode = 'unique_violation';
    end if;
    insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets, impact_flows)
    values (v_type, v_source, v_target, v_max, p ->> 'impact_flows');
    return metamodel_rel_rule(v_type, v_source, v_target);
end $$;

-- Change the maximum number of targets or the direction of impact of a rule: the keys of p_changes that are present
-- (null: no limit, the type's own direction). Null when the rule does not exist.
create function metamodel_update_rel_rule(p_type text, p_source text, p_target text, p_changes jsonb)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    r rel_rule;
    cap int;
begin
    perform metamodel_check_admin();
    select x.* into r from rel_rule x
    join rel_type t on t.id = x.rel_type_id and t.code = p_type
    join ci_class s on s.id = x.source_class_id and s.code = p_source
    join ci_class g on g.id = x.target_class_id and g.code = p_target
    for update of x;
    if r.rel_type_id is null then
        return null;
    end if;
    cap := case when p_changes ? 'max_targets' then metamodel_check_max(p_changes -> 'max_targets')
                else r.max_targets end;
    if p_changes ? 'impact_flows' then
        perform metamodel_check_flow(p_changes ->> 'impact_flows', true);
    end if;
    -- The location tree (migration 0018) needs one place per item: the built-in located_in rules keep their maximum.
    if p_type = 'located_in' and r.max_targets is not null and (cap is null or cap > r.max_targets)
       and metamodel_builtin('rel_rule', format('%s: %s to %s', p_type, p_source, p_target)) then
        raise exception 'this located_in rule comes with Cairn: its maximum (%) cannot be raised or removed',
            r.max_targets using errcode = 'CMD01';
    end if;
    update rel_rule set
        max_targets = cap,
        impact_flows = case when p_changes ? 'impact_flows' then p_changes ->> 'impact_flows' else impact_flows end
    where rel_type_id = r.rel_type_id and source_class_id = r.source_class_id and target_class_id = r.target_class_id;
    return metamodel_rel_rule(r.rel_type_id, r.source_class_id, r.target_class_id);
end $$;

-- Delete a rule added through the API that no live relationship needs (the trigger checks it). Returns the type's
-- code; null when the rule does not exist.
create function metamodel_delete_rel_rule(p_type text, p_source text, p_target text)
returns text language plpgsql set search_path = cmdb, public as $$
declare
    r rel_rule;
begin
    perform metamodel_check_admin();
    select x.* into r from rel_rule x
    join rel_type t on t.id = x.rel_type_id and t.code = p_type
    join ci_class s on s.id = x.source_class_id and s.code = p_source
    join ci_class g on g.id = x.target_class_id and g.code = p_target
    for update of x;
    if r.rel_type_id is null then
        return null;
    end if;
    if metamodel_builtin('rel_rule', format('%s: %s to %s', p_type, p_source, p_target)) then
        raise exception 'this rule comes with Cairn: it cannot be deleted' using errcode = 'CMD01';
    end if;
    delete from rel_rule
    where rel_type_id = r.rel_type_id and source_class_id = r.source_class_id and target_class_id = r.target_class_id;
    return p_type;
end $$;
