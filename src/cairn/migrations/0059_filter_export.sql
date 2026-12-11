-- Phase 6, step 5: export to CSV and Excel (roadmap 6.2; design docs/design/phase6-search-quality-reporting.md,
-- sections 3.1 and 4; ADR 0052 and ADR 0054), in the schema `cmdb`.
--
-- `cmdb.search_rows(query, max)` gives the rows of a query for an export: the same statement as the search
-- (cmdb.filter_sql, mode `rows`), with the columns and the sort of the query and without paging. The first row is the
-- header: `{"columns": [{"field", "label", "kind"}, ...]}`. Every other row is a JSON array with one text (or null)
-- per column, as a file shows it:
--
-- - `organization`: the path of names from the first organization the caller sees (`Group/Retail`), as the CSV
--   import reads it; `product_model` and `os_model`: `manufacturer/model` or `manufacturer/model/version`;
-- - an attribute: its stored value as text (`attrs ->> code`: a text as it is, a number, true or false, JSON);
-- - `identifier:<kind>`: the values of the item, joined by `; `;
-- - `created_at`, `updated_at`, `last_seen_at`: ISO 8601 in UTC (`2026-12-01T08:00:00Z`); dates as YYYY-MM-DD;
-- - the codes of class, lifecycle, criticality and end-of-support status.
--
-- So a file with these columns can be edited and imported again. Python reads the rows from a cursor in blocks and
-- writes the file as it goes (docs/data-access.md, rule 4 has this one stated exception: one statement, many rows).
--
-- Two new columns, for a page as for an export (they are columns only, not fields of a filter or a sort):
--
-- - `contact:<role>`: the names of the people and teams with that role on the item, joined by `; `
--   (party.ci_contact_info, as the caller: the policies of party apply);
-- - `rel:<type>:<direction>`: the names of the live items linked by relationships of that type (`out`: the item is
--   the source; `in`: the target; a symmetric type gives both ends), by name, at most 20, then `and N more`.
--
-- The rules of ADR 0052 stay as they are: the query is the only parameter of the statement ($1, with $2 the number
-- of rows); a role code and a relationship type are read from their tables and written with format('%L') or as an
-- id; every function is SECURITY INVOKER and the statement runs as the caller, so an export holds only the rows the
-- caller may read. cmdb.search_rows is STABLE: PostgreSQL refuses any write in what it runs. An export has 100,000
-- rows at most: a query that finds more is refused (CMD01) before the first row leaves the database.
--
-- Replaces cmdb.filter_columns and cmdb.filter_sql of migration 0056 (their latest definition; migrations 0057 and
-- 0058 did not change them). New: cmdb.filter_column, cmdb.filter_column_set, cmdb.search_rows. No table, no index,
-- no SECURITY DEFINER function, no new extension.
--
-- Undo: drop the functions cmdb.search_rows, cmdb.filter_column_set and cmdb.filter_column; create cmdb.filter_columns
-- and cmdb.filter_sql of migration 0056 again (with `create or replace`). No data is changed.
set local search_path = cmdb, public;

-- 1. One column ------------------------------------------------------------------------------------------------------

-- One column of a query (p_col at p_path): its canonical name, its label, its kind, its cell for a page (f_cell, a
-- JSON value) and its cell for an export (f_text, a text). A field of cmdb.filter_field, or one of the two columns
-- that are not fields: `contact:<role>` and `rel:<type>:<direction>`. An export reads the alias `op` (the path of
-- the organization, cmdb.filter_sql) next to the row `c`.
create function cmdb.filter_column(p_col text, p_classes smallint[], p_path text[])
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
        -- The live items at the other end, on each side the direction names (both for a symmetric type).
        select string_agg(format('select o.id, o.name from cmdb.ci_rel r join cmdb.ci o on o.id = r.%s '
                                 'and o.deleted_at is null where r.%s = c.id and r.rel_type_id = %s '
                                 'and r.deleted_at is null', s.other, s.mine, t.id), ' union all ' order by s.n)
        into v_from
        from (values (1, 'out', 'source_ci_id', 'target_ci_id'), (2, 'in', 'target_ci_id', 'source_ci_id'))
             s(n, d, mine, other)
        where s.d = v_dir or t.is_symmetric;
        f_text := format('(select case when count(*) > 20 then string_agg(x.name, ''; '' order by x.n) '
                         'filter (where x.n <= 20) || format('' and %%s more'', count(*) - 20) '
                         'else string_agg(x.name, ''; '' order by x.n) end '
                         'from (select l.name, row_number() over (order by lower(l.name), l.id) as n from (%s) l) x)',
                         v_from);
        f_cell := format('to_jsonb(%s)', f_text);
        return next;
        return;
    end if;
    select * into f from filter_field(p_col, p_classes, p_path);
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
            format('(select string_agg(i.value, ''; '' order by i.normalized, i.value) from cmdb.ci_identifier i '
                   'where i.ci_id = c.id and i.kind = %L)', f.f_attr)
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
create function cmdb.filter_column_set(p_query jsonb, p_classes smallint[])
returns table (f_names jsonb, f_cells text, f_head jsonb, f_texts text)
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_cols jsonb := coalesce(nullif(p_query -> 'columns', 'null'::jsonb),
                             '["name", "class", "lifecycle", "organization", "criticality", "eol_status"]');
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
        select * into f from filter_column(v_col #>> '{}', p_classes, array['columns', v_n::text]);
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

-- 2. The statement ---------------------------------------------------------------------------------------------------

-- Replaces cmdb.filter_columns of migration 0056: the columns are read by cmdb.filter_column, so a page shows the
-- columns `contact:<role>` and `rel:<type>:<direction>` too. Otherwise the same.
create or replace function cmdb.filter_columns(p_query jsonb, p_classes smallint[])
returns table (f_names jsonb, f_cells text)
language sql stable set search_path = cmdb, public as $$
    select s.f_names, s.f_cells from cmdb.filter_column_set(p_query, p_classes) s
$$;

-- Replaces cmdb.filter_sql of migration 0056: a second mode, `rows`, for an export. Otherwise the same.
-- The full statement of a query, for a mode:
-- - `page`: parameters $1 the query (jsonb), $2 the limit and $3 the offset (int); one JSON document with the total,
--   the page and the columns. For plan checks: `prepare q(jsonb, int, int) as <text>; explain analyze execute
--   q('<query>', 50, 0)`.
-- - `rows`: parameters $1 the query (jsonb) and $2 the number of rows (int); one row per item, a JSON array of texts
--   (cmdb.filter_column), in the order of the query. `op` is the path of the organization of the item, from the first
--   organization the caller sees, as the CSV import reads it (cmdb.import_cis_organization of migration 0016).
-- The text holds no value of the query: only fixed words, paths into $1, codes and ids read from the metamodel.
create or replace function cmdb.filter_sql(p_query jsonb, p_mode text default 'page') returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_where text;
    v_classes smallint[];
    v_cols record;
    v_ord record;
    v_hit text;
begin
    if p_mode is null or p_mode not in ('page', 'rows') then
        perform filter_error('{}', 'the mode of the statement is page or rows');
    end if;
    v_where := filter_where(p_query);
    v_classes := filter_classes(p_query);
    select * into v_cols from filter_column_set(p_query, v_classes);
    select * into v_ord from filter_order(p_query, v_classes);
    v_hit := format($sql$
    select c.* from cmdb.ci c
    where c.deleted_at is null%s%s
      and %s$sql$,
        case when p_query -> 'include_obsolete' = 'true'::jsonb then ''
             else E'\n      and c.lifecycle not in (select s.code from cmdb.lifecycle_state s where s.is_obsolete)' end,
        case when v_classes is null then ''
             else format(E'\n      and c.class_id = any (%L::smallint[])', v_classes::text) end,
        v_where);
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

-- 3. What the API calls ----------------------------------------------------------------------------------------------

-- The rows of a query for an export, as the caller: first the header (`{"columns": [{field, label, kind}]}`), then one
-- JSON array of texts per item, in the order of the query. At most p_max rows (1 to 100,000): a query that finds more
-- is refused, so a file never stops in the middle without a word. Runs the statement of cmdb.filter_sql (mode `rows`)
-- with the query as $1. STABLE: PostgreSQL refuses any write in what it runs. JIT is off, as in cmdb.search_json.
-- A set-returning PL/pgSQL function gives its rows when it has them all (PostgreSQL keeps them in memory up to
-- work_mem, then in a temporary file): the limit and the time limit of the export apply before the first row leaves.
create function cmdb.search_rows(p_query jsonb, p_max int) returns setof jsonb
language plpgsql stable set search_path = cmdb, public set jit = off as $$
declare
    v_sql text;
    v_count bigint;
begin
    if p_max is null or p_max not between 1 and 100000 then
        perform filter_error('{}', 'an export has 1 to 100,000 rows');
    end if;
    v_sql := filter_sql(p_query, 'rows');
    return next (select jsonb_build_object('columns', s.f_head)
                 from filter_column_set(p_query, filter_classes(p_query)) s);
    return query execute v_sql using p_query, p_max + 1;
    get diagnostics v_count = row_count;
    if v_count > p_max then
        perform filter_error('{}', format('the search finds more than %s items: add a condition to export it',
                                          to_char(p_max, 'FM999,999,999')));
    end if;
end $$;
