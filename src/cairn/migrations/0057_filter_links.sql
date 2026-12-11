-- Phase 6, step 2: links, contacts and identifiers in the filter engine (roadmap 6.1, part 2; design
-- docs/design/phase6-search-quality-reporting.md, sections 2.1, 2.4, 2.5 and 2.8; ADR 0052 and ADR 0053), in the
-- schema `cmdb`.
--
-- Three new kinds of condition in the `where` of a query:
--
-- - A link test: `{"rel": "runs_on", "direction": "in", "where": {...}, "link": {...}, "count": {"op": "ge",
--   "value": 2}}`. True when the item has relationships of that type in that direction (`out`: the item is the
--   source; `in`: the item is the target; a symmetric type looks at both ends and needs no direction) whose item at
--   the other end matches `where`, and whose own attributes (ADR 0025) match `link`. Without `count`: at least one.
--   With `count`: the number of such relationships compared with a whole number (0 to 10,000); each side counts
--   up to that number + 1 only, which decides every operator and keeps nested counts cheap. Link tests nest 3
--   levels deep at most. A `link` filter holds groups and tests of `attr:<code>` of the relationship type only.
-- - A contact test: `{"contact": "owner", "party": "<id>", "members": true}`. True when that person or team has that
--   role on the item (party.ci_contact). With `members`, a person who is a member of the team `party` matches too
--   ("owned by team X" finds the items owned by a person of team X). Without `party`: any contact with this role.
-- - The fields `identifier:<kind>` (cmdb.ci_identifier, ADR 0024), compared on the normalized value: `eq`, `ne`
--   and `in` normalize the value of the query the way the kind does (a value the kind cannot normalize is refused);
--   `contains`, `starts_with` and `ends_with` ignore case. An item may have several identifiers of a kind: a test is true when one of them matches (`ne`:
--   when none is equal). As a column, the values as written (a JSON list, or null); as a sort key, the smallest.
--
-- The safety rules of migration 0056 (ADR 0052) stay as they are:
--
-- 1. Values stay in the parameter: the party, the count and every value of a test inside `where` and `link` are read
--    from `$1` by a path the engine builds (`$1 #> '{where,and,1,where,count,value}'`).
-- 2. Names come from the metamodel: a relationship type is read from cmdb.rel_type and written as its id; the
--    attributes of a link from cmdb.rel_attr_def, a contact role from party.contact_role and a kind of identifier
--    (with its way to normalize) from cmdb.identifier_kind, each written with format('%L') as read there.
-- 3. Words are constants: directions, count operators and aliases are chosen with `case` from fixed lists.
-- 4. SECURITY INVOKER and STABLE, run as the caller: a scoped caller sees a relationship only when they see both of
--    its ends (policy ci_rel_scoped of migration 0016), a contact when they see the item and the person or team,
--    an identifier when they see the item. So a link to an item of another unit never matches, and is not counted.
--
-- How the text reads: every condition is written for the alias `c` (the item). A link test opens a subquery on
-- cmdb.ci_rel with the alias r1, r2 or r3 (its depth), and tests the item at the other end in an inner subquery that
-- names it `c` again, so the conditions of `where` are built by the same functions; the attributes of the
-- relationship are tested on `(select rN.attrs) c(attrs)`. The aliases come from the depth the engine counts.
--
-- Replaces, of migration 0056 (their only definition): cmdb.filter_ops, cmdb.filter_words and cmdb.filter_value_ok
-- (the kind `identifier`), cmdb.filter_field (identifier fields, and attributes of a relationship type inside
-- `link`), cmdb.filter_test (identifier tests), cmdb.filter_node (link and contact tests instead of the refusal) and
-- cmdb.filter_fields (the identifier fields). New: cmdb.filter_link, cmdb.filter_contact, cmdb.filter_identifier.
--
-- No table, no index (the indexes ci_rel_out, ci_rel_in, ci_contact_uniq, ci_contact_party, ci_identifier_once and
-- ci_identifier_value serve the subqueries), no SECURITY DEFINER function, no new extension.
--
-- Undo: drop the functions cmdb.filter_link, cmdb.filter_contact and cmdb.filter_identifier; create the seven
-- functions above of migration 0056 again (with `create or replace`). No data is changed.
set local search_path = cmdb, public;

-- 1. Helpers: the kind `identifier` ----------------------------------------------------------------------------------

-- The operators of a kind of field (design section 2.4). `criticality` is a list value compared by its rank too.
create or replace function cmdb.filter_ops(p_kind text) returns text[]
language sql immutable as $$
    select case p_kind
        when 'id' then array['eq', 'in']
        when 'class' then array['eq', 'in']
        when 'text' then array['eq', 'ne', 'in', 'contains', 'starts_with', 'ends_with', 'is_set']
        when 'identifier' then array['eq', 'ne', 'in', 'contains', 'starts_with', 'ends_with', 'is_set']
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
create or replace function cmdb.filter_words(p_kind text, p_vals jsonb) returns text
language sql immutable as $$
    select case p_kind
        when 'id' then 'an id (a UUID)'
        when 'ref' then 'an id (a UUID)'
        when 'org' then 'the id of an organization (a UUID)'
        when 'class' then 'the code of a class'
        when 'text' then 'a text of at most 1,000 characters'
        when 'identifier' then 'a text of 1 to 500 characters'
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
create or replace function cmdb.filter_value_ok(p_kind text, p_value jsonb, p_vals jsonb) returns boolean
language sql stable as $$
    select coalesce(case
        when jsonb_typeof(p_value) is distinct from case p_kind when 'number' then 'number' when 'bool' then 'boolean'
                                                                 else 'string' end then false
        when p_kind in ('id', 'ref', 'org') then pg_input_is_valid(p_value #>> '{}', 'uuid')
        when p_kind = 'text' then length(p_value #>> '{}') <= 1000
        -- The length of cmdb.ci_identifier.value.
        when p_kind = 'identifier' then length(p_value #>> '{}') between 1 and 500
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

-- 2. Fields ----------------------------------------------------------------------------------------------------------

-- A field of the query, resolved: its kind, its SQL expressions for the alias `c` (a row of cmdb.ci) as it compares,
-- as `is set`, as it sorts and as a cell, the allowed values of a list, and its canonical name. Item fields are fixed
-- names; `attr:<code>` is read from cmdb.attr_def and `identifier:<kind>` from cmdb.identifier_kind, and the code
-- written is the one read there (format('%L')). Inside the `link` filter of a link test (the path holds `link`), `c`
-- is the relationship, `p_classes` holds the id of its type, and the only fields are its attributes `attr:<code>`,
-- read from cmdb.rel_attr_def.
create or replace function cmdb.filter_field(p_field text, p_classes smallint[], p_path text[])
returns table (f_name text, f_kind text, f_expr text, f_set text, f_sort text, f_cell text, f_vals jsonb,
               f_attr text, f_type text)
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_types text[];
    v_raw text;
    v_eos constant text := 'cmdb.ci_end_of_support(c.product_model_id, c.os_model_id)';
    v_from text;
begin
    f_name := p_field;
    if 'link' = any (p_path) then
        return query select * from filter_link_field(p_field, p_classes[1], p_path);
        return;
    end if;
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
                -- The identifiers of the item of this kind. No expression to compare: cmdb.filter_identifier builds
                -- the test.
                select k.code into f_attr from identifier_kind k where k.code = substr(p_field, 12);
                if f_attr is null then
                    perform filter_error(p_path, format('there is no kind of identifier %s',
                                                        filter_name(substr(p_field, 12))));
                end if;
                v_from := format('from cmdb.ci_identifier i where i.ci_id = c.id and i.kind = %L', f_attr);
                f_name := 'identifier:' || f_attr;
                f_kind := 'identifier';
                f_set := format('(exists (select 1 %s))', v_from);
                f_sort := format('(select min(lower(i.normalized)) %s)', v_from);
                f_cell := format('(select jsonb_agg(i.value order by i.normalized, i.value) %s)', v_from);
                return next;
                return;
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

-- A field of the `link` filter of a link test: an attribute `attr:<code>` of the relationship type p_type, read from
-- cmdb.rel_attr_def (ADR 0025). The alias `c` is the relationship there (`(select rN.attrs) c(attrs)`), so the
-- expressions are those of an attribute of an item; the allowed values of a list come from the definition.
create function cmdb.filter_link_field(p_field text, p_type smallint, p_path text[])
returns table (f_name text, f_kind text, f_expr text, f_set text, f_sort text, f_cell text, f_vals jsonb,
               f_attr text, f_type text)
language plpgsql stable set search_path = cmdb, public as $$
declare
    d rel_attr_def;
    v_raw text;
begin
    if p_field is null or p_field not like 'attr:%' then
        perform filter_error(p_path, 'a filter on the link tests attributes of the relationship only (attr:<code>)');
    end if;
    select * into d from rel_attr_def a where a.rel_type_id = p_type and a.code = substr(p_field, 6);
    if not found then
        perform filter_error(p_path, format('the relationship type has no attribute %s',
                                            filter_name(substr(p_field, 6))));
    end if;
    f_attr := d.code;
    f_name := 'attr:' || d.code;
    f_type := d.data_type;
    v_raw := format('(c.attrs ->> %L)', d.code);
    f_set := format('(c.attrs ? %L)', d.code);
    f_cell := format('(c.attrs -> %L)', d.code);
    select x.f_kind, x.f_expr into f_kind, f_expr from filter_attr_expr(d.data_type, d.code, v_raw, null) x;
    f_vals := case
        when d.data_type = 'enum' then
            (select jsonb_agg(jsonb_build_object('code', e, 'label', e) order by e) from unnest(d.enum_values) e)
        when d.data_type = 'lookup' then
            (select jsonb_agg(jsonb_build_object('code', lv.code, 'label', lv.label)
                              order by lv.sort_order, lv.label, lv.code)
             from catalog.lookup_value lv where lv.list_id = d.lookup_list_id)
    end;
    return next;
end $$;

-- 3. Conditions ------------------------------------------------------------------------------------------------------

-- The test of an identifier field: kind p_code (read from cmdb.identifier_kind by cmdb.filter_field), operator p_op
-- (checked), value at p_value (a path into the parameter the engine wrote). `eq`, `ne` and `in` compare the
-- normalized values (the value of the query is normalized the way of the kind, read from the table); the others
-- compare parts, case ignored. True when one identifier of the kind matches; `ne` when none is equal.
create function cmdb.filter_identifier(p_code text, p_op text, p_value text) returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_mode text;
    v_from text := format('select 1 from cmdb.ci_identifier i where i.ci_id = c.id and i.kind = %L', p_code);
    v_norm text;
begin
    select k.normalize into strict v_mode from identifier_kind k where k.code = p_code;
    v_norm := format('cmdb.normalize_identifier(%L, %s #>> ''{}'')', v_mode, p_value);
    return case p_op
        when 'eq' then format('exists (%s and i.normalized = %s)', v_from, v_norm)
        when 'ne' then format('not exists (%s and i.normalized = %s)', v_from, v_norm)
        when 'in' then format('exists (%s and i.normalized = any (array(select cmdb.normalize_identifier(%L, '
                              'e #>> ''{}'') from jsonb_array_elements(%s) e)))', v_from, v_mode, p_value)
        when 'contains' then format('exists (%s and lower(i.normalized) like ''%%'' || '
                                    'cmdb.filter_like_text(lower(%s #>> ''{}'')) || ''%%'')', v_from, p_value)
        when 'starts_with' then format('exists (%s and lower(i.normalized) like '
                                       'cmdb.filter_like_text(lower(%s #>> ''{}'')) || ''%%'')', v_from, p_value)
        when 'ends_with' then format('exists (%s and lower(i.normalized) like ''%%'' || '
                                     'cmdb.filter_like_text(lower(%s #>> ''{}'')))', v_from, p_value)
    end;
end $$;

-- One field test (`{"field": ..., "op": ..., "value": ...}` at p_path) as a condition on the alias `c`. The value is
-- checked here, then read in the statement from the parameter by its path (`$1 #> '{where,...,value}'`), never
-- written into the text. A test on a field that is not set is null, not false: `not` turns null into false first
-- (cmdb.filter_node), so `not` of a test is true when the field is not set. Leaving the test bare lets PostgreSQL use
-- the indexes (GIN on attrs, trigrams on the name).
create or replace function cmdb.filter_test(p_node jsonb, p_path text[], p_classes smallint[]) returns text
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
    if f.f_kind = 'identifier' then
        -- `eq`, `ne` and `in` compare the normalized value: a value the kind cannot normalize (a MAC address without
        -- 12 hex digits, a Git address with no path) would find nothing, or everything with `ne`. Refuse it, as a
        -- wrong IP address is refused. The message names the kind, never the value.
        if v_op in ('eq', 'ne', 'in') and exists (
            select 1 from identifier_kind k,
                 jsonb_array_elements(case when v_op = 'in' then v_value else jsonb_build_array(v_value) end) e
            where k.code = f.f_attr and normalize_identifier(k.normalize, e #>> '{}') is null) then
            perform filter_error(p_path || '{value}'::text[],
                                 format('the value must be a valid %s', (select label_noun(k.label)
                                                                         from identifier_kind k
                                                                         where k.code = f.f_attr)));
        end if;
        return format('(%s)', filter_identifier(f.f_attr, v_op, v_p));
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

-- A contact test (`{"contact": "<role>", "party": "<id>", "members": true}` at p_path) as a condition on the alias
-- `c`. The role is read from party.contact_role and written as read there; the id of the person or team is read from
-- the parameter. Its existence is not checked: an id the caller may not read just finds nothing (ADR 0052).
create function cmdb.filter_contact(p_node jsonb, p_path text[]) returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_role text;
    v_party text := filter_cast('id', format('($1 #> %L::text[])', (p_path || '{party}'::text[])::text));
    v_sql text;
begin
    if exists (select 1 from jsonb_object_keys(p_node) k where k not in ('contact', 'party', 'members')) then
        perform filter_error(p_path, 'a contact test has the keys contact, party and members only');
    end if;
    if jsonb_typeof(p_node -> 'contact') is distinct from 'string' then
        perform filter_error(p_path || '{contact}'::text[], 'must be the code of a contact role');
    end if;
    select r.code into v_role from party.contact_role r where r.code = p_node ->> 'contact';
    if v_role is null then
        perform filter_error(p_path || '{contact}'::text[],
                             format('there is no contact role %s', filter_name(p_node ->> 'contact')));
    end if;
    if p_node ? 'party' and p_node -> 'party' <> 'null'::jsonb and not filter_value_ok('id', p_node -> 'party', null) then
        perform filter_error(p_path || '{party}'::text[], 'must be the id of a person or a team (a UUID)');
    end if;
    if p_node ? 'members' and jsonb_typeof(p_node -> 'members') <> 'boolean' then
        perform filter_error(p_path || '{members}'::text[], 'must be true or false');
    elsif p_node -> 'members' = 'true'::jsonb and coalesce(p_node -> 'party', 'null'::jsonb) = 'null'::jsonb then
        perform filter_error(p_path || '{members}'::text[], 'members needs a party: the id of a team');
    end if;
    v_sql := format('exists (select 1 from party.ci_contact ct where ct.ci_id = c.id and ct.role = %L '
                    'and ct.deleted_at is null', v_role);
    if p_node -> 'members' = 'true'::jsonb then
        v_sql := v_sql || format(' and (ct.party_id = %1$s or ct.party_id in '
                                 '(select tm.person_id from party.team_member tm where tm.team_id = %1$s))', v_party);
    elsif coalesce(p_node -> 'party', 'null'::jsonb) <> 'null'::jsonb then
        v_sql := v_sql || format(' and ct.party_id = %s', v_party);
    end if;
    return format('(%s))', v_sql);
end $$;

-- A link test (`{"rel": ..., "direction": ..., "where": ..., "link": ..., "count": ...}` at p_path) as a condition
-- on the alias `c`. Its depth is the number of `where` keys in its path (the top `where` is 1); 3 at most. The
-- relationship gets the alias r1, r2 or r3; the item at the other end is named `c` again inside, so `where` is built
-- by cmdb.filter_node as for the item. Its attributes are resolved in the classes that the rules of the type allow at
-- that end (all classes when the type has no rule). The count is read from the parameter.
create function cmdb.filter_link(p_node jsonb, p_path text[], p_groups int) returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_depth int := (select count(*) from unnest(p_path) e where e = 'where');
    v_r text;
    t rel_type;
    v_dir text;
    v_other smallint[];
    v_count jsonb := nullif(p_node -> 'count', 'null'::jsonb);
    v_tests text := '';
    v_parts text[];
    v_number text;
begin
    if exists (select 1 from jsonb_object_keys(p_node) k where k not in ('rel', 'direction', 'where', 'link', 'count'))
    then
        perform filter_error(p_path, 'a link test has the keys rel, direction, where, link and count only');
    elsif v_depth > 3 then
        perform filter_error(p_path, 'link tests may be nested 3 levels deep at most');
    elsif jsonb_typeof(p_node -> 'rel') is distinct from 'string' then
        perform filter_error(p_path || '{rel}'::text[], 'must be the code of a relationship type');
    end if;
    select * into t from rel_type x where x.code = p_node ->> 'rel';
    if not found then
        perform filter_error(p_path || '{rel}'::text[],
                             format('there is no relationship type %s', filter_name(p_node ->> 'rel')));
    end if;
    if p_node ? 'direction' and (p_node -> 'direction') not in ('"out"'::jsonb, '"in"'::jsonb) then
        perform filter_error(p_path || '{direction}'::text[], 'must be out (the item is the source) or in (the item '
                                                              'is the target)');
    elsif not p_node ? 'direction' and not t.is_symmetric then
        perform filter_error(p_path, 'a link test needs a direction: out (the item is the source) or in (the item '
                                     'is the target)');
    end if;
    v_dir := case when t.is_symmetric then 'both' else p_node ->> 'direction' end;
    v_r := 'r' || v_depth;
    select array_agg(distinct k.id order by k.id) into v_other
    from rel_rule rr
    join ci_class e on (v_dir in ('in', 'both') and e.id = rr.source_class_id)
                    or (v_dir in ('out', 'both') and e.id = rr.target_class_id)
    join ci_class k on k.path <@ e.path
    where rr.rel_type_id = t.id;
    if coalesce(p_node -> 'where', 'null'::jsonb) <> 'null'::jsonb then
        v_tests := ' and ' || filter_node(p_node -> 'where', p_path || '{where}'::text[], v_other, p_groups);
    end if;
    v_tests := v_tests || ')';  -- ends the subquery on the item at the other end
    if coalesce(p_node -> 'link', 'null'::jsonb) <> 'null'::jsonb then
        v_tests := v_tests || format(' and exists (select 1 from (select %s.attrs) c(attrs) where %s)', v_r,
                                     filter_node(p_node -> 'link', p_path || '{link}'::text[], array[t.id], p_groups));
    end if;
    -- The relationships of the type on each side the direction names, and the item at the other end.
    select array_agg(format('from cmdb.ci_rel %1$s where %1$s.%2$s = c.id and %1$s.rel_type_id = %3$s '
                            'and %1$s.deleted_at is null and exists (select 1 from cmdb.ci c where c.id = %1$s.%4$s '
                            'and c.deleted_at is null%5$s',
                            v_r, s.mine, t.id, s.other, v_tests) order by s.n)
    into v_parts
    from (values (1, 'out', 'source_ci_id', 'target_ci_id'), (2, 'in', 'target_ci_id', 'source_ci_id')) s(n, d, mine, other)
    where v_dir in (s.d, 'both');
    if v_count is null then
        return format('(%s)', (select string_agg(format('exists (select 1 %s)', p), ' or ') from unnest(v_parts) p));
    end if;
    if jsonb_typeof(v_count) <> 'object' then
        perform filter_error(p_path || '{count}'::text[], 'count is {"op": ..., "value": ...}');
    elsif exists (select 1 from jsonb_object_keys(v_count) k where k not in ('op', 'value')) then
        perform filter_error(p_path || '{count}'::text[], 'count is {"op": ..., "value": ...}');
    elsif (v_count -> 'op') is null
          or (v_count -> 'op') not in ('"eq"', '"ne"', '"lt"', '"le"', '"gt"', '"ge"') then
        perform filter_error(p_path || '{count,op}'::text[], 'must be one of: eq, ne, lt, le, gt, ge');
    elsif jsonb_typeof(v_count -> 'value') is distinct from 'number' then
        perform filter_error(p_path || '{count,value}'::text[], 'must be a whole number from 0 to 10,000');
    elsif (v_count ->> 'value')::numeric not between 0 and 10000
          or (v_count ->> 'value')::numeric <> trunc((v_count ->> 'value')::numeric) then
        perform filter_error(p_path || '{count,value}'::text[], 'must be a whole number from 0 to 10,000');
    end if;
    -- Each side counts up to the number + 1 only (`limit`): that is enough for every operator, and a nested count on
    -- an item with thousands of links (a site and what is located in it) stops early instead of counting them all.
    v_number := filter_cast('number', format('($1 #> %L::text[])', (p_path || '{count,value}'::text[])::text));
    return format('((%s) %s %s)',
                  (select string_agg(format('(select count(*) from (select 1 %s limit %s::bigint + 1) n)', p, v_number),
                                     ' + ')
                   from unnest(v_parts) p),
                  case v_count ->> 'op' when 'eq' then '=' when 'ne' then '<>' when 'lt' then '<' when 'le' then '<='
                                        when 'gt' then '>' else '>=' end,
                  v_number);
end $$;

-- A condition at p_path: a group (`and`, `or`: a list; `not`: one condition), a link test (`rel`), a contact test
-- (`contact`) or a field test. p_groups counts the groups above it. Inside the `link` filter of a link test (the path
-- holds `link`), only groups and tests of attributes of the relationship.
create or replace function cmdb.filter_node(p_node jsonb, p_path text[], p_classes smallint[], p_groups int)
returns text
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
        if 'link' = any (p_path) then
            perform filter_error(p_path, 'a filter on the link tests attributes of the relationship only '
                                         '(attr:<code>)');
        elsif p_node ? 'rel' then
            return filter_link(p_node, p_path, p_groups);
        end if;
        return filter_contact(p_node, p_path);
    end if;
    return filter_test(p_node, p_path, p_classes);
end $$;

-- 4. The fields of a class -------------------------------------------------------------------------------------------

-- The fields a query on a class may use (for the search screen): name, label, kind, data type of an attribute,
-- operators, allowed values of a list, and whether it sorts. The item fields first, then the attributes of the class,
-- its parents and its subclasses by label (an attribute code with two data types in that set is left out: a query
-- must choose a narrower class), then the kinds of identifier in their order. Null when the class does not exist.
create or replace function cmdb.filter_fields(p_class text) returns jsonb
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
        select x.field, x.label from (
            select 1 as part, b.n, b.field, b.label
            from (values (1, 'name', 'Name'), (2, 'class', 'Class'), (3, 'lifecycle', 'Lifecycle'),
                         (4, 'organization', 'Organization'), (5, 'criticality', 'Criticality'),
                         (6, 'product_model', 'Product model'), (7, 'os_model', 'Operating system'),
                         (8, 'end_of_support', 'End of support'), (9, 'eol_status', 'End of support status'),
                         (10, 'created_at', 'Created'), (11, 'updated_at', 'Updated'), (12, 'last_seen_at', 'Last seen'),
                         (13, 'id', 'Id')) b(n, field, label)
            union all
            select 2, row_number() over (order by min(a.label), a.code), 'attr:' || a.code, min(a.label)
            from attr_def a join ci_class d on d.id = a.class_id
            where exists (select 1 from ci_class k where k.id = any (v_classes) and d.path @> k.path)
            group by a.code having count(distinct a.data_type) = 1
            union all
            select 3, row_number() over (order by k.sort_order, k.code), 'identifier:' || k.code, k.label
            from identifier_kind k) x
        order by x.part, x.n
    loop
        select * into f from filter_field(v_field, v_classes, '{}');
        v_out := v_out || jsonb_build_object(
            'field', f.f_name, 'label', v_label, 'kind', f.f_kind, 'data_type', f.f_type,
            'operators', to_jsonb(filter_ops(f.f_kind)), 'values', f.f_vals, 'sortable', f.f_sort is not null);
    end loop;
    return v_out;
end $$;
