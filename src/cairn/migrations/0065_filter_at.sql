-- Phase 6, step 10: search and export at a past date (roadmap 6.5, part 2; design
-- docs/design/phase6-search-quality-reporting.md, sections 2.1 and 5; ADR 0057 and ADR 0052), in the schema `cmdb`.
--
-- The key `at` of a query (migrations 0056 and 0058 refused it): the whole query is answered as the CMDB was at that
-- time, read from history (ADR 0057), with the same engine:
--
-- - the items are the versions of cmdb.ci_history whose period `[valid_from, valid_to)` holds the time and that are
--   not deleted, turned back into rows of the type cmdb.ci (`jsonb_populate_record`) under the alias `c`. So every
--   field test, the class, the sort, the columns, the total and the export work on them unchanged;
-- - a link test reads the versions of cmdb.ci_rel_history valid at the time, and the item at the other end through
--   its own version at the time;
-- - `identifier:<kind>` and the words of `text` read the identifiers of the item at the time
--   (cmdb.ci_identifiers_at, the same rule as cmdb.ci_state_at of migration 0063);
-- - the relative operators `older_than` and `within_next` count from the time (or from now, when it is later);
-- - the column `rel:<type>:<direction>` gives the names of the linked items at the time.
--
-- Not as of a date (design section 5.4), refused with a plain message (CMD01, 422) when `at` is set: contact tests
-- and `contact:<role>` columns (the history of contacts is in the module `party`), and the field `last_seen_at` (a
-- heartbeat writes no version). `end_of_support` and `eol_status` are computed from the product models of today and
-- the date of today; names of classes, organizations, models and lookup values are those of today; the fields of a
-- filter are checked against the metamodel of today.
--
-- `at` is a text: a date (`2026-06-01`, the end of that day in UTC: 23:59:59.999999) or a date and time in ISO 8601
-- with an offset or `Z` (`2026-06-01T08:00:00+02:00`; without an offset: UTC), as for GET /cis/{ci_id}/state. Null or
-- missing: now, from the live tables as before. A time in the future gives the CMDB as it is now (the current versions
-- have `valid_to = infinity`).
--
-- The rules of ADR 0052 stay as they are. The time stays in the parameter: the statement reads it with
-- `cmdb.filter_at($1)`, a fixed text. Names still come from the metamodel. Every
-- function is SECURITY INVOKER and STABLE, and the statement runs as the caller: the policies of the history tables
-- (migrations 0016 and 0022) decide what a scoped caller sees at a date, as for cmdb.ci_state_at: an item in the
-- periods when it belonged to one of the caller's organizations, a relationship when both of its ends did when it was
-- written and the item at the other end is visible at the time through its own version, an identifier when its item
-- belonged to the caller's organizations when it was written. So a total, a link test and a text search as of a date
-- never count or find an item of another unit.
--
-- Cost: the versions valid at a time come through the GiST index ci_history_period (migration 0063) for the owner.
-- Under row level security PostgreSQL uses an index only for a condition whose functions are LEAKPROOF, and `@>` on a
-- range is not: a scoped caller reads cmdb.ci_history through its policy (a sequential scan). The versions of one item
-- and the relationships of one item are read with `valid_from <= T and valid_to > T` (LEAKPROOF comparisons) by the
-- primary key and the indexes on the two ends, for every caller. cmdb.filter_at is a plain SQL expression that
-- PostgreSQL inlines, so the planner knows the time and chooses these indexes (behind a subquery it guessed, and
-- crossed the primary key with the period index or the BRIN index on valid_from: ten times slower).
-- tests/test_search_at_date.py measures a page on the large seed with ten versions per item.
--
-- The quality rules check the CMDB of today: a scope with `at` is refused (reporting.rule_problem).
--
-- Replaces, with one more argument `p_past` (so the old forms are dropped first): cmdb.filter_field, cmdb.filter_test,
-- cmdb.filter_identifier, cmdb.filter_contact, cmdb.filter_link and cmdb.filter_node of migration 0057 (their latest
-- definition), cmdb.filter_column of migration 0059. Replaces with `create or replace`: cmdb.filter_top and
-- cmdb.filter_where of migration 0058, cmdb.filter_column_set of migration 0059, cmdb.filter_order of migration 0056,
-- cmdb.filter_sql and reporting.rule_problem of migration 0061 (each its latest definition). New: cmdb.filter_at_ok,
-- cmdb.filter_at, cmdb.filter_past, cmdb.filter_then, cmdb.ci_identifiers_at, cmdb.filter_identifier_from. No table,
-- no index, no policy, no SECURITY DEFINER function, no new extension.
--
-- Undo: drop the functions of this file that take `p_past` and the six new ones; create cmdb.filter_field,
-- cmdb.filter_test, cmdb.filter_identifier, cmdb.filter_contact, cmdb.filter_link and cmdb.filter_node of migration
-- 0057, cmdb.filter_column of migration 0059 again; create or replace cmdb.filter_top and cmdb.filter_where of
-- migration 0058, cmdb.filter_column_set of migration 0059, cmdb.filter_order of migration 0056, cmdb.filter_sql and
-- reporting.rule_problem of migration 0061. No data is changed. A saved search that holds `at` is then refused (its
-- problem says so) until `at` is removed.
set local search_path = cmdb, public;

drop function cmdb.filter_field(text, smallint[], text[]);
drop function cmdb.filter_test(jsonb, text[], smallint[]);
drop function cmdb.filter_identifier(text, text, text);
drop function cmdb.filter_contact(jsonb, text[]);
drop function cmdb.filter_link(jsonb, text[], int);
drop function cmdb.filter_node(jsonb, text[], smallint[], int);
drop function cmdb.filter_column(text, smallint[], text[]);

-- 1. The time of a query ---------------------------------------------------------------------------------------------

-- Is p_at a time the key `at` takes? A date (YYYY-MM-DD), or a date and a time (hours and minutes, seconds and up to 6
-- digits of a second optional) with an optional offset (`Z`, `+02`, `+0200`, `+02:00`), each a real day and time.
-- Never raises.
create function cmdb.filter_at_ok(p_at text) returns boolean
language sql stable parallel safe as $$
    select coalesce(
        p_at ~ '^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}(:?\d{2})?)?)?$'
        and case when p_at ~ '^\d{4}-\d{2}-\d{2}$' then pg_input_is_valid(p_at, 'date')
                 when p_at ~ '(Z|[+-]\d{2}(:?\d{2})?)$' then pg_input_is_valid(p_at, 'timestamptz')
                 else pg_input_is_valid(p_at, 'timestamp') end, false)
$$;

-- The time of the key `at` of a query, checked before by cmdb.filter_top (cmdb.filter_at_ok): a date alone is the end
-- of that day in UTC, a time without an offset is UTC. Null without `at`. The statement calls it with `$1`. One
-- expression with no FROM and no settings, so PostgreSQL inlines it and knows the time when it plans.
create function cmdb.filter_at(p_query jsonb) returns timestamptz
language sql stable parallel safe as $$
    select case when (p_query ->> 'at') is null then null
                when (p_query ->> 'at') ~ '^\d{4}-\d{2}-\d{2}$'
                    then (((p_query ->> 'at')::date + 1)::timestamp at time zone 'UTC') - interval '1 microsecond'
                when (p_query ->> 'at') ~ '(Z|[+-]\d{2}(:?\d{2})?)$' then (p_query ->> 'at')::timestamptz
                else (p_query ->> 'at')::timestamp at time zone 'UTC' end
$$;

-- Does the query ask for a past date (the key `at`, not null)?
create function cmdb.filter_past(p_query jsonb) returns boolean
language sql immutable parallel safe as $$
    select coalesce(p_query -> 'at', 'null'::jsonb) <> 'null'::jsonb
$$;

-- The time of the query as the statement reads it: from the parameter. A fixed text.
create function cmdb.filter_then() returns text
language sql immutable parallel safe as $$
    select 'cmdb.filter_at($1)'
$$;

-- The identifiers of item p_ci at time p_at, as the caller: for each identifier, its last version at or before
-- p_at, unless that version removed it. A version counts at the time the history of the item shows it: the latest of
-- its own time and of the version of the item written by the same change set (the rule of cmdb.ci_state_at,
-- migration 0063). The policy of cmdb.ci_identifier_history applies. A plain SQL function without settings, so
-- PostgreSQL can inline it in the statement of a search.
create function cmdb.ci_identifiers_at(p_ci uuid, p_at timestamptz)
returns table (kind text, value text, normalized text)
language sql stable as $$
    select v.snapshot ->> 'kind', v.snapshot ->> 'value', v.snapshot ->> 'normalized'
    from (select distinct on (h.identifier_id) h.op, h.snapshot
          from cmdb.ci_identifier_history h
          where h.ci_id = p_ci
            and greatest(h.at, (select max(x.valid_from) from cmdb.ci_history x
                                where x.ci_id = h.ci_id and x.change_set_id = h.change_set_id)) <= p_at
          order by h.identifier_id, h.id desc) v
    where v.op <> 'D'
$$;
comment on function cmdb.ci_identifiers_at(uuid, timestamptz) is
    'The identifiers of an item at a past time, read from history as the caller (migration 0065, ADR 0057)';

-- The identifiers of kind p_kind of the item `c`, as the text after `select ...`: the live table, or the identifiers
-- at the time of the query when p_past. p_kind was read from cmdb.identifier_kind.
create function cmdb.filter_identifier_from(p_kind text, p_past boolean) returns text
language sql immutable as $$
    select case when p_past then format('from cmdb.ci_identifiers_at(c.id, %s) i where i.kind = %L',
                                        cmdb.filter_then(), p_kind)
                else format('from cmdb.ci_identifier i where i.ci_id = c.id and i.kind = %L', p_kind) end
$$;

-- 2. Fields ----------------------------------------------------------------------------------------------------------

-- A field of the query, resolved: its kind, its SQL expressions for the alias `c` (a row of cmdb.ci) as it compares,
-- as `is set`, as it sorts and as a cell, the allowed values of a list, and its canonical name. Item fields are fixed
-- names; `attr:<code>` is read from cmdb.attr_def and `identifier:<kind>` from cmdb.identifier_kind, and the code
-- written is the one read there (format('%L')). Inside the `link` filter of a link test (the path holds `link`), `c`
-- is the relationship, `p_classes` holds the id of its type, and the only fields are its attributes `attr:<code>`,
-- read from cmdb.rel_attr_def. With p_past (a query with `at`), `c` is a version of the item at the time: identifiers
-- are those at the time, and `last_seen_at` is refused (no version keeps it).
-- Replaces cmdb.filter_field of migration 0057 (one more argument).
create function cmdb.filter_field(p_field text, p_classes smallint[], p_path text[], p_past boolean default false)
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
            if p_field = 'last_seen_at' and p_past then
                perform filter_error(p_path, 'last_seen_at is not kept as of a date (a heartbeat writes no '
                                             'version): remove it, or remove the date (at)');
            end if;
            f_kind := 'timestamp';
            f_expr := case p_field when 'created_at' then 'c.created_at' when 'updated_at' then 'c.updated_at'
                                   else 'c.last_seen_at' end;
        else
            if p_field like 'identifier:%' then
                -- The identifiers of the item of this kind (at the time of the query with p_past). No expression to
                -- compare: cmdb.filter_identifier builds the test.
                select k.code into f_attr from identifier_kind k where k.code = substr(p_field, 12);
                if f_attr is null then
                    perform filter_error(p_path, format('there is no kind of identifier %s',
                                                        filter_name(substr(p_field, 12))));
                end if;
                v_from := filter_identifier_from(f_attr, p_past);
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

-- 3. Conditions ------------------------------------------------------------------------------------------------------

-- The test of an identifier field: kind p_code (read from cmdb.identifier_kind by cmdb.filter_field), operator p_op
-- (checked), value at p_value (a path into the parameter the engine wrote). `eq`, `ne` and `in` compare the
-- normalized values (the value of the query is normalized the way of the kind, read from the table); the others
-- compare parts, case ignored. True when one identifier of the kind matches; `ne` when none is equal. With p_past, the
-- identifiers at the time of the query. Replaces cmdb.filter_identifier of migration 0057 (one more argument).
create function cmdb.filter_identifier(p_code text, p_op text, p_value text, p_past boolean default false) returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_mode text;
    v_from text := 'select 1 ' || filter_identifier_from(p_code, p_past);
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
-- the indexes (GIN on attrs, trigrams on the name). With p_past, `older_than` and `within_next` count from the time of
-- the query (or from now when it is later). Replaces cmdb.filter_test of migration 0057 (one more argument).
create function cmdb.filter_test(p_node jsonb, p_path text[], p_classes smallint[], p_past boolean default false)
returns text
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
    select * into f from filter_field(p_node ->> 'field', p_classes, p_path || '{field}'::text[], p_past);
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
        return format('(%s)', filter_identifier(f.f_attr, v_op, v_p, p_past));
    end if;
    -- The condition. Every operator and word below is a constant.
    v_x := case when f.f_kind = 'text' then format('lower(%s)', f.f_expr) else f.f_expr end;
    v_v := filter_cast(v_kind, v_p);
    v_now := case when p_past and f.f_kind = 'date' then format('(least(%s, now()))::date', filter_then())
                  when p_past then format('least(%s, now())', filter_then())
                  when f.f_kind = 'date' then 'current_date' else 'now()' end;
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
-- the parameter. Its existence is not checked: an id the caller may not read just finds nothing (ADR 0052). Refused
-- with p_past: the history of contacts is in the module party, not kept by date for a search (design section 5.4).
-- Replaces cmdb.filter_contact of migration 0057 (one more argument).
create function cmdb.filter_contact(p_node jsonb, p_path text[], p_past boolean default false) returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_role text;
    v_party text := filter_cast('id', format('($1 #> %L::text[])', (p_path || '{party}'::text[])::text));
    v_sql text;
begin
    if p_past then
        perform filter_error(p_path, 'contacts are not kept as of a date: remove this contact test, or remove the '
                                     'date (at)');
    end if;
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
-- that end (all classes when the type has no rule). The count is read from the parameter. With p_past, the
-- relationship is a version of cmdb.ci_rel_history valid at the time of the query (the index on its end), and the
-- item at the other end is its version valid at the time (h1, h2 or h3: the primary key of cmdb.ci_history), turned
-- back into a row of cmdb.ci. Both test the period with `<=` and `>` (LEAKPROOF, so a scoped caller uses the
-- same indexes). Replaces cmdb.filter_link of migration 0057 (one more
-- argument).
create function cmdb.filter_link(p_node jsonb, p_path text[], p_groups int, p_past boolean default false) returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_depth int := (select count(*) from unnest(p_path) e where e = 'where');
    v_r text;
    v_h text;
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
    v_h := 'h' || v_depth;
    select array_agg(distinct k.id order by k.id) into v_other
    from rel_rule rr
    join ci_class e on (v_dir in ('in', 'both') and e.id = rr.source_class_id)
                    or (v_dir in ('out', 'both') and e.id = rr.target_class_id)
    join ci_class k on k.path <@ e.path
    where rr.rel_type_id = t.id;
    if coalesce(p_node -> 'where', 'null'::jsonb) <> 'null'::jsonb then
        v_tests := ' and ' || filter_node(p_node -> 'where', p_path || '{where}'::text[], v_other, p_groups, p_past);
    end if;
    v_tests := v_tests || ')';  -- ends the subquery on the item at the other end
    if coalesce(p_node -> 'link', 'null'::jsonb) <> 'null'::jsonb then
        v_tests := v_tests || format(' and exists (select 1 from (select %s) c(attrs) where %s)',
                                     case when p_past then format('coalesce(%s.snapshot -> ''attrs'', ''{}''::jsonb)',
                                                                  v_r)
                                          else v_r || '.attrs' end,
                                     filter_node(p_node -> 'link', p_path || '{link}'::text[], array[t.id], p_groups,
                                                 p_past));
    end if;
    -- The relationships of the type on each side the direction names, and the item at the other end.
    if p_past then
        select array_agg(format('from cmdb.ci_rel_history %1$s where %1$s.%2$s = c.id '
                                'and (%1$s.snapshot ->> ''rel_type_id'')::smallint = %3$s '
                                'and %1$s.valid_from <= %6$s and %1$s.valid_to > %6$s '
                                'and %1$s.snapshot ->> ''deleted_at'' is null '
                                'and exists (select 1 from cmdb.ci_history %7$s cross join lateral '
                                'jsonb_populate_record(null::cmdb.ci, %7$s.snapshot) c where %7$s.ci_id = %1$s.%4$s '
                                'and %7$s.valid_from <= %6$s and %7$s.valid_to > %6$s and c.deleted_at is null%5$s',
                                v_r, s.mine, t.id, s.other, v_tests, filter_then(), v_h) order by s.n)
        into v_parts
        from (values (1, 'out', 'source_ci_id', 'target_ci_id'), (2, 'in', 'target_ci_id', 'source_ci_id'))
             s(n, d, mine, other)
        where v_dir in (s.d, 'both');
    else
        select array_agg(format('from cmdb.ci_rel %1$s where %1$s.%2$s = c.id and %1$s.rel_type_id = %3$s '
                                'and %1$s.deleted_at is null and exists (select 1 from cmdb.ci c where c.id = %1$s.%4$s '
                                'and c.deleted_at is null%5$s',
                                v_r, s.mine, t.id, s.other, v_tests) order by s.n)
        into v_parts
        from (values (1, 'out', 'source_ci_id', 'target_ci_id'), (2, 'in', 'target_ci_id', 'source_ci_id'))
             s(n, d, mine, other)
        where v_dir in (s.d, 'both');
    end if;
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
-- holds `link`), only groups and tests of attributes of the relationship. p_past: the query has a date (`at`).
-- Replaces cmdb.filter_node of migration 0057 (one more argument).
create function cmdb.filter_node(p_node jsonb, p_path text[], p_classes smallint[], p_groups int,
                                 p_past boolean default false)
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
                          filter_node(p_node -> 'not', p_path || '{not}'::text[], p_classes, p_groups + 1, p_past));
        end if;
        if jsonb_typeof(p_node -> v_key) is distinct from 'array' then
            perform filter_error(p_path, format('the value of %s is a list of conditions', v_key));
        elsif jsonb_array_length(p_node -> v_key) = 0 then
            perform filter_error(p_path, format('the list of %s is empty', v_key));
        end if;
        select string_agg(filter_node(u.e, p_path || array[v_key, (u.n - 1)::text], p_classes, p_groups + 1, p_past),
                          case v_key when 'and' then ' and ' else ' or ' end order by u.n)
        into v_sql
        from jsonb_array_elements(p_node -> v_key) with ordinality as u(e, n);
        return format('(%s)', v_sql);
    elsif p_node ? 'rel' or p_node ? 'contact' then
        if 'link' = any (p_path) then
            perform filter_error(p_path, 'a filter on the link tests attributes of the relationship only '
                                         '(attr:<code>)');
        elsif p_node ? 'rel' then
            return filter_link(p_node, p_path, p_groups, p_past);
        end if;
        return filter_contact(p_node, p_path, p_past);
    end if;
    return filter_test(p_node, p_path, p_classes, p_past);
end $$;

-- 4. The whole query -------------------------------------------------------------------------------------------------

-- The checks of the whole query that come before any field: a JSON object of at most 32 kB, known keys, version 1,
-- at most 50 conditions, `text`: a text of at most 200 characters and 5 words (or null), and `at`: a date, or a date
-- and time (cmdb.filter_at_ok), or null. Replaces cmdb.filter_top of migration 0058.
create or replace function cmdb.filter_top(p_query jsonb) returns void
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
        if v_key not in ('v', 'class', 'where', 'text', 'columns', 'sort', 'include_obsolete', 'at') then
            perform filter_error('{}', format('there is no key %s in a query', filter_name(v_key)));
        end if;
    end loop;
    if p_query ? 'v' and p_query -> 'v' <> '1'::jsonb then
        perform filter_error('{v}', 'the version of the query format must be 1');
    end if;
    if p_query ? 'include_obsolete' and jsonb_typeof(p_query -> 'include_obsolete') <> 'boolean' then
        perform filter_error('{include_obsolete}', 'must be true or false');
    end if;
    if jsonb_typeof(p_query -> 'text') not in ('string', 'null') then
        perform filter_error('{text}', 'must be a text: the words to find');
    elsif char_length(p_query ->> 'text') > 200 then
        perform filter_error('{text}', 'a text to find has 200 characters at most');
    elsif cardinality(filter_text_words(p_query ->> 'text')) > 5 then
        perform filter_error('{text}', 'a text to find has 5 words at most');
    end if;
    if filter_past(p_query)
       and (jsonb_typeof(p_query -> 'at') <> 'string' or not filter_at_ok(p_query ->> 'at')) then
        perform filter_error('{at}', 'must be a date (2026-06-01: the end of that day in UTC) or a date and time in '
                                     'ISO 8601 (2026-06-01T08:00:00+02:00; UTC without an offset)');
    end if;
    if (select count(*) from jsonb_path_query(p_query -> 'where', 'strict $.** ? (@.type() == "object")')) > 50 then
        perform filter_error('{where}', 'a query has 50 conditions at most');
    end if;
end $$;

-- The condition of `where` and of `text` for the alias `c`, after the checks of the whole query; `true` without
-- them. Live, `text` is one set: `(c.id in (word 1 intersect word 2 ...)) is true`, where the items of a word are the
-- live items whose search text holds it (index ci_search_text_trgm) and the items with an identifier whose value holds
-- it (index ci_identifier_value_trgm). Each word is computed once, then the sets are intersected. Both parts run as
-- the caller. `is true` keeps the set a hashed subplan, built once: as a semi-join, PostgreSQL guesses 1 row for the
-- set (it may not read the statistics of a LIKE under row level security) and may compare each item of the caller
-- with each item of the set (4,200 x 4,200 on the large seed, 0.9 s; it grows with the square of the unit).
-- With a date (`at`), the trigram indexes hold only live items: each word is tested on the version `c` (its search
-- text) and on its identifiers at the time (cmdb.ci_identifiers_at), item by item.
-- The word is read from `$1` by its position; the text holds only the position. Replaces cmdb.filter_where of
-- migration 0058.
create or replace function cmdb.filter_where(p_query jsonb) returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_classes smallint[];
    v_past boolean;
    v_sql text;
    v_words text;
begin
    perform filter_top(p_query);
    v_classes := filter_classes(p_query);
    v_past := filter_past(p_query);
    if p_query -> 'where' is null or p_query -> 'where' = 'null'::jsonb then
        v_sql := 'true';
    else
        v_sql := filter_node(p_query -> 'where', '{where}', v_classes, 0, v_past);
    end if;
    if v_past then
        select string_agg(format(
                   '(cmdb.ci_search_text(c.name, c.attrs) like cmdb.filter_text_like($1, %1$s)'
                   ' or exists (select 1 from cmdb.ci_identifiers_at(c.id, %2$s) i'
                   ' where lower(i.value) like cmdb.filter_text_like($1, %1$s)))', n, filter_then()),
               E'\n      and ' order by n)
        into v_words
        from generate_series(1, cardinality(filter_text_words(p_query ->> 'text'))) n;
        if v_words is not null then
            v_sql := v_sql || E'\n      and ' || v_words;
        end if;
        return v_sql;
    end if;
    select string_agg(format(
               '(select x.id from cmdb.ci x where x.deleted_at is null'
               ' and cmdb.ci_search_text(x.name, x.attrs) like cmdb.filter_text_like($1, %1$s)'
               || E'\n         union all select i.ci_id from cmdb.ci_identifier i'
               ' where lower(i.value) like cmdb.filter_text_like($1, %1$s))', n),
           E'\n       intersect\n       ' order by n)
    into v_words
    from generate_series(1, cardinality(filter_text_words(p_query ->> 'text'))) n;
    if v_words is not null then
        v_sql := v_sql || E'\n      and (c.id in (\n       ' || v_words || ')) is true';
    end if;
    return v_sql;
end $$;

-- 5. Columns, sort and the statement ---------------------------------------------------------------------------------

-- One column of a query (p_col at p_path): its canonical name, its label, its kind, its cell for a page (f_cell, a
-- JSON value) and its cell for an export (f_text, a text). A field of cmdb.filter_field, or one of the two columns
-- that are not fields: `contact:<role>` and `rel:<type>:<direction>`. An export reads the alias `op` (the path of
-- the organization, cmdb.filter_sql) next to the row `c`. With p_past: `contact:<role>` is refused (contacts are not
-- kept as of a date), `rel:<type>:<direction>` gives the items linked at the time with their names then, and the
-- identifiers are those at the time. Replaces cmdb.filter_column of migration 0059 (one more argument).
create function cmdb.filter_column(p_col text, p_classes smallint[], p_path text[], p_past boolean default false)
returns table (f_name text, f_label text, f_kind text, f_cell text, f_text text)
language plpgsql stable set search_path = cmdb, public as $$
declare
    f record;
    v_role party.contact_role;
    t rel_type;
    v_dir text;
    v_from text;
begin
    if p_col like 'contact:%' then
        if p_past then
            perform filter_error(p_path, 'contacts are not kept as of a date: remove this column, or remove the date '
                                         '(at)');
        end if;
        select * into v_role from party.contact_role r where r.code = substr(p_col, 9);
        if not found then
            perform filter_error(p_path, format('there is no contact role %s', filter_name(substr(p_col, 9))));
        end if;
        f_name := 'contact:' || v_role.code;
        f_label := v_role.label;
        f_kind := 'text';
        f_text := format('(select string_agg(k.party_name, ''; '' order by lower(k.party_name), k.party_id) '
                         'from party.ci_contact_info k where k.ci_id = c.id and k.role = %L)', v_role.code);
        f_cell := format('to_jsonb(%s)', f_text);
        return next;
        return;
    elsif p_col like 'rel:%' then
        select * into t from rel_type x where x.code = split_part(p_col, ':', 2);
        if not found then
            perform filter_error(p_path, format('there is no relationship type %s',
                                                filter_name(split_part(p_col, ':', 2))));
        end if;
        v_dir := split_part(p_col, ':', 3);
        if v_dir not in ('out', 'in') or p_col <> format('rel:%s:%s', t.code, v_dir) then
            perform filter_error(p_path, 'a column of linked items is rel:<type>:out (the item is the source) or '
                                         'rel:<type>:in (the item is the target)');
        end if;
        f_name := p_col;
        f_label := case when v_dir = 'out' or t.is_symmetric then t.forward_label else t.reverse_label end;
        f_kind := 'text';
        -- The items at the other end, on each side the direction names (both for a symmetric type): live, or the
        -- relationships and the items valid at the time of the query, with their names then.
        if p_past then
            select string_agg(format('select oh.ci_id as id, oh.snapshot ->> ''name'' as name '
                                     'from cmdb.ci_rel_history r join cmdb.ci_history oh on oh.ci_id = r.%1$s '
                                     'and oh.valid_from <= %2$s and oh.valid_to > %2$s '
                                     'and oh.snapshot ->> ''deleted_at'' is null '
                                     'where r.%3$s = c.id and (r.snapshot ->> ''rel_type_id'')::smallint = %4$s '
                                     'and r.valid_from <= %2$s and r.valid_to > %2$s '
                                     'and r.snapshot ->> ''deleted_at'' is null',
                                     s.other, filter_then(), s.mine, t.id), ' union all ' order by s.n)
            into v_from
            from (values (1, 'out', 'source_ci_id', 'target_ci_id'), (2, 'in', 'target_ci_id', 'source_ci_id'))
                 s(n, d, mine, other)
            where s.d = v_dir or t.is_symmetric;
        else
            select string_agg(format('select o.id, o.name from cmdb.ci_rel r join cmdb.ci o on o.id = r.%s '
                                     'and o.deleted_at is null where r.%s = c.id and r.rel_type_id = %s '
                                     'and r.deleted_at is null', s.other, s.mine, t.id), ' union all ' order by s.n)
            into v_from
            from (values (1, 'out', 'source_ci_id', 'target_ci_id'), (2, 'in', 'target_ci_id', 'source_ci_id'))
                 s(n, d, mine, other)
            where s.d = v_dir or t.is_symmetric;
        end if;
        f_text := format('(select case when count(*) > 20 then string_agg(x.name, ''; '' order by x.n) '
                         'filter (where x.n <= 20) || format('' and %%s more'', count(*) - 20) '
                         'else string_agg(x.name, ''; '' order by x.n) end '
                         'from (select l.name, row_number() over (order by lower(l.name), l.id) as n from (%s) l) x)',
                         v_from);
        f_cell := format('to_jsonb(%s)', f_text);
        return next;
        return;
    end if;
    select * into f from filter_field(p_col, p_classes, p_path, p_past);
    f_name := f.f_name;
    f_kind := f.f_kind;
    f_cell := f.f_cell;
    f_label := case
        when f.f_name like 'attr:%' then (select min(a.label) from filter_attr_defs(f.f_attr, p_classes) a)
        when f.f_kind = 'identifier' then (select k.label from identifier_kind k where k.code = f.f_attr)
        else (select b.label from (values ('name', 'Name'), ('class', 'Class'), ('lifecycle', 'Lifecycle'),
                     ('organization', 'Organization'), ('criticality', 'Criticality'),
                     ('product_model', 'Product model'), ('os_model', 'Operating system'),
                     ('end_of_support', 'End of support'), ('eol_status', 'End of support status'),
                     ('created_at', 'Created'), ('updated_at', 'Updated'), ('last_seen_at', 'Last seen'),
                     ('id', 'Id')) b(field, label) where b.field = f.f_name)
    end;
    f_text := case
        when f.f_name = 'organization' then
            '(coalesce(op.path, (select o.name from party.organization_info o where o.id = c.org_id)))'
        when f.f_name in ('product_model', 'os_model') then
            format('(select f.name || ''/'' || m.name || case when m.version <> '''' then ''/'' || m.version '
                   'else '''' end from catalog.product_model m join catalog.manufacturer f '
                   'on f.id = m.manufacturer_id where m.id = %s)', f.f_expr)
        when f.f_name = 'class' then f.f_cell
        when f.f_kind = 'identifier' then
            format('(select string_agg(i.value, ''; '' order by i.normalized, i.value) %s)',
                   filter_identifier_from(f.f_attr, p_past))
        when f.f_name like 'attr:%' then format('(c.attrs ->> %L)', f.f_attr)
        when f.f_kind = 'timestamp' then
            format('to_char(%s at time zone ''UTC'', ''YYYY-MM-DD"T"HH24:MI:SS"Z"'')', f.f_expr)
        when f.f_kind = 'date' then format('to_char(%s, ''YYYY-MM-DD'')', f.f_expr)  -- end_of_support
        else format('(%s)::text', f.f_expr)  -- id, name, lifecycle, criticality, eol_status
    end;
    return next;
end $$;

-- The columns of a query: for a page, their canonical names (a JSON list) and the arguments of jsonb_build_object
-- for a row `c`; for an export, the header (a JSON list of {field, label, kind}) and the arguments of
-- jsonb_build_array. Without `columns`: name, class, lifecycle, organization, criticality and end-of-support status.
-- Replaces cmdb.filter_column_set of migration 0059: the columns of a query with a date (`at`) are those at the time.
create or replace function cmdb.filter_column_set(p_query jsonb, p_classes smallint[])
returns table (f_names jsonb, f_cells text, f_head jsonb, f_texts text)
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_cols jsonb := coalesce(nullif(p_query -> 'columns', 'null'::jsonb),
                             '["name", "class", "lifecycle", "organization", "criticality", "eol_status"]');
    v_past boolean := filter_past(p_query);
    v_col jsonb;
    v_n int;
    f record;
begin
    f_names := '[]';
    f_head := '[]';
    if jsonb_typeof(v_cols) <> 'array' then
        perform filter_error('{columns}', 'must be a list of fields');
    elsif jsonb_array_length(v_cols) not between 1 and 30 then
        perform filter_error('{columns}', 'a query shows 1 to 30 columns');
    end if;
    for v_col, v_n in select u.e, u.n - 1 from jsonb_array_elements(v_cols) with ordinality as u(e, n) loop
        if jsonb_typeof(v_col) <> 'string' then
            perform filter_error(array['columns', v_n::text], 'must be the name of a field');
        end if;
        select * into f from filter_column(v_col #>> '{}', p_classes, array['columns', v_n::text], v_past);
        if f_names ? f.f_name then
            perform filter_error(array['columns', v_n::text], format('the column %s is there twice', f.f_name));
        end if;
        f_names := f_names || to_jsonb(f.f_name);
        f_cells := concat_ws(', ', f_cells, format('%L, %s', f.f_name, f.f_cell));
        f_head := f_head || jsonb_build_object('field', f.f_name, 'label', f.f_label, 'kind', f.f_kind);
        f_texts := concat_ws(', ', f_texts, f.f_text);
    end loop;
    return next;
end $$;

-- The sort keys: up to 3 fields with `asc` or `desc`, empty values last, then the id so the order is stable. Name when
-- missing. `f_select` adds the keys to a row `c` as sort_1 to sort_3; `f_order` orders rows that have them.
-- Replaces cmdb.filter_order of migration 0056: the sort keys of a query with a date (`at`) are those at the time.
create or replace function cmdb.filter_order(p_query jsonb, p_classes smallint[])
returns table (f_select text, f_order text)
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_sort jsonb := coalesce(nullif(p_query -> 'sort', 'null'::jsonb), '[]');
    v_past boolean := filter_past(p_query);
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
        select * into f from filter_field(v_key ->> 'field', p_classes, array['sort', (v_n - 1)::text, 'field'],
                                          v_past);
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

-- Replaces cmdb.filter_sql of migration 0061: with a date (`at`), the items are the versions of cmdb.ci_history valid
-- at that time and not deleted, turned back into rows of cmdb.ci under the alias `c` (index ci_history_period for the
-- owner; the policy of cmdb.ci_history for a scoped caller). Otherwise the same.
-- The full statement of a query, for a mode:
-- - `page`: parameters $1 the query (jsonb), $2 the limit and $3 the offset (int); one JSON document with the total,
--   the page and the columns. For plan checks: `prepare q(jsonb, int, int) as <text>; explain analyze execute
--   q('<query>', 50, 0)`.
-- - `rows`: parameters $1 the query (jsonb) and $2 the number of rows (int); one row per item, a JSON array of texts
--   (cmdb.filter_column), in the order of the query. `op` is the path of the organization of the item, from the first
--   organization the caller sees, as the CSV import reads it (cmdb.import_cis_organization of migration 0016).
-- - `ids`: parameter $1 the query (jsonb); one row per item: `id` and `org_id`, in no order and without a limit. The
--   columns and the sort of the query are not read. For the data quality rules (reporting.quality_run_rule).
-- The text holds no value of the query: only fixed words, paths into $1, codes and ids read from the metamodel.
create or replace function cmdb.filter_sql(p_query jsonb, p_mode text default 'page') returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_where text;
    v_classes smallint[];
    v_cols record;
    v_ord record;
    v_from text;
    v_hit text;
begin
    if p_mode is null or p_mode not in ('page', 'rows', 'ids') then
        perform filter_error('{}', 'the mode of the statement is page, rows or ids');
    end if;
    v_where := filter_where(p_query);
    v_classes := filter_classes(p_query);
    v_from := format($sql$ from %s
    where %sc.deleted_at is null%s%s
      and %s$sql$,
        case when filter_past(p_query)
             then E'cmdb.ci_history h\n    cross join lateral jsonb_populate_record(null::cmdb.ci, h.snapshot) c'
             else 'cmdb.ci c' end,
        case when filter_past(p_query)
             then format(E'tstzrange(h.valid_from, h.valid_to) @> %s\n      and ', filter_then())
             else '' end,
        case when p_query -> 'include_obsolete' = 'true'::jsonb then ''
             else E'\n      and c.lifecycle not in (select s.code from cmdb.lifecycle_state s where s.is_obsolete)' end,
        case when v_classes is null then ''
             else format(E'\n      and c.class_id = any (%L::smallint[])', v_classes::text) end,
        v_where);
    if p_mode = 'ids' then
        return E'\n    select c.id, c.org_id' || v_from;
    end if;
    v_hit := E'\n    select c.*' || v_from;
    select * into v_cols from filter_column_set(p_query, v_classes);
    select * into v_ord from filter_order(p_query, v_classes);
    if p_mode = 'rows' then
        return format($sql$
with recursive org_path(id, path) as (
    select o.id, o.name from party.organization_info o
    where o.active
      and (o.parent_id is null or not exists (select 1 from party.organization_info x where x.id = o.parent_id))
    union all
    select o.id, p.path || '/' || o.name from party.organization_info o join org_path p on o.parent_id = p.id
    where o.active),
hit as (%s)
select jsonb_build_array(%s)
from (select c.*%s from hit c) c
left join org_path op on op.id = c.org_id
order by %s
limit $2
$sql$, v_hit, v_cols.f_texts, v_ord.f_select, v_ord.f_order);
    end if;
    return format($sql$
with hit as (%s),
page as (
    select c.* from (select c.*%s from hit c) c
    order by %s
    limit $2 offset $3)
select jsonb_build_object(
    'total', (select count(*) from hit), 'limit', $2, 'offset', $3, 'columns', %L::jsonb,
    'items', coalesce((select jsonb_agg(jsonb_build_object('id', c.id, 'cells', jsonb_build_object(%s)) order by %s)
                       from page c), '[]'::jsonb))
$sql$,
        v_hit, v_ord.f_select, v_ord.f_order, v_cols.f_names::text, v_cols.f_cells, v_ord.f_order);
end $$;

-- 6. The quality rules check the CMDB of today ---------------------------------------------------------------------

-- What is wrong with a rule, in words (the first error of the engine for the scope, the test, then both together);
-- null when it runs. A rule the engine cannot read at all gives a plain message, never an error. Replaces
-- reporting.rule_problem of migration 0061: a scope with a date (`at`) is refused, a rule checks the items of today.
create or replace function reporting.rule_problem(p_scope jsonb, p_test jsonb, p_test_finds text) returns text
language plpgsql stable as $$
declare
    v_problem text;
begin
    if p_scope ?| array['columns', 'sort'] then
        return 'the scope: a rule has no columns and no sort order';
    end if;
    if cmdb.filter_past(p_scope) then
        return 'the scope: a rule checks the items of today; it has no date (at)';
    end if;
    v_problem := cmdb.filter_check(p_scope) ->> 0;
    if v_problem is not null then
        return 'the scope: ' || v_problem;
    end if;
    v_problem := cmdb.filter_check(jsonb_build_object('v', 1, 'class', p_scope -> 'class', 'where', p_test)) ->> 0;
    if v_problem is not null then
        return 'the test: ' || v_problem;
    end if;
    return cmdb.filter_check(reporting.rule_query(p_scope, p_test, p_test_finds, true)) ->> 0;
exception when others then
    return 'the rule cannot be read';
end $$;
