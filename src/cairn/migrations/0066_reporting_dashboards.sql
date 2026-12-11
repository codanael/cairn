-- Phase 6, step 11: dashboards, the data and the view (roadmap 6.6, part 1; design
-- docs/design/phase6-search-quality-reporting.md, sections 3.0 and 3.4; ADR 0059), in the schemas `cmdb` (the
-- engine) and `reporting`.
--
-- A dashboard is a named list of at most 12 widgets. A widget is a definition, never a stored number:
--
-- - `count`: the number of items of a query (`query`, a query of the filter engine, or `saved_query`, the code of a
--   saved search);
-- - `groups`: the number of items per value of one field (`group_by`), the `top` groups (1 to 20, 10 by default) and
--   the rest as "Other"; `chart` is `bars` (default) or `line`. A field of kind list value, criticality, yes or no,
--   class, organization or product model groups by its value; a date field groups by month (YYYY-MM, UTC);
-- - `list`: the first `rows` items of a query (1 to 20, 10 by default), with its columns and sort;
-- - `quality`: the errors per data quality rule at the last run (all rules that are on, or those of `category`).
--
-- The engine (ADR 0052) gets two published functions and a fourth mode of cmdb.filter_sql:
-- - cmdb.filter_sql mode `hit`: the items of the query, every column of cmdb.ci, no order and no limit; the base of
--   the statements built on top of the engine. Replaces cmdb.filter_sql of migration 0064, otherwise the same;
-- - cmdb.filter_group_sql(query, group_by): the statement of the counts per group. The field is resolved by
--   cmdb.filter_field (names from the metamodel), so the rules of ADR 0052 stay whole: the values stay in $1, the
--   number of groups is $2, and the text holds only fixed words, codes read from the metamodel and their labels;
-- - cmdb.search_groups(query, group_by, top) and cmdb.search_count(query): run them as the caller.
--
-- How a dashboard runs (one statement per request): reporting.dashboard_data_json reads the dashboard and computes
-- each widget with these functions, as the caller. So the numbers follow the caller's read scope (ADR 0017): two
-- people who open the same shared dashboard see different numbers, each those of the items they may read; a group by
-- organization gives a scoped caller only the organizations of their items. Nothing is cached. A widget that fails
-- (it names a field the model no longer has, a saved search that is gone or not shared with the caller, a stored
-- definition of a bad shape) gives its plain message and `needs_fix`; the other widgets still show. A widget past the
-- time limit of the request (15 seconds) stops the whole statement: the API answers 503.
--
-- Rights, as for saved searches (ADR 0055), checked by the trigger `dashboard_0_rules` (CMD03, 403), also for a
-- direct SQL write: every role may make private dashboards (the read-only roles too); sharing with an organization
-- needs a role that may write and write access to it; sharing with everyone needs an administrator; only the owner or
-- an administrator changes or deletes a dashboard. The owner comes from the change set, never from the input. The
-- widgets must pass reporting.widget_problem on save. Shared dashboards keep versions in reporting.history (kind
-- `dashboard`).
--
-- Who reads: `reporting.dashboard` has row level security and the policies of `reporting.saved_query`. No function
-- here is SECURITY DEFINER; the functions of `reporting` build no SQL text (the engine of the module cmdb does).
--
-- Seeded: the dashboard `overview`, shared with everyone, owned by Cairn (an administrator may change it): items, by
-- class, by organization, by lifecycle, by criticality, by end-of-support status, added per month, and the data
-- quality errors by rule.
--
-- Replaces cmdb.filter_sql of migration 0064 (create or replace) and reporting.check_share of migration 0060 (create
-- or replace: it now calls the new reporting.check_share with three arguments). Extends the check of
-- reporting.history.kind (migration 0061) with `dashboard`. No new extension.
--
-- Undo: drop table reporting.dashboard and the functions reporting.trg_dashboard_rules, reporting.trg_dashboard_history,
-- reporting.widget_query, reporting.widget_problem, reporting.widgets_problem, reporting.quality_widget,
-- reporting.widget_data, reporting.dashboard_json, reporting.dashboards_json, reporting.find_dashboard,
-- reporting.dashboard_get, reporting.dashboard_data_json, reporting.check_share(text, uuid, text),
-- cmdb.search_count, cmdb.search_groups and cmdb.filter_group_sql; create or replace cmdb.filter_sql of migration 0064
-- and reporting.check_share of migration 0060 again; delete from reporting.history where kind = 'dashboard' and set
-- the check of history.kind back to ('saved_query', 'quality_rule'). The dashboards are lost; nothing refers to them.
set local search_path = cmdb, public;

-- 1. The engine ------------------------------------------------------------------------------------------------------

-- Replaces cmdb.filter_sql of migration 0064: a fourth mode, `hit`. Otherwise the same.
-- The full statement of a query, for a mode:
-- - `page`: parameters $1 the query (jsonb), $2 the limit and $3 the offset (int); one JSON document with the total,
--   the page and the columns. For plan checks: `prepare q(jsonb, int, int) as <text>; explain analyze execute
--   q('<query>', 50, 0)`.
-- - `rows`: parameters $1 the query (jsonb) and $2 the number of rows (int); one row per item, a JSON array of texts
--   (cmdb.filter_column), in the order of the query. `op` is the path of the organization of the item, from the first
--   organization the caller sees, as the CSV import reads it (cmdb.import_cis_organization of migration 0016).
-- - `ids`: parameter $1 the query (jsonb); one row per item: `id` and `org_id`, in no order and without a limit. The
--   columns and the sort of the query are not read. For the data quality rules (reporting.quality_run_rule).
-- - `hit`: parameter $1 the query (jsonb); one row per item with every column of cmdb.ci (the alias `c`), in no order
--   and without a limit. The columns and the sort of the query are not read. The base of cmdb.filter_group_sql.
-- With a date (`at`), the items are the versions of cmdb.ci_history valid at that time and not deleted, turned back
-- into rows of cmdb.ci under the alias `c` (index ci_history_period for the owner; the policy of cmdb.ci_history for a
-- scoped caller).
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
    if p_mode is null or p_mode not in ('page', 'rows', 'ids', 'hit') then
        perform filter_error('{}', 'the mode of the statement is page, rows, ids or hit');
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
    if p_mode = 'hit' then
        return v_hit;
    end if;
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

-- The statement of the counts of a query per value of the field p_group_by (design section 3.4). Parameters: $1 the
-- query (jsonb), $2 the number of groups to give (int); the rest is "other". One JSON document: the field, its label,
-- `by` (`value`, or `month` for a date field), the total, the groups (key, label, count) and the other items.
-- - The field is resolved by cmdb.filter_field, in the class of the query (and at its date): its expression comes
--   from the metamodel, never from the input. Fields that group: the class (the class of each item, its code), the
--   organization (its id; the name read through party.organization_info as the caller), list values and the
--   criticality (the code; the label of the metamodel), yes or no, the product model and the operating system (the
--   id; manufacturer, name and version), and the dates (by month, in UTC). Other fields refuse (CMD01).
-- - The groups with the most items come first; for months, the most recent ones, shown oldest first. An item with
--   no value is in the group with the key null.
-- - The counts add up: total = the sum of the groups + other = the count of the query.
create function cmdb.filter_group_sql(p_query jsonb, p_group_by text) returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_hit text := filter_sql(p_query, 'hit');
    v_classes smallint[] := filter_classes(p_query);
    v_past boolean := filter_past(p_query);
    f record;
    v_field_label text;
    v_key text;
    v_label text;
    v_by text := 'value';
    v_rank text := 'g.n desc, g.key nulls last';
    v_show text := 'g.n desc, g.key nulls last';
begin
    select * into f from filter_field(p_group_by, v_classes, '{group_by}', v_past);
    select x.f_label into v_field_label from filter_column(f.f_name, v_classes, '{group_by}', v_past) x;
    if f.f_kind = 'class' then
        v_key := '(select k.code from cmdb.ci_class k where k.id = c.class_id)';
        v_label := '(select k.label from cmdb.ci_class k where k.code = g.key)';
    elsif f.f_kind = 'org' then
        v_key := '(c.org_id)::text';
        v_label := '(select o.name from party.organization_info o where o.id = g.key::uuid)';
    elsif f.f_kind in ('list', 'criticality') then
        v_key := format('(%s)', f.f_expr);
        v_label := case when f.f_vals is null then 'g.key'
                        else format('coalesce((select v ->> ''label'' from jsonb_array_elements(%L::jsonb) v '
                                    'where v ->> ''code'' = g.key limit 1), g.key)', f.f_vals::text) end;
    elsif f.f_kind = 'bool' then
        v_key := format('(%s)::text', f.f_expr);
        v_label := '(case g.key when ''true'' then ''Yes'' when ''false'' then ''No'' end)';
    elsif f.f_kind = 'ref' and f.f_attr is null then
        -- product_model, os_model (a reference to an item, an attribute of type ci_ref, does not group).
        v_key := format('(%s)::text', f.f_expr);
        v_label := '(select concat_ws('' '', mf.name, m.name, nullif(m.version, '''')) from catalog.product_model m '
                   'join catalog.manufacturer mf on mf.id = m.manufacturer_id where m.id = g.key::uuid)';
    elsif f.f_kind in ('date', 'timestamp') then
        v_key := case when f.f_kind = 'date' then format('to_char(%s, ''YYYY-MM'')', f.f_expr)
                      else format('to_char(%s at time zone ''UTC'', ''YYYY-MM'')', f.f_expr) end;
        v_label := 'g.key';
        v_by := 'month';
        v_rank := 'g.key desc nulls last';
        v_show := 'g.key nulls last';
    else
        perform filter_error('{group_by}', format('%s cannot be a group: choose a list value, a yes or no, the class, '
                                                  'the organization, a model or a date', f.f_name));
    end if;
    return format($sql$
with hit as (%s),
counted as (
    select x.key, count(*) as n from (select %s as key from hit c) x group by x.key),
ranked as (
    select g.key, g.n, row_number() over (order by %s) as r from counted g)
select jsonb_build_object(
    'field', %L, 'label', %L, 'by', %L, 'top', $2,
    'total', coalesce((select sum(g.n) from counted g), 0)::bigint,
    'other', coalesce((select sum(g.n) from ranked g where g.r > $2), 0)::bigint,
    'other_groups', (select count(*) from ranked g where g.r > $2),
    'groups', coalesce((select jsonb_agg(jsonb_build_object('key', g.key, 'label', %s, 'count', g.n) order by %s)
                        from ranked g where g.r <= $2), '[]'::jsonb))
$sql$, v_hit, v_key, v_rank, f.f_name, v_field_label, v_by, v_label, v_show);
end $$;

-- The counts of a query per value of a field, as the caller (cmdb.filter_group_sql): the groups follow the caller's
-- read scope, so a group by organization gives only the organizations of the items they may read. p_top: 1 to 50.
-- STABLE, JIT off, as cmdb.search_json.
create function cmdb.search_groups(p_query jsonb, p_group_by text, p_top int default 10) returns jsonb
language plpgsql stable set search_path = cmdb, public set jit = off as $$
declare
    v_answer jsonb;
begin
    if p_top is null or p_top not between 1 and 50 then
        perform filter_error('{top}', 'must be between 1 and 50');
    end if;
    execute filter_group_sql(p_query, p_group_by) into v_answer using p_query, p_top;
    return v_answer;
end $$;

-- The number of items of a query, as the caller (the statement of mode `ids`, counted).
create function cmdb.search_count(p_query jsonb) returns bigint
language plpgsql stable set search_path = cmdb, public set jit = off as $$
declare
    v_count bigint;
begin
    execute 'select count(*) from (' || filter_sql(p_query, 'ids') || E'\n) x' into v_count using p_query;
    return v_count;
end $$;

-- 2. The table -------------------------------------------------------------------------------------------------------

set local search_path = reporting, public;

create table dashboard (
    id          bigint generated always as identity primary key,
    code        text not null unique check (code ~ '^[a-z0-9]+(-[a-z0-9]+)*$' and length(code) <= 80),
    name        text not null check (length(btrim(name)) between 1 and 200),
    description text check (length(description) <= 2000),
    widgets     jsonb not null default '[]'
                check (jsonb_typeof(widgets) = 'array' and jsonb_array_length(widgets) <= 12
                       and octet_length(widgets::text) <= 262144),
    owner       text not null check (owner <> ''),
    owner_name  text not null,
    visibility  text not null default 'private' check (visibility in ('private', 'organization', 'everyone')),
    org_id      uuid,
    row_version int not null default 1,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    updated_by  text not null,
    constraint dashboard_org check ((visibility = 'organization') = (org_id is not null))
);
comment on table dashboard is
    'A named list of widgets over queries of the filter engine (ADR 0059): a definition; the numbers are computed as '
    'the caller each time';
comment on column dashboard.widgets is
    'At most 12 widgets, in order: {title, kind (count, groups, list, quality), query or saved_query, group_by, top, '
    'chart, rows, category}, checked by reporting.widget_problem on save';
comment on column dashboard.owner is
    'The Keycloak subject of the person who made it; with sign-in off, the declared actor; `cairn` for the seeded one';
comment on column dashboard.org_id is
    'For visibility organization: shared with the readers of this organization (no foreign key across modules)';
create index dashboard_owner on dashboard (owner);
create index dashboard_org on dashboard (org_id) where org_id is not null;

alter table history drop constraint history_kind_check;
alter table history add constraint history_kind_check check (kind in ('saved_query', 'quality_rule', 'dashboard'));

-- 3. Rules -----------------------------------------------------------------------------------------------------------

-- May the caller share p_what (`a search`, `a dashboard`) this way? CMD03 (403) when not: everyone needs an
-- administrator; an organization needs a role that may write and write access to it. CMD01 for an organization the
-- caller does not see.
create function reporting.check_share(p_visibility text, p_org uuid, p_what text) returns void
language plpgsql stable as $$
declare
    v_roles text[] := rights.current_roles();
begin
    if p_visibility = 'private' or v_roles is null or 'admin' = any (v_roles) then
        if p_visibility = 'organization'
           and not exists (select 1 from party.organization_info o where o.id = p_org) then
            raise exception 'unknown organization' using errcode = 'CMD01';
        end if;
        return;
    end if;
    if p_visibility = 'everyone' then
        raise exception 'only an administrator shares % with everyone', p_what using errcode = 'CMD03';
    end if;
    if not exists (select 1 from rights.user_role r where r.code = any (v_roles) and r.can_write)
       or not rights.may_write_org(p_org) then
        raise exception 'to share % with an organization, you need a role that may write and write access to '
                        'that organization', p_what using errcode = 'CMD03';
    end if;
    if not exists (select 1 from party.organization_info o where o.id = p_org) then
        raise exception 'unknown organization' using errcode = 'CMD01';
    end if;
end $$;

-- Replaces reporting.check_share of migration 0060: the same rule, written once for searches and dashboards.
create or replace function reporting.check_share(p_visibility text, p_org uuid) returns void
language plpgsql stable as $$
begin
    perform reporting.check_share(p_visibility, p_org, 'a search');
end $$;

-- The query of a widget for the caller p_me: its own `query`, or the query of the saved search `saved_query` if the
-- caller may open it. CMD01 when it has both or neither, or when the saved search is gone or not shared with the
-- caller (one message for both: the answer does not tell whether a search exists).
create function reporting.widget_query(p_widget jsonb, p_me text) returns jsonb
language plpgsql stable as $$
declare
    q reporting.saved_query;
begin
    if (p_widget ? 'query') = (p_widget ? 'saved_query') then
        raise exception 'a widget has a query or a saved search (saved_query), one of them' using errcode = 'CMD01';
    end if;
    if p_widget ? 'query' then
        if jsonb_typeof(p_widget -> 'query') <> 'object' then
            raise exception 'query must be a query of the search (a JSON object)' using errcode = 'CMD01';
        end if;
        return p_widget -> 'query';
    end if;
    if jsonb_typeof(p_widget -> 'saved_query') <> 'string' then
        raise exception 'saved_query must be the code of a saved search' using errcode = 'CMD01';
    end if;
    q := reporting.find(p_widget ->> 'saved_query', p_me);
    if q.id is null then
        raise exception 'the saved search of this widget does not exist, or it is not shared with you'
            using errcode = 'CMD01';
    end if;
    return q.query;
end $$;

-- Is a whole number of a widget (top, rows) missing or between 1 and p_max?
create function reporting.widget_number_ok(p_value jsonb, p_max int) returns boolean
language sql immutable as $$
    select p_value is null
           or (jsonb_typeof(p_value) = 'number' and (p_value #>> '{}') ~ '^[0-9]{1,3}$'
               and (p_value #>> '{}')::int between 1 and p_max)
$$;

-- What is wrong with one widget for the caller p_me, in words; null when it runs. Its keys, kind, title and numbers,
-- then the query (its own or the saved search's) and the group field, checked by the engine. Never raises: a
-- definition the engine cannot read gives a plain message.
create function reporting.widget_problem(p_widget jsonb, p_me text) returns text
language plpgsql stable as $$
declare
    v_kind text;
    v_keys text[];
    v_query jsonb;
    v_message text;
begin
    if jsonb_typeof(p_widget) is distinct from 'object' then
        return 'a widget is a JSON object';
    end if;
    v_kind := p_widget ->> 'kind';
    if jsonb_typeof(p_widget -> 'kind') is distinct from 'string'
       or v_kind not in ('count', 'groups', 'list', 'quality') then
        return 'kind must be count, groups, list or quality';
    end if;
    v_keys := case v_kind
        when 'count' then '{title,kind,query,saved_query}'
        when 'groups' then '{title,kind,query,saved_query,group_by,top,chart}'
        when 'list' then '{title,kind,query,saved_query,rows}'
        else '{title,kind,category}' end;
    if exists (select 1 from jsonb_object_keys(p_widget) k where k <> all (v_keys)) then
        return format('a widget of kind %s has the keys %s only', v_kind, array_to_string(v_keys, ', '));
    end if;
    if jsonb_typeof(p_widget -> 'title') is distinct from 'string'
       or char_length(btrim(p_widget ->> 'title')) not between 1 and 200 then
        return 'title must be a text of 1 to 200 characters';
    end if;
    if v_kind = 'quality' then
        if p_widget ? 'category'
           and (jsonb_typeof(p_widget -> 'category') <> 'string' or char_length(p_widget ->> 'category') > 50) then
            return 'category must be a text of at most 50 characters';
        end if;
        return null;
    end if;
    if v_kind = 'groups' then
        if jsonb_typeof(p_widget -> 'group_by') is distinct from 'string' then
            return 'group_by must be the name of a field';
        elsif not reporting.widget_number_ok(p_widget -> 'top', 20) then
            return 'top must be a whole number from 1 to 20';
        elsif p_widget ? 'chart' and p_widget -> 'chart' not in ('"bars"'::jsonb, '"line"'::jsonb) then
            return 'chart must be bars or line';
        end if;
    elsif v_kind = 'list' and not reporting.widget_number_ok(p_widget -> 'rows', 20) then
        return 'rows must be a whole number from 1 to 20';
    end if;
    v_query := reporting.widget_query(p_widget, p_me);
    if v_kind = 'groups' then
        perform cmdb.filter_group_sql(v_query, p_widget ->> 'group_by');
    else
        perform cmdb.filter_sql(v_query, 'page');
    end if;
    return null;
exception
    when sqlstate 'CMD01' then
        get stacked diagnostics v_message = message_text;
        return v_message;
    when others then
        return 'the widget cannot be read';
end $$;

-- The first problem of a list of widgets, with its place (`widgets[2]: ...`); null when every widget runs.
create function reporting.widgets_problem(p_widgets jsonb, p_me text) returns text
language plpgsql stable as $$
begin
    if jsonb_typeof(p_widgets) is distinct from 'array' then
        return 'widgets must be a list';
    elsif jsonb_array_length(p_widgets) > 12 then
        return 'a dashboard has 12 widgets at most';
    end if;
    return (select format('widgets[%s]: %s', u.n - 1, p.problem)
            from jsonb_array_elements(p_widgets) with ordinality as u(w, n)
            cross join lateral (select reporting.widget_problem(u.w, p_me) as problem) p
            where p.problem is not null
            order by u.n limit 1);
end $$;

-- The owner, the bookkeeping and the rights of a dashboard, as for a saved search (reporting.trg_saved_query_rules):
-- the owner comes from the change set; only the owner or an administrator changes or deletes it; its code and owner
-- never change; sharing follows reporting.check_share; new or changed widgets must run (reporting.widgets_problem, for
-- the caller: a saved search a widget names must be one the caller may open).
create function reporting.trg_dashboard_rules() returns trigger
language plpgsql as $$
declare
    v_actor text;
    v_subject text;
    v_problem text;
begin
    select i.actor, i.actor_subject into v_actor, v_subject
    from cmdb.change_set_info i where i.id = cmdb.current_change_set();
    if tg_op = 'INSERT' then
        new.owner := coalesce(v_subject, v_actor);
        new.owner_name := v_actor;
        new.row_version := 1;
        new.created_at := now();
    else
        if old.owner is distinct from reporting.caller() and not reporting.may_manage() then
            raise exception 'only the owner or an administrator changes a dashboard' using errcode = 'CMD03';
        end if;
        if tg_op = 'DELETE' then
            return old;
        end if;
        if new.id <> old.id or new.code <> old.code or new.owner <> old.owner or new.owner_name <> old.owner_name
           or new.created_at <> old.created_at then
            raise exception 'the code and the owner of a dashboard never change' using errcode = 'CMD01';
        end if;
        new.row_version := old.row_version + 1;
    end if;
    new.updated_at := now();
    new.updated_by := v_actor;
    if new.visibility <> 'private'
       and (tg_op = 'INSERT' or new.visibility <> old.visibility or new.org_id is distinct from old.org_id) then
        perform reporting.check_share(new.visibility, new.org_id, 'a dashboard');
    end if;
    if tg_op = 'INSERT' or new.widgets <> old.widgets then
        v_problem := reporting.widgets_problem(new.widgets, reporting.caller());
        if v_problem is not null then
            raise exception 'the dashboard is not valid: %', v_problem using errcode = 'CMD01';
        end if;
    end if;
    return new;
end $$;

create trigger dashboard_0_rules before insert or update or delete on dashboard
    for each row execute function reporting.trg_dashboard_rules();

-- A version of a shared dashboard: each write while it is shared, and the write that stops sharing it or deletes it.
-- Written as the caller (the insert policy of `history` of migration 0060).
create function reporting.trg_dashboard_history() returns trigger
language plpgsql as $$
declare
    r reporting.dashboard;
begin
    if tg_op = 'DELETE' then
        r := old;
    else
        r := new;
    end if;
    if (tg_op <> 'DELETE' and new.visibility <> 'private') or (tg_op <> 'INSERT' and old.visibility <> 'private') then
        insert into reporting.history (kind, code, row_version, op, change_set_id, owner, visibility, org_id,
                                       snapshot)
        values ('dashboard', r.code, r.row_version, lower(tg_op), cmdb.current_change_set(), r.owner, r.visibility,
                r.org_id,
                jsonb_build_object('name', r.name, 'description', r.description, 'widgets', r.widgets,
                                   'visibility', r.visibility, 'org_id', r.org_id, 'owner_name', r.owner_name,
                                   'updated_by', r.updated_by));
    end if;
    return null;
end $$;

create trigger dashboard_history after insert or update or delete on dashboard
    for each row execute function reporting.trg_dashboard_history();

-- 4. Policies and grants ---------------------------------------------------------------------------------------------

alter table dashboard enable row level security;
create policy dashboard_read on dashboard for select to cairn_scoped
    using (owner = (select reporting.caller()) or visibility = 'everyone'
           or (visibility = 'organization' and org_id = any ((select rights.read_orgs())::uuid[])));
create policy dashboard_add on dashboard for insert to cairn_scoped
    with check (owner = (select reporting.caller()));
create policy dashboard_change on dashboard for update to cairn_scoped
    using (owner = (select reporting.caller())) with check (owner = (select reporting.caller()));
create policy dashboard_remove on dashboard for delete to cairn_scoped
    using (owner = (select reporting.caller()));

grant select, insert, update, delete on dashboard to cairn_scoped;

-- 5. What the API calls ----------------------------------------------------------------------------------------------

-- The errors per data quality rule at the last run, among the items the caller reads (reporting.quality_counts and the
-- policies of quality_daily): the rules that are on, of one category or all, most errors first. `day` is null before
-- the first run, and then every count is null.
create function reporting.quality_widget(p_category text) returns jsonb
language sql stable as $$
    with counts as materialized (select * from reporting.quality_counts(null))
    select jsonb_build_object(
        'day', reporting.quality_day(),
        'rules', coalesce(jsonb_agg(jsonb_build_object(
                     'code', r.code, 'name', r.name, 'category', r.category, 'state', r.state,
                     'checked', case when reporting.quality_day() is not null then coalesce(c.checked, 0) end,
                     'errors', case when reporting.quality_day() is not null then coalesce(c.errors, 0) end)
                 order by coalesce(c.errors, 0) desc, lower(r.name), r.code), '[]'::jsonb))
    from reporting.quality_rule r left join counts c on c.rule_id = r.id
    where r.enabled and (p_category is null or r.category = p_category)
$$;

-- The numbers of one widget that passed reporting.widget_problem, as the caller: `{total}` for a count, the answer of
-- cmdb.search_groups for groups, of cmdb.search_json (the first rows) for a list, of reporting.quality_widget for
-- quality.
create function reporting.widget_data(p_widget jsonb, p_me text) returns jsonb
language plpgsql stable as $$
declare
    v_kind text := p_widget ->> 'kind';
begin
    if v_kind = 'quality' then
        return reporting.quality_widget(p_widget ->> 'category');
    elsif v_kind = 'count' then
        return jsonb_build_object('total', cmdb.search_count(reporting.widget_query(p_widget, p_me)));
    elsif v_kind = 'groups' then
        return cmdb.search_groups(reporting.widget_query(p_widget, p_me), p_widget ->> 'group_by',
                                  coalesce((p_widget ->> 'top')::int, 10));
    end if;
    return cmdb.search_json(reporting.widget_query(p_widget, p_me), coalesce((p_widget ->> 'rows')::int, 10), 0);
end $$;

-- One dashboard as the API gives it, for the caller p_me (the subject; null with sign-in off), without its widgets.
create function reporting.dashboard_json(d reporting.dashboard, p_me text) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'code', d.code, 'name', d.name, 'description', d.description, 'owner_name', d.owner_name,
        'mine', coalesce(d.owner = p_me, false),
        'may_change', coalesce(d.owner = p_me, false) or reporting.may_manage(),
        'visibility', d.visibility,
        'organization', case when d.org_id is null then null
                             else jsonb_build_object('id', d.org_id, 'name', party.organization_name(d.org_id)) end,
        'widget_count', jsonb_array_length(d.widgets),
        'row_version', d.row_version, 'created_at', d.created_at, 'updated_at', d.updated_at,
        'updated_by', d.updated_by)
$$;

-- The dashboards the caller sees (their own, and those shared with them), by name, each with `needs_fix` when one of
-- its widgets does not run for the caller.
create function reporting.dashboards_json(p_me text, p_limit int, p_offset int) returns jsonb
language sql stable as $$
    with seen as (
        select d from reporting.dashboard d where reporting.sees(d.owner, d.visibility, d.org_id, p_me)),
    page as (
        select s.d from seen s order by lower((s.d).name), (s.d).code limit p_limit offset p_offset)
    select jsonb_build_object(
        'total', (select count(*) from seen), 'limit', p_limit, 'offset', p_offset,
        'items', coalesce((select jsonb_agg(reporting.dashboard_json(p.d, p_me)
                                            || jsonb_build_object('needs_fix',
                                                   reporting.widgets_problem((p.d).widgets, p_me) is not null)
                                            order by lower((p.d).name), (p.d).code)
                           from page p), '[]'::jsonb))
$$;

-- The dashboard with this code if the caller may open it (they see it, or they may change any dashboard); else null.
create function reporting.find_dashboard(p_code text, p_me text) returns reporting.dashboard
language sql stable as $$
    select d from reporting.dashboard d
    where d.code = p_code and (reporting.sees(d.owner, d.visibility, d.org_id, p_me) or reporting.may_manage())
$$;

-- The definition of a dashboard: its fields and its widgets in order, each with its problem for the caller. Null when
-- the caller may not open it.
create function reporting.dashboard_get(p_code text, p_me text) returns jsonb
language plpgsql stable as $$
declare
    d reporting.dashboard := reporting.find_dashboard(p_code, p_me);
begin
    if d.id is null then
        return null;
    end if;
    return reporting.dashboard_json(d, p_me) || jsonb_build_object(
        'widgets', coalesce((select jsonb_agg(jsonb_build_object(
                                 'position', u.n - 1, 'title', left(u.w ->> 'title', 200), 'kind', u.w ->> 'kind',
                                 'definition', u.w, 'problem', p.problem, 'needs_fix', p.problem is not null)
                             order by u.n)
                             from jsonb_array_elements(d.widgets) with ordinality as u(w, n)
                             cross join lateral (select reporting.widget_problem(u.w, p_me) as problem) p),
                            '[]'::jsonb));
end $$;

-- The numbers of every widget of a dashboard, as the caller; null when they may not open it. One widget that fails
-- gives its message (`problem`, `needs_fix`) and no data; the others still show. A time limit stops the whole call.
create function reporting.dashboard_data_json(p_code text, p_me text) returns jsonb
language plpgsql stable set jit = off as $$
declare
    d reporting.dashboard := reporting.find_dashboard(p_code, p_me);
    v_widget jsonb;
    v_n int;
    v_problem text;
    v_data jsonb;
    v_out jsonb := '[]';
begin
    if d.id is null then
        return null;
    end if;
    for v_widget, v_n in select u.w, u.n - 1 from jsonb_array_elements(d.widgets) with ordinality as u(w, n) loop
        v_problem := reporting.widget_problem(v_widget, p_me);
        v_data := null;
        if v_problem is null then
            begin
                v_data := reporting.widget_data(v_widget, p_me);
            exception
                when sqlstate 'CMD01' then
                    get stacked diagnostics v_problem = message_text;
                when others then
                    v_problem := 'the numbers of this widget cannot be computed';
            end;
        end if;
        v_out := v_out || jsonb_build_object(
            'position', v_n, 'title', left(v_widget ->> 'title', 200), 'kind', v_widget ->> 'kind',
            'definition', v_widget, 'problem', v_problem, 'needs_fix', v_problem is not null, 'data', v_data);
    end loop;
    return reporting.dashboard_json(d, p_me) || jsonb_build_object('widgets', v_out);
end $$;

-- 6. The seeded dashboard --------------------------------------------------------------------------------------------

-- "Overview", shared with everyone, owned by Cairn: an administrator may change it. Written before any change set
-- exists, so the triggers are off for this one row (it has no version in reporting.history).
alter table dashboard disable trigger dashboard_0_rules;
alter table dashboard disable trigger dashboard_history;
insert into dashboard (code, name, description, widgets, owner, owner_name, visibility, updated_by)
values ('overview', 'Overview',
        'The items you may read: how many, of which class, organization, lifecycle state, criticality and end of '
        'support, the items added per month, and the data quality errors.',
        '[{"title": "Items", "kind": "count", "query": {"v": 1}},
          {"title": "Items by class", "kind": "groups", "query": {"v": 1}, "group_by": "class"},
          {"title": "Items by organization", "kind": "groups", "query": {"v": 1}, "group_by": "organization"},
          {"title": "Items by lifecycle state", "kind": "groups", "query": {"v": 1, "include_obsolete": true},
           "group_by": "lifecycle"},
          {"title": "Items by criticality", "kind": "groups", "query": {"v": 1}, "group_by": "criticality"},
          {"title": "Items by end-of-support status", "kind": "groups", "query": {"v": 1}, "group_by": "eol_status"},
          {"title": "Items added per month", "kind": "groups", "query": {"v": 1, "include_obsolete": true},
           "group_by": "created_at", "top": 12, "chart": "line"},
          {"title": "Data quality errors by rule", "kind": "quality"}]',
        'cairn', 'Cairn', 'everyone', 'migration 0066');
alter table dashboard enable trigger dashboard_0_rules;
alter table dashboard enable trigger dashboard_history;
