-- Phase 6, step 1: the filter engine (roadmap 6.1, part 1; design docs/design/phase6-search-quality-reporting.md,
-- section 2; ADR 0052), in the schema `cmdb`.
--
-- A query is a JSON document: a class, a filter (`where`: field tests in groups `and`, `or`, `not`), the columns to
-- show, a sort order and `include_obsolete`. The functions below check it against the metamodel and build one SQL
-- statement, which `cmdb.search_json` runs with `execute ... using`. The rules that keep it safe (ADR 0052):
--
-- 1. Values stay in the parameter. The built statement reads every value of the query from its first parameter
--    (`$1`, the whole query) by a path such as `$1 #> '{where,and,0,value}'`. A path holds fixed key names and
--    positions the engine counts itself. No value of the query is ever written into the text.
-- 2. Names come from the metamodel. A field is one of the fixed names below, or `attr:<code>`, whose code is read
--    from `cmdb.attr_def` and written with format('%L'). Classes are written as ids read from `cmdb.ci_class`. A name
--    that is not in the tables is an error before any text is built.
-- 3. Everything else is a constant: operators, sort directions and group words are chosen with `case` from fixed
--    lists.
-- 4. Every function is SECURITY INVOKER: the statement runs as the caller, so the policies of migration 0016 filter
--    every item, total and sort position. `cmdb.search_json` is STABLE, so PostgreSQL itself refuses any write in the
--    statement it runs.
-- 5. Cost guards: 32 kB of JSON, 50 conditions (groups count), groups 5 levels deep, 200 values in one `in`, 30
--    columns, 3 sort keys, 200 items per page, offset up to 10,000. The API also sets a `statement_timeout` for the
--    transaction of a search (10 seconds) in the set-up statement of the session.
--
-- Not in this step (the places are kept): link tests (`rel`), contact tests (`contact`) and `identifier:<kind>`
-- fields (step 2), the key `text` (step 3), the key `at` (step 10), the modes `groups`, `ids` and `rows` of
-- `cmdb.filter_sql` (steps 5, 11, 13). Each one is refused today with a plain message.
--
-- Errors of a query use SQLSTATE CMD01 (the API answers 422) with a message that starts with the place in the query
-- (`where.and[0]`) and never holds a value of the data.
--
-- No table, no index, no SECURITY DEFINER function, no new extension. `pg_input_is_valid` needs PostgreSQL 16 or
-- later.
--
-- Undo: drop the functions cmdb.search_json, cmdb.filter_check, cmdb.filter_fields, cmdb.filter_sql,
-- cmdb.filter_order, cmdb.filter_columns, cmdb.filter_where, cmdb.filter_top, cmdb.filter_node, cmdb.filter_test,
-- cmdb.filter_field, cmdb.filter_attr_expr, cmdb.filter_attr_defs, cmdb.filter_classes, cmdb.filter_value_ok, cmdb.filter_cast,
-- cmdb.filter_words, cmdb.filter_ops, cmdb.filter_like_text, cmdb.filter_name, cmdb.filter_error and
-- cmdb.filter_place. No data is changed.
set local search_path = cmdb, public;

-- 1. Small helpers ---------------------------------------------------------------------------------------------------

-- The place of a part of the query, for messages: {where,and,0,or,2} gives `where.and[0].or[2]`. A path holds only
-- fixed key names and positions the engine counted.
create function cmdb.filter_place(p_path text[]) returns text
language sql immutable as $$
    select string_agg(case when u.e ~ '^[0-9]+$' then '[' || u.e || ']'
                           when u.n = 1 then u.e else '.' || u.e end, '' order by u.n)
    from unnest(p_path) with ordinality as u(e, n)
$$;

-- Refuse a query: CMD01 with the place in the query and a plain message.
create function cmdb.filter_error(p_path text[], p_message text) returns void
language plpgsql immutable as $$
begin
    raise exception '%', case when coalesce(cardinality(p_path), 0) = 0 then p_message
                              else cmdb.filter_place(p_path) || ': ' || p_message end
        using errcode = 'CMD01';
end $$;

-- A name of the query as a message may show it: only when it looks like a field name, else a neutral word.
create function cmdb.filter_name(p_name text) returns text
language sql immutable as $$
    select case when p_name ~ '^[a-z][a-z0-9_]{0,62}(:[a-z][a-z0-9_]{0,62})?$' then p_name else 'this name' end
$$;

-- A text as a LIKE pattern finds it: the backslash, `%` and `_` lose their meaning.
create function cmdb.filter_like_text(p_text text) returns text
language sql immutable as $$
    select replace(replace(replace(p_text, '\', '\\'), '%', '\%'), '_', '\_')
$$;

-- The operators of a kind of field (design section 2.4). `criticality` is a list value compared by its rank too.
create function cmdb.filter_ops(p_kind text) returns text[]
language sql immutable as $$
    select case p_kind
        when 'id' then array['eq', 'in']
        when 'class' then array['eq', 'in']
        when 'text' then array['eq', 'ne', 'in', 'contains', 'starts_with', 'ends_with', 'is_set']
        when 'number' then array['eq', 'ne', 'lt', 'le', 'gt', 'ge', 'between', 'in', 'is_set']
        when 'date' then array['eq', 'lt', 'le', 'gt', 'ge', 'between', 'is_set', 'older_than', 'within_next']
        when 'timestamp' then array['eq', 'lt', 'le', 'gt', 'ge', 'between', 'is_set', 'older_than', 'within_next']
        when 'duration' then array['lt', 'le', 'gt', 'ge', 'is_set']
        when 'bool' then array['eq', 'is_set']
        when 'list' then array['eq', 'ne', 'in', 'is_set']
        when 'criticality' then array['eq', 'ne', 'in', 'is_set', 'lt', 'le', 'gt', 'ge']
        when 'network' then array['eq', 'in_subnet', 'is_set']
        when 'ref' then array['eq', 'in', 'is_set']
        when 'org' then array['eq', 'in', 'is_set']
        when 'json' then array['is_set']
    end
$$;

-- What a value of a kind must be, in words, for messages. The codes of a list come from the metamodel.
create function cmdb.filter_words(p_kind text, p_vals jsonb) returns text
language sql immutable as $$
    select case p_kind
        when 'id' then 'an id (a UUID)'
        when 'ref' then 'an id (a UUID)'
        when 'org' then 'the id of an organization (a UUID)'
        when 'class' then 'the code of a class'
        when 'text' then 'a text of at most 1,000 characters'
        when 'number' then 'a number'
        when 'date' then 'a date (YYYY-MM-DD)'
        when 'timestamp' then 'a date and time (ISO 8601, for example 2026-12-01T08:00:00Z)'
        when 'duration' then 'a duration in ISO 8601 format, at most 1,000 years (for example P30D or PT4H)'
        when 'bool' then 'true or false'
        when 'network' then 'an IP address'
        when 'subnet' then 'a network (for example 10.1.0.0/16)'
        when 'list' then 'one of: ' || (select string_agg(v ->> 'code', ', ' order by n)
                                        from jsonb_array_elements(p_vals) with ordinality as x(v, n))
        when 'criticality' then 'one of: critical, high, medium, low'
    end
$$;

-- Is a JSON value of the query a valid value of a kind? Never raises: a bad value gives false. A list value must be
-- one of `p_vals` (codes read from the metamodel).
create function cmdb.filter_value_ok(p_kind text, p_value jsonb, p_vals jsonb) returns boolean
language sql stable as $$
    select coalesce(case
        when jsonb_typeof(p_value) is distinct from case p_kind when 'number' then 'number' when 'bool' then 'boolean'
                                                                 else 'string' end then false
        when p_kind in ('id', 'ref', 'org') then pg_input_is_valid(p_value #>> '{}', 'uuid')
        when p_kind = 'text' then length(p_value #>> '{}') <= 1000
        when p_kind in ('number', 'bool') then true
        when p_kind = 'date' then (p_value #>> '{}') ~ '^\d{4}-\d{2}-\d{2}$' and pg_input_is_valid(p_value #>> '{}', 'date')
        when p_kind = 'timestamp' then (p_value #>> '{}') ~ '^\d{4}-\d{2}-\d{2}([T ]|$)'
                                       and pg_input_is_valid(p_value #>> '{}', 'timestamptz')
        -- At most 1,000 years: `now() - P200000Y` is out of the range of a timestamp and would stop the statement.
        when p_kind = 'duration' then (p_value #>> '{}') ~ '^P(\d+Y)?(\d+M)?(\d+W)?(\d+D)?(T(\d+H)?(\d+M)?(\d+([.,]\d+)?S)?)?$'
                                      and (p_value #>> '{}') !~ '^PT?$' and (p_value #>> '{}') !~ 'T$'
                                      and case when pg_input_is_valid(replace(p_value #>> '{}', ',', '.'), 'interval')
                                               then replace(p_value #>> '{}', ',', '.')::interval <= interval '1000 years'
                                               else false end
        when p_kind = 'network' then pg_input_is_valid(p_value #>> '{}', 'inet')
        when p_kind = 'subnet' then pg_input_is_valid(p_value #>> '{}', 'cidr')
        when p_kind = 'class' then exists (select 1 from cmdb.ci_class k where k.code = p_value #>> '{}')
        when p_kind in ('list', 'criticality') then p_vals @> jsonb_build_array(jsonb_build_object('code', p_value #>> '{}'))
    end, false)
$$;

-- The SQL text of a value of a kind, typed, from `p_json`: a path into the parameter (`($1 #> '{...}')`) or the
-- alias `e` of an element of a list. `p_json` is always text the engine wrote; this only adds casts.
create function cmdb.filter_cast(p_kind text, p_json text) returns text
language sql immutable as $$
    select case p_kind
        when 'id' then format('(%s #>> ''{}'')::uuid', p_json)
        when 'ref' then format('(%s #>> ''{}'')::uuid', p_json)
        when 'org' then format('(%s #>> ''{}'')::uuid', p_json)
        when 'text' then format('lower(%s #>> ''{}'')', p_json)
        when 'number' then format('(%s)::numeric', p_json)
        when 'date' then format('(%s #>> ''{}'')::date', p_json)
        when 'timestamp' then format('(%s #>> ''{}'')::timestamptz', p_json)
        when 'duration' then format('replace(%s #>> ''{}'', '','', ''.'')::interval', p_json)
        when 'bool' then format('(%s)::boolean', p_json)
        when 'network' then format('(%s #>> ''{}'')::inet', p_json)
        when 'subnet' then format('(%s #>> ''{}'')::cidr', p_json)
        else format('(%s #>> ''{}'')', p_json)  -- list, criticality, class: a code as text
    end
$$;

-- 2. Classes and fields ----------------------------------------------------------------------------------------------

-- The ids of the class of the query and of its subclasses; null without a class (all classes).
create function cmdb.filter_classes(p_query jsonb) returns smallint[]
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_ids smallint[];
begin
    if p_query -> 'class' is null or p_query -> 'class' = 'null'::jsonb then
        return null;
    end if;
    if jsonb_typeof(p_query -> 'class') <> 'string' then
        perform filter_error('{class}', 'must be the code of a class');
    end if;
    select array_agg(k.id order by k.id) into v_ids
    from ci_class k join ci_class r on k.path <@ r.path
    where r.code = p_query ->> 'class';
    if v_ids is null then
        perform filter_error('{class}', 'there is no class with this code');
    end if;
    return v_ids;
end $$;

-- The definitions of an attribute code that a query on these classes may use: on the classes, their parents and
-- their subclasses (p_classes holds the subclasses already). Without classes, on any class.
create function cmdb.filter_attr_defs(p_code text, p_classes smallint[]) returns setof cmdb.attr_def
language sql stable as $$
    select a.* from cmdb.attr_def a join cmdb.ci_class d on d.id = a.class_id
    where a.code = p_code
      and (p_classes is null
           or exists (select 1 from cmdb.ci_class k where k.id = any (p_classes) and d.path @> k.path))
$$;

-- The kind, the expression and the allowed values of an attribute of data type p_type. `p_raw` is the text of the
-- value (`(c.attrs ->> 'code')`, written by cmdb.filter_field). A cast is guarded, so a stored value that does not fit
-- (a deleted item from before a change of type, an item of a class outside the query) never stops the statement: it
-- compares as not set.
create function cmdb.filter_attr_expr(p_type text, p_attr text, p_raw text, p_classes smallint[])
returns table (f_kind text, f_expr text, f_vals jsonb)
language sql stable as $$
    select k.kind,
           case k.kind
               when 'text' then p_raw
               when 'list' then p_raw
               when 'number' then format('(case when jsonb_typeof(c.attrs -> %L) = ''number'' then %s::numeric end)',
                                         p_attr, p_raw)
               when 'bool' then format('(case when jsonb_typeof(c.attrs -> %L) = ''boolean'' then %s::boolean end)',
                                       p_attr, p_raw)
               when 'date' then format('(case when pg_input_is_valid(%1$s, ''date'') then %1$s::date end)', p_raw)
               when 'timestamp' then format('(case when pg_input_is_valid(%1$s, ''timestamptz'') '
                                            'then %1$s::timestamptz end)', p_raw)
               when 'duration' then format('(case when pg_input_is_valid(replace(%1$s, '','', ''.''), ''interval'') '
                                           'then replace(%1$s, '','', ''.'')::interval end)', p_raw)
               when 'network' then format('(case when pg_input_is_valid(%1$s, ''inet'') then %1$s::inet end)', p_raw)
               when 'ref' then format('(case when pg_input_is_valid(%1$s, ''uuid'') then %1$s::uuid end)', p_raw)
               when 'json' then format('(c.attrs -> %L)', p_attr)
           end,
           case when p_type = 'enum' then
                    (select jsonb_agg(jsonb_build_object('code', v.e, 'label', v.e) order by v.e)
                     from (select distinct e from cmdb.filter_attr_defs(p_attr, p_classes) a, unnest(a.enum_values) e) v)
                when p_type = 'lookup' then
                    (select jsonb_agg(jsonb_build_object('code', v.code, 'label', v.label)
                                      order by v.sort_order, v.label, v.code)
                     from (select distinct on (lv.code) lv.code, lv.label, lv.sort_order
                           from catalog.lookup_value lv
                           where lv.list_id in (select a.lookup_list_id from cmdb.filter_attr_defs(p_attr, p_classes) a)
                           order by lv.code, lv.list_id) v)
           end
    from (select case
              when p_type in ('string', 'text', 'url', 'email', 'phone', 'markdown', 'mac') then 'text'
              when p_type in ('int', 'decimal') then 'number'
              when p_type in ('enum', 'lookup') then 'list'
              when p_type in ('ip', 'cidr') then 'network'
              when p_type = 'ci_ref' then 'ref'
              else p_type  -- bool, date, timestamp, duration, json
          end as kind) k
$$;

-- A field of the query, resolved:its kind, its SQL expressions for the alias `c` (a row of cmdb.ci) as it compares,
-- as `is set`, as it sorts and as a cell, the allowed values of a list, and its canonical name. Item fields are fixed
-- names; `attr:<code>` is read from cmdb.attr_def, and the code written is the one read there (format('%L')).
create function cmdb.filter_field(p_field text, p_classes smallint[], p_path text[])
returns table (f_name text, f_kind text, f_expr text, f_set text, f_sort text, f_cell text, f_vals jsonb,
               f_attr text, f_type text)
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_types text[];
    v_raw text;
    v_eos constant text := 'cmdb.ci_end_of_support(c.product_model_id, c.os_model_id)';
begin
    f_name := p_field;
    case p_field
        when 'id' then f_kind := 'id'; f_expr := 'c.id';
        when 'name' then f_kind := 'text'; f_expr := 'c.name'; f_sort := 'lower(c.name)';
        when 'class' then
            f_kind := 'class'; f_expr := 'c.class_id';
            f_cell := '(select k.code from cmdb.ci_class k where k.id = c.class_id)'; f_sort := f_cell;
        when 'lifecycle' then
            f_kind := 'list'; f_expr := 'c.lifecycle';
            f_sort := '(select s.sort_order from cmdb.lifecycle_state s where s.code = c.lifecycle)';
            f_vals := (select jsonb_agg(jsonb_build_object('code', s.code, 'label', s.label) order by s.sort_order)
                       from lifecycle_state s);
        when 'organization' then
            f_kind := 'org'; f_expr := 'c.org_id';
            f_sort := '(select lower(o.name) from party.organization_info o where o.id = c.org_id)';
            f_cell := 'jsonb_build_object(''id'', c.org_id, ''name'', '
                      '(select o.name from party.organization_info o where o.id = c.org_id))';
        when 'criticality' then
            f_kind := 'criticality'; f_expr := 'c.criticality'; f_sort := 'cmdb.criticality_rank(c.criticality)';
            f_vals := '[{"code": "critical", "label": "Critical"}, {"code": "high", "label": "High"},
                        {"code": "medium", "label": "Medium"}, {"code": "low", "label": "Low"}]';
        when 'product_model', 'os_model' then
            f_kind := 'ref';
            f_expr := case p_field when 'product_model' then 'c.product_model_id' else 'c.os_model_id' end;
            f_sort := format('(select lower(m.name) from catalog.product_model m where m.id = %s)', f_expr);
            f_cell := format('cmdb.product_model_ref(%s)', f_expr);
        when 'end_of_support' then f_kind := 'date'; f_expr := v_eos;
        when 'eol_status' then
            f_kind := 'list'; f_expr := format('cmdb.eol_status(%s)', v_eos);
            f_sort := format('(case %s when ''ended'' then 1 when ''ending_soon'' then 2 when ''supported'' then 3 '
                             'else 4 end)', f_expr);
            f_vals := '[{"code": "ended", "label": "Ended"}, {"code": "ending_soon", "label": "Ending soon"},
                        {"code": "supported", "label": "Supported"}, {"code": "unknown", "label": "Unknown"}]';
        when 'created_at', 'updated_at', 'last_seen_at' then
            f_kind := 'timestamp';
            f_expr := case p_field when 'created_at' then 'c.created_at' when 'updated_at' then 'c.updated_at'
                                   else 'c.last_seen_at' end;
        else
            if p_field like 'identifier:%' then
                perform filter_error(p_path, 'fields of identifiers come in a later version of the search');
            elsif p_field is null or p_field not like 'attr:%' then
                perform filter_error(p_path, format('there is no field %s', filter_name(p_field)));
            end if;
            select array_agg(distinct a.data_type), min(a.code) into v_types, f_attr
            from filter_attr_defs(substr(p_field, 6), p_classes) a;
            if f_attr is null then
                perform filter_error(p_path, format('there is no attribute %s in the class of the query or its '
                                                    'subclasses', filter_name(substr(p_field, 6))));
            elsif cardinality(v_types) > 1 then
                perform filter_error(p_path, format('the attribute %s has a different type in several classes: '
                                                    'choose a class', f_attr));
            end if;
            f_name := 'attr:' || f_attr;
            f_type := v_types[1];
            v_raw := format('(c.attrs ->> %L)', f_attr);
            f_set := format('(c.attrs ? %L)', f_attr);
            f_cell := format('(c.attrs -> %L)', f_attr);
            select * into f_kind, f_expr, f_vals from filter_attr_expr(f_type, f_attr, v_raw, p_classes);
            f_sort := case when f_kind = 'json' then null when f_kind in ('text', 'list') then format('lower(%s)', v_raw)
                           else f_expr end;
            return next;
            return;
    end case;
    f_set := format('(%s is not null)', f_expr);
    f_sort := coalesce(f_sort, f_expr);
    f_cell := coalesce(f_cell, f_expr);
    return next;
end $$;

-- 3. Conditions ------------------------------------------------------------------------------------------------------

-- One field test (`{"field": ..., "op": ..., "value": ...}` at p_path) as a condition on the alias `c`. The value is
-- checked here, then read in the statement from the parameter by its path (`$1 #> '{where,...,value}'`), never
-- written into the text. A test on a field that is not set is null, not false: `not` turns null into false first
-- (cmdb.filter_node), so `not` of a test is true when the field is not set. Leaving the test bare lets PostgreSQL use
-- the indexes (GIN on attrs, trigrams on the name).
create function cmdb.filter_test(p_node jsonb, p_path text[], p_classes smallint[]) returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    f record;
    v_op text;
    v_ops text[];
    v_value jsonb := p_node -> 'value';
    v_kind text;  -- the kind of the value: the field's, a duration for the relative dates, a subnet for in_subnet
    v_p text := format('($1 #> %L::text[])', (p_path || '{value}'::text[])::text);
    v_x text;     -- the field as it compares
    v_v text;     -- the value as it compares
    v_now text;
    v_sql text;
begin
    if exists (select 1 from jsonb_object_keys(p_node) k where k not in ('field', 'op', 'value', 'subtree')) then
        perform filter_error(p_path, 'a field test has the keys field, op, value and subtree only');
    end if;
    if jsonb_typeof(p_node -> 'field') is distinct from 'string' then
        perform filter_error(p_path, 'field must be the name of a field');
    end if;
    if jsonb_typeof(p_node -> 'op') is distinct from 'string' then
        perform filter_error(p_path, 'op must be the name of an operator');
    end if;
    select * into f from filter_field(p_node ->> 'field', p_classes, p_path || '{field}'::text[]);
    v_ops := coalesce(filter_ops(f.f_kind), '{}');
    v_op := p_node ->> 'op';
    if not v_op = any (v_ops) then
        perform filter_error(p_path || '{op}'::text[], format('the operator of %s must be one of: %s',
                                                             f.f_name, array_to_string(v_ops, ', ')));
    end if;
    if p_node ? 'subtree' then
        if f.f_kind <> 'org' or jsonb_typeof(p_node -> 'subtree') <> 'boolean' then
            perform filter_error(p_path || '{subtree}'::text[], 'subtree is true or false, for organization only');
        end if;
    end if;
    -- The shape of the value, for each operator.
    v_kind := case when v_op in ('older_than', 'within_next') then 'duration' when v_op = 'in_subnet' then 'subnet'
                   else f.f_kind end;
    if v_op = 'is_set' then
        if v_value is not null and jsonb_typeof(v_value) not in ('boolean', 'null') then
            perform filter_error(p_path || '{value}'::text[], 'the value of is_set is true or false');
        end if;
        return case when v_value = 'false'::jsonb then format('(not %s)', f.f_set) else f.f_set end;
    elsif v_op in ('in', 'between') then
        if jsonb_typeof(v_value) is distinct from 'array' then
            perform filter_error(p_path || '{value}'::text[], format('the value of %s is a list', v_op));
        elsif v_op = 'in' and jsonb_array_length(v_value) not between 1 and 200 then
            perform filter_error(p_path || '{value}'::text[], 'the value of in is a list of 1 to 200 values');
        elsif v_op = 'between' and jsonb_array_length(v_value) <> 2 then
            perform filter_error(p_path || '{value}'::text[], 'the value of between is a list of 2 values');
        elsif exists (select 1 from jsonb_array_elements(v_value) e where not filter_value_ok(v_kind, e, f.f_vals)) then
            perform filter_error(p_path || '{value}'::text[],
                                 format('each value of the list must be %s', filter_words(v_kind, f.f_vals)));
        end if;
    elsif not filter_value_ok(v_kind, v_value, f.f_vals) then
        perform filter_error(p_path || '{value}'::text[], format('the value must be %s', filter_words(v_kind, f.f_vals)));
    end if;
    -- The condition. Every operator and word below is a constant.
    v_x := case when f.f_kind = 'text' then format('lower(%s)', f.f_expr) else f.f_expr end;
    v_v := filter_cast(v_kind, v_p);
    v_now := case when f.f_kind = 'date' then 'current_date' else 'now()' end;
    if f.f_kind = 'criticality' and v_op in ('lt', 'le', 'gt', 'ge') then
        v_x := format('cmdb.criticality_rank(%s)', v_x);
        v_v := format('cmdb.criticality_rank(%s)', v_v);
    end if;
    v_sql := case
        when f.f_kind = 'class' and v_op = 'eq' then
            format('%s = any (array(select k.id from cmdb.ci_class k join cmdb.ci_class r on k.path <@ r.path '
                   'where r.code = %s))', v_x, v_v)
        when f.f_kind = 'class' and v_op = 'in' then
            format('%s = any (array(select k.id from cmdb.ci_class k join cmdb.ci_class r on k.path <@ r.path '
                   'where r.code = any (array(select %s from jsonb_array_elements(%s) e))))',
                   v_x, filter_cast('class', 'e'), v_p)
        when f.f_kind = 'org' and v_op = 'eq' and p_node -> 'subtree' = 'true'::jsonb then
            format('%s in (select party.organization_subtree(%s))', v_x, v_v)
        when f.f_kind = 'org' and v_op = 'in' and p_node -> 'subtree' = 'true'::jsonb then
            format('%s in (select s.id from jsonb_array_elements(%s) e '
                   'cross join lateral party.organization_subtree(%s) s(id))', v_x, v_p, filter_cast('org', 'e'))
        when f.f_attr is not null and f.f_kind in ('list', 'bool') and v_op = 'eq' then
            -- Containment: the GIN index ci_attrs_gin serves it. The value is a code or a boolean, as stored.
            format('c.attrs @> jsonb_build_object(%L, %s)', f.f_attr, v_p)
        when v_op = 'eq' then format('%s = %s', v_x, v_v)
        when v_op = 'ne' then format('%s is distinct from %s', v_x, v_v)
        when v_op = 'lt' then format('%s < %s', v_x, v_v)
        when v_op = 'le' then format('%s <= %s', v_x, v_v)
        when v_op = 'gt' then format('%s > %s', v_x, v_v)
        when v_op = 'ge' then format('%s >= %s', v_x, v_v)
        when v_op = 'between' then
            format('%s between %s and %s', v_x,
                   filter_cast(v_kind, format('($1 #> %L::text[])', (p_path || '{value,0}'::text[])::text)),
                   filter_cast(v_kind, format('($1 #> %L::text[])', (p_path || '{value,1}'::text[])::text)))
        when v_op = 'in' then
            format('%s = any (array(select %s from jsonb_array_elements(%s) e))', v_x, filter_cast(v_kind, 'e'), v_p)
        when v_op = 'contains' then format('%s like ''%%'' || cmdb.filter_like_text(%s) || ''%%''', v_x, v_v)
        when v_op = 'starts_with' then format('%s like cmdb.filter_like_text(%s) || ''%%''', v_x, v_v)
        when v_op = 'ends_with' then format('%s like ''%%'' || cmdb.filter_like_text(%s)', v_x, v_v)
        when v_op = 'older_than' then format('%s < %s - %s', v_x, v_now, v_v)
        when v_op = 'within_next' then format('%s between %s and %s + %s', v_x, v_now, v_now, v_v)
        when v_op = 'in_subnet' then format('%s <<= %s', v_x, v_v)
    end;
    return format('(%s)', v_sql);
end $$;

-- A condition at p_path: a group (`and`, `or`: a list; `not`: one condition) or a field test. p_groups counts the
-- groups above it. Link tests (`rel`) and contact tests (`contact`) are the place of step 2.
create function cmdb.filter_node(p_node jsonb, p_path text[], p_classes smallint[], p_groups int) returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_key text;
    v_sql text;
begin
    if jsonb_typeof(p_node) is distinct from 'object' then
        perform filter_error(p_path, 'a condition must be a JSON object');
    end if;
    if p_node ? 'and' or p_node ? 'or' or p_node ? 'not' then
        v_key := case when p_node ? 'and' then 'and' when p_node ? 'or' then 'or' else 'not' end;
        if (select count(*) from jsonb_object_keys(p_node)) <> 1 then
            perform filter_error(p_path, 'a group has one key only: and, or or not');
        elsif p_groups >= 5 then
            perform filter_error(p_path, 'groups may be nested 5 levels deep at most');
        end if;
        if v_key = 'not' then
            -- Null (a test on a field that is not set) counts as false, so its `not` is true.
            return format('(not coalesce(%s, false))',
                          filter_node(p_node -> 'not', p_path || '{not}'::text[], p_classes, p_groups + 1));
        end if;
        if jsonb_typeof(p_node -> v_key) is distinct from 'array' then
            perform filter_error(p_path, format('the value of %s is a list of conditions', v_key));
        elsif jsonb_array_length(p_node -> v_key) = 0 then
            perform filter_error(p_path, format('the list of %s is empty', v_key));
        end if;
        select string_agg(filter_node(u.e, p_path || array[v_key, (u.n - 1)::text], p_classes, p_groups + 1),
                          case v_key when 'and' then ' and ' else ' or ' end order by u.n)
        into v_sql
        from jsonb_array_elements(p_node -> v_key) with ordinality as u(e, n);
        return format('(%s)', v_sql);
    elsif p_node ? 'rel' or p_node ? 'contact' then
        perform filter_error(p_path, 'link tests and contact tests come in a later version of the search');
    end if;
    return filter_test(p_node, p_path, p_classes);
end $$;

-- The checks of the whole query that come before any field: a JSON object of at most 32 kB, known keys, version 1,
-- at most 50 conditions. `text` (step 3) and `at` (step 10) are the places of later steps.
create function cmdb.filter_top(p_query jsonb) returns void
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_key text;
begin
    if jsonb_typeof(p_query) is distinct from 'object' then
        perform filter_error('{}', 'the query must be a JSON object');
    end if;
    if octet_length(p_query::text) > 32768 then
        perform filter_error('{}', 'the query is larger than 32 kB');
    end if;
    for v_key in select k from jsonb_object_keys(p_query) k order by k loop
        if v_key in ('text', 'at') then
            perform filter_error(array[v_key], 'this key comes in a later version of the search');
        elsif v_key not in ('v', 'class', 'where', 'columns', 'sort', 'include_obsolete') then
            perform filter_error('{}', format('there is no key %s in a query', filter_name(v_key)));
        end if;
    end loop;
    if p_query ? 'v' and p_query -> 'v' <> '1'::jsonb then
        perform filter_error('{v}', 'the version of the query format must be 1');
    end if;
    if p_query ? 'include_obsolete' and jsonb_typeof(p_query -> 'include_obsolete') <> 'boolean' then
        perform filter_error('{include_obsolete}', 'must be true or false');
    end if;
    if (select count(*) from jsonb_path_query(p_query -> 'where', 'strict $.** ? (@.type() == "object")')) > 50 then
        perform filter_error('{where}', 'a query has 50 conditions at most');
    end if;
end $$;

-- The condition of `where` for the alias `c`, after the checks of the whole query; `true` without a filter.
create function cmdb.filter_where(p_query jsonb) returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_classes smallint[];
begin
    perform filter_top(p_query);
    v_classes := filter_classes(p_query);
    if p_query -> 'where' is null or p_query -> 'where' = 'null'::jsonb then
        return 'true';
    end if;
    return filter_node(p_query -> 'where', '{where}', v_classes, 0);
end $$;

-- 4. Columns, sort and the statement ---------------------------------------------------------------------------------

-- The columns of the answer: their canonical names (a JSON list) and the arguments of jsonb_build_object for a row
-- `c`. Without `columns`: name, class, lifecycle, organization, criticality and end-of-support status.
create function cmdb.filter_columns(p_query jsonb, p_classes smallint[]) returns table (f_names jsonb, f_cells text)
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_cols jsonb := coalesce(nullif(p_query -> 'columns', 'null'::jsonb),
                             '["name", "class", "lifecycle", "organization", "criticality", "eol_status"]');
    v_col jsonb;
    v_n int;
    f record;
begin
    f_names := '[]';
    if jsonb_typeof(v_cols) <> 'array' then
        perform filter_error('{columns}', 'must be a list of fields');
    elsif jsonb_array_length(v_cols) not between 1 and 30 then
        perform filter_error('{columns}', 'a query shows 1 to 30 columns');
    end if;
    for v_col, v_n in select u.e, u.n - 1 from jsonb_array_elements(v_cols) with ordinality as u(e, n) loop
        if jsonb_typeof(v_col) <> 'string' then
            perform filter_error(array['columns', v_n::text], 'must be the name of a field');
        end if;
        select * into f from filter_field(v_col #>> '{}', p_classes, array['columns', v_n::text]);
        if f_names ? f.f_name then
            perform filter_error(array['columns', v_n::text], format('the column %s is there twice', f.f_name));
        end if;
        f_names := f_names || to_jsonb(f.f_name);
        f_cells := concat_ws(', ', f_cells, format('%L, %s', f.f_name, f.f_cell));
    end loop;
    return next;
end $$;

-- The sort keys: up to 3 fields with `asc` or `desc`, empty values last, then the id so the order is stable. Name when
-- missing. `f_select` adds the keys to a row `c` as sort_1 to sort_3; `f_order` orders rows that have them.
create function cmdb.filter_order(p_query jsonb, p_classes smallint[]) returns table (f_select text, f_order text)
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_sort jsonb := coalesce(nullif(p_query -> 'sort', 'null'::jsonb), '[]');
    v_key jsonb;
    v_n int;
    v_seen text[] := '{}';
    f record;
begin
    f_select := '';
    f_order := '';
    if jsonb_typeof(v_sort) <> 'array' then
        perform filter_error('{sort}', 'must be a list of sort keys');
    elsif jsonb_array_length(v_sort) > 3 then
        perform filter_error('{sort}', 'a query sorts on 3 fields at most');
    elsif jsonb_array_length(v_sort) = 0 then
        v_sort := '[{"field": "name"}]';
    end if;
    for v_key, v_n in select u.e, u.n from jsonb_array_elements(v_sort) with ordinality as u(e, n) loop
        if jsonb_typeof(v_key) <> 'object' then
            perform filter_error(array['sort', (v_n - 1)::text], 'a sort key is a JSON object');
        elsif exists (select 1 from jsonb_object_keys(v_key) k where k not in ('field', 'dir')) then
            perform filter_error(array['sort', (v_n - 1)::text], 'a sort key has the keys field and dir only');
        end if;
        if jsonb_typeof(v_key -> 'field') is distinct from 'string' then
            perform filter_error(array['sort', (v_n - 1)::text], 'field must be the name of a field');
        end if;
        if v_key ? 'dir' and (v_key -> 'dir') not in ('"asc"'::jsonb, '"desc"'::jsonb) then
            perform filter_error(array['sort', (v_n - 1)::text, 'dir'], 'must be asc or desc');
        end if;
        select * into f from filter_field(v_key ->> 'field', p_classes, array['sort', (v_n - 1)::text, 'field']);
        if f.f_sort is null then
            perform filter_error(array['sort', (v_n - 1)::text], format('%s cannot be sorted', f.f_name));
        elsif f.f_name = any (v_seen) then
            perform filter_error(array['sort', (v_n - 1)::text], format('the sort key %s is there twice', f.f_name));
        end if;
        v_seen := v_seen || f.f_name;
        f_select := f_select || format(', %s as sort_%s', f.f_sort, v_n);
        f_order := f_order || format('c.sort_%s %s nulls last, ', v_n,
                                     case when v_key -> 'dir' = '"desc"'::jsonb then 'desc' else 'asc' end);
    end loop;
    f_order := f_order || 'c.id';
    return next;
end $$;

-- The full statement of a query, for a mode. `page` (the only mode of step 1; `groups`, `ids` and `rows` come with
-- later steps): parameters $1 the query (jsonb), $2 the limit and $3 the offset (int); one JSON document with the
-- total, the page and the columns. For plan checks: `prepare q(jsonb, int, int) as <text>; explain analyze execute
-- q('<query>', 50, 0)`. The text holds no value of the query: only fixed words, paths into $1, codes and ids read from
-- the metamodel.
create function cmdb.filter_sql(p_query jsonb, p_mode text default 'page') returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_where text;
    v_classes smallint[];
    v_cols record;
    v_ord record;
begin
    if p_mode is distinct from 'page' then
        perform filter_error('{}', 'the only mode of the statement is page');
    end if;
    v_where := filter_where(p_query);
    v_classes := filter_classes(p_query);
    select * into v_cols from filter_columns(p_query, v_classes);
    select * into v_ord from filter_order(p_query, v_classes);
    return format($sql$
with hit as (
    select c.* from cmdb.ci c
    where c.deleted_at is null%s%s
      and %s),
page as (
    select c.* from (select c.*%s from hit c) c
    order by %s
    limit $2 offset $3)
select jsonb_build_object(
    'total', (select count(*) from hit), 'limit', $2, 'offset', $3, 'columns', %L::jsonb,
    'items', coalesce((select jsonb_agg(jsonb_build_object('id', c.id, 'cells', jsonb_build_object(%s)) order by %s)
                       from page c), '[]'::jsonb))
$sql$,
        case when p_query -> 'include_obsolete' = 'true'::jsonb then ''
             else E'\n      and c.lifecycle not in (select s.code from cmdb.lifecycle_state s where s.is_obsolete)' end,
        case when v_classes is null then ''
             else format(E'\n      and c.class_id = any (%L::smallint[])', v_classes::text) end,
        v_where, v_ord.f_select, v_ord.f_order, v_cols.f_names::text, v_cols.f_cells, v_ord.f_order);
end $$;

-- 5. What the API calls ----------------------------------------------------------------------------------------------

-- The errors of a query, in plain words: an empty list when it is valid. Today the first error only. Builds the
-- statement and throws it away, so the check and the search never disagree.
create function cmdb.filter_check(p_query jsonb) returns jsonb
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_message text;
begin
    perform filter_sql(p_query, 'page');
    return '[]'::jsonb;
exception when sqlstate 'CMD01' then
    get stacked diagnostics v_message = message_text;
    return jsonb_build_array(v_message);
end $$;

-- The fields a query on a class may use (for the search screen): name, label, kind, data type of an attribute,
-- operators, allowed values of a list, and whether it sorts. The item fields first, then the attributes of the class,
-- its parents and its subclasses by label; an attribute code with two data types in that set is left out (a query
-- must choose a narrower class). Null when the class does not exist.
create function cmdb.filter_fields(p_class text) returns jsonb
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_classes smallint[];
    v_out jsonb := '[]';
    v_field text;
    v_label text;
    f record;
begin
    select array_agg(k.id order by k.id) into v_classes
    from ci_class k join ci_class r on k.path <@ r.path where r.code = p_class;
    if v_classes is null then
        return null;
    end if;
    for v_field, v_label in
        select b.field, b.label
        from (values (1, 'name', 'Name'), (2, 'class', 'Class'), (3, 'lifecycle', 'Lifecycle'),
                     (4, 'organization', 'Organization'), (5, 'criticality', 'Criticality'),
                     (6, 'product_model', 'Product model'), (7, 'os_model', 'Operating system'),
                     (8, 'end_of_support', 'End of support'), (9, 'eol_status', 'End of support status'),
                     (10, 'created_at', 'Created'), (11, 'updated_at', 'Updated'), (12, 'last_seen_at', 'Last seen'),
                     (13, 'id', 'Id')) b(n, field, label)
        union all
        select a.field, a.label from (
            select 'attr:' || a.code as field, min(a.label) as label
            from attr_def a join ci_class d on d.id = a.class_id
            where exists (select 1 from ci_class k where k.id = any (v_classes) and d.path @> k.path)
            group by a.code having count(distinct a.data_type) = 1
            order by min(a.label), a.code) a
    loop
        select * into f from filter_field(v_field, v_classes, '{}');
        v_out := v_out || jsonb_build_object(
            'field', f.f_name, 'label', v_label, 'kind', f.f_kind, 'data_type', f.f_type,
            'operators', to_jsonb(filter_ops(f.f_kind)), 'values', f.f_vals, 'sortable', f.f_sort is not null);
    end loop;
    return v_out;
end $$;

-- One page of a query, as the caller: the total, the limit, the offset, the columns and the items, each with its id
-- and its cells by column. Runs the statement of cmdb.filter_sql with the query as $1. STABLE: PostgreSQL refuses any
-- write in what it runs. JIT is off, as in the read functions of `vuln`: the planner would compile short queries.
create function cmdb.search_json(p_query jsonb, p_limit int default 50, p_offset int default 0) returns jsonb
language plpgsql stable set search_path = cmdb, public set jit = off as $$
declare
    v_answer jsonb;
begin
    if p_limit is null or p_limit not between 1 and 200 then
        perform filter_error('{}', 'limit must be between 1 and 200');
    end if;
    if p_offset is null or p_offset not between 0 and 10000 then
        perform filter_error('{}', 'offset must be between 0 and 10,000: narrow the search or export it');
    end if;
    execute filter_sql(p_query, 'page') into v_answer using p_query, p_limit, p_offset;
    return v_answer;
end $$;
