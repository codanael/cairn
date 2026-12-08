-- CSV import of CIs and relationships. Python reads the file and sends its rows as one JSON array; these functions
-- check every row in one pass (set-based), report each problem by file line, and write only when no row has one.
-- Until reconciliation exists (docs/data-model.md principle 5 and 6), a row matches a live CI by class and name,
-- case ignored. The writes go through the usual triggers, so history and rules stay as for any other write.
-- Undo: drop the five functions; no data is changed.
set local search_path = cmdb, public;

-- The JSON value an attribute of type p_type stores for the text of a CSV cell; null when the text does not fit.
-- With p_decimal_comma (files separated by `;` or tab, as spreadsheets in many languages write them), a decimal
-- number may use a comma (12,5). In comma-separated files `1,234` is a thousands separator, so it is refused there.
create function csv_value(p_type text, p_text text, p_decimal_comma boolean default false) returns jsonb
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
        when 'text' then
            return to_jsonb(p_text);
        else
            return to_jsonb(t);
    end case;
exception when others then
    return null;
end $$;

-- The checks of import_cis() on its temp table `imp`: duplicates in the file, the live CI of each row, the attribute
-- values and the required attributes. Each problem is added to the row's messages.
create function import_cis_check(p_decimal_comma boolean)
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

-- Check, and with p_apply write, CIs from CSV rows: [{"line", "class", "name", "lifecycle", "attrs": {code: text},
-- "error"}]. Codes are lower case. An empty or missing cell changes nothing. A row creates a CI when no live CI of its class has its name,
-- updates it when one has, and is an error when several have. Returns the outcome of every row, in line order.
create function import_cis(p_rows jsonb, p_apply boolean, p_decimal_comma boolean)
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

-- The checks of import_relationships() on its temp table `imp_rel`: both ends, the rules, duplicates in the file,
-- relationships already live, and max_targets. Each problem is added to the row's messages.
create function import_relationships_check()
returns void language plpgsql set search_path = cmdb, public as $$
begin
    -- Find each end: a live CI of the class (or of a class under it) with that name, case ignored.
    update imp_rel i set source_id = s.id, target_id = g.id,
                         messages = i.messages || s.problem || g.problem
    from imp_rel i2
    cross join lateral (
        select case when count(c.id) = 1 then min(c.id::text)::uuid end as id,
               case when not exists (select 1 from ci_class where code = i2.source_class)
                        then array[format('unknown class "%s"', i2.source_class)]
                    when count(c.id) = 0 then array[format('no live %s named "%s"', i2.source_class, i2.source_name)]
                    when count(c.id) > 1 then array[format('%s live items named "%s" in %s', count(c.id),
                                                           i2.source_name, i2.source_class)]
                    else '{}'::text[] end as problem
        from ci_class k
        join ci_class sub on sub.path <@ k.path
        join ci c on c.class_id = sub.id and c.deleted_at is null and lower(c.name) = lower(i2.source_name)
        where k.code = i2.source_class) s
    cross join lateral (
        select case when count(c.id) = 1 then min(c.id::text)::uuid end as id,
               case when not exists (select 1 from ci_class where code = i2.target_class)
                        then array[format('unknown class "%s"', i2.target_class)]
                    when count(c.id) = 0 then array[format('no live %s named "%s"', i2.target_class, i2.target_name)]
                    when count(c.id) > 1 then array[format('%s live items named "%s" in %s', count(c.id),
                                                           i2.target_name, i2.target_class)]
                    else '{}'::text[] end as problem
        from ci_class k
        join ci_class sub on sub.path <@ k.path
        join ci c on c.class_id = sub.id and c.deleted_at is null and lower(c.name) = lower(i2.target_name)
        where k.code = i2.target_class) g
    where i.line = i2.line;

    create index on imp_rel (source_id, rel_type_id);
    analyze imp_rel;

    update imp_rel set messages = messages || 'an item cannot be linked to itself'::text
    where source_id is not null and source_id = target_id;

    -- A rule must allow the type between the two classes (the rule covers subclasses).
    update imp_rel i set messages = i.messages || format('no rule allows "%s" from %s to %s', i.rel_code, sk.code,
                                                         tk.code)
    from ci s join ci_class sk on sk.id = s.class_id, ci t join ci_class tk on tk.id = t.class_id
    where s.id = i.source_id and t.id = i.target_id and i.rel_type_id is not null and i.source_id <> i.target_id
      and not exists (select 1 from rel_rule r
                      join ci_class rs on rs.id = r.source_class_id and rs.path @> sk.path
                      join ci_class rt on rt.id = r.target_class_id and rt.path @> tk.path
                      where r.rel_type_id = i.rel_type_id);

    -- The same relationship twice in the file (both directions count for a symmetric type).
    update imp_rel i set messages = i.messages || format('the file has this relationship more than once (lines %s)',
                                                         d.lines)
    from (select rel_type_id, k1, k2, string_agg(line::text, ', ' order by line) as lines
          from (select line, rel_type_id,
                       case when is_symmetric then least(source_id, target_id) else source_id end as k1,
                       case when is_symmetric then greatest(source_id, target_id) else target_id end as k2
                from imp_rel where source_id is not null and target_id is not null and rel_type_id is not null) x
          group by rel_type_id, k1, k2 having count(*) > 1) d
    where i.rel_type_id = d.rel_type_id
      and (case when i.is_symmetric then least(i.source_id, i.target_id) else i.source_id end) = d.k1
      and (case when i.is_symmetric then greatest(i.source_id, i.target_id) else i.target_id end) = d.k2;

    -- Already live: nothing to do.
    update imp_rel i set rel_id = r.id
    from ci_rel r
    where r.rel_type_id = i.rel_type_id and r.deleted_at is null
      and ((r.source_ci_id = i.source_id and r.target_ci_id = i.target_id)
           or (i.is_symmetric and r.source_ci_id = i.target_id and r.target_ci_id = i.source_id));

    -- At most max_targets targets per source and type (the cap of the rule for this pair of classes), counting the
    -- other live targets and the other new targets of the file, as the ci_rel trigger does.
    update imp_rel i set messages = i.messages || format('%s allows at most %s target(s) per %s item', i.rel_code,
                                                         c.cap, c.source_class)
    from (select n.line, cap.v as cap, sk.code as source_class
          from imp_rel n
          join ci s on s.id = n.source_id join ci_class sk on sk.id = s.class_id
          join ci t on t.id = n.target_id join ci_class tk on tk.id = t.class_id
          cross join lateral (
              select min(coalesce(r.max_targets, 2147483647)) as v
              from rel_rule r
              join ci_class rs on rs.id = r.source_class_id and rs.path @> sk.path
              join ci_class rt on rt.id = r.target_class_id and rt.path @> tk.path
              where r.rel_type_id = n.rel_type_id) cap
          where n.rel_id is null and cardinality(n.messages) = 0
            and (select count(*) from ci_rel x
                 where x.source_ci_id = n.source_id and x.rel_type_id = n.rel_type_id and x.deleted_at is null
                   and x.target_ci_id <> n.target_id)
              + (select count(distinct m.target_id) from imp_rel m
                 where m.source_id = n.source_id and m.rel_type_id = n.rel_type_id and m.rel_id is null
                   and cardinality(m.messages) = 0 and m.target_id <> n.target_id)
              >= cap.v) c
    where i.line = c.line;
end $$;

-- Check, and with p_apply write, relationships from CSV rows: [{"line", "source_class", "source_name", "rel_type",
-- "target_class", "target_name", "error"}]. A class may be one that groups others (`host`). A relationship that is
-- already live, in either direction for a symmetric type, is unchanged. Returns the outcome of every row.
create function import_relationships(p_rows jsonb, p_apply boolean)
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
