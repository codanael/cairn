-- Phase 6, step 12: dashboards, the editor (roadmap 6.6, part 2; design docs/design/phase6-search-quality-reporting.md,
-- section 3.4; ADR 0059), in the schema `reporting`.
--
-- Step 11 (migration 0066) stores dashboards and computes their numbers; its triggers already check every write (the
-- owner from the change set, the rights of sharing, the widgets must run). This step adds what the API calls to write
-- them, a preview of widgets that are not saved, and stars on dashboards:
--
-- - reporting.save_dashboard, reporting.update_dashboard and reporting.delete_dashboard: as reporting.save_query,
--   reporting.update_saved_query and reporting.delete_saved_query of migration 0060. The code is made by the server
--   from the name (`servers`, then `servers-2`); `dashboard` when the name has no letter or digit;
-- - reporting.dashboard_preview_json: the numbers of a list of widgets that is not saved, as the caller, for the editor.
--   It writes nothing and reads only what the caller may read, as reporting.dashboard_data_json;
-- - reporting.widgets_json: the numbers of a list of widgets, each widget in its own block (a widget that fails gives
--   its message, the others still show); the loop of reporting.dashboard_data_json, now shared with the preview;
-- - stars: `reporting.favourite` gets the kind `dashboard` (the design names one table of stars, of kind `query` or
--   `dashboard`), with a column `dashboard_id` (on delete cascade). A row has the id of a saved search or of a
--   dashboard, as its kind says. The primary key (owner, kind, query_id) becomes an id, with one unique index per
--   kind; reporting.set_favourite of migration 0060 keeps working unchanged (`on conflict do nothing` sees every unique
--   index). reporting.set_dashboard_favourite sets or removes a star;
-- - reporting.dashboards_json(p_me, p_favourites, p_limit, p_offset): the list with the stars first (in their order),
--   then by name; with p_favourites, the starred ones only. The function of migration 0066 with three arguments stays,
--   unchanged.
--
-- Rights: nothing new. The triggers of migration 0066 check every write, also a direct SQL write; the functions here
-- check the owner first only to answer 403 with a plain message, before the trigger would. Row level security of
-- `favourite` now lets a person star a dashboard they may read, and only for themselves. No function here is SECURITY
-- DEFINER, and none builds SQL text.
--
-- Replaces reporting.trg_favourite_rules of migration 0060 (a star of a dashboard never moves either),
-- reporting.dashboard_json of migration 0066 (with `favourite`) and reporting.dashboard_data_json of migration 0066 (it
-- calls reporting.widgets_json; the answer is the same). Replaces the policy favourite_own of migration 0060.
--
-- Undo: delete from reporting.favourite where kind = 'dashboard'; drop the indexes favourite_query_once,
-- favourite_dashboard_once and favourite_dashboard, the constraint favourite_target, the column dashboard_id and the
-- column id (and its primary key); set query_id not null and add the primary key (owner, kind, query_id) back; set the
-- check of favourite.kind back to ('query'); create the policy favourite_own of migration 0060 and the functions
-- reporting.trg_favourite_rules of migration 0060, reporting.dashboard_json and reporting.dashboard_data_json of
-- migration 0066 again; drop the functions reporting.widgets_json, reporting.dashboard_preview_json,
-- reporting.save_dashboard, reporting.update_dashboard, reporting.delete_dashboard, reporting.set_dashboard_favourite
-- and reporting.dashboards_json(text, boolean, int, int). Dashboards written with the editor stay.
set local search_path = reporting, public;

-- 1. Stars on dashboards ---------------------------------------------------------------------------------------------

alter table favourite drop constraint favourite_pkey;
alter table favourite add column id bigint generated always as identity;
alter table favourite add constraint favourite_pkey primary key (id);
alter table favourite alter column query_id drop not null;
alter table favourite add column dashboard_id bigint references dashboard (id) on delete cascade;
alter table favourite drop constraint favourite_kind_check;
alter table favourite add constraint favourite_kind_check check (kind in ('query', 'dashboard'));
alter table favourite add constraint favourite_target
    check ((kind = 'query' and query_id is not null and dashboard_id is null)
           or (kind = 'dashboard' and dashboard_id is not null and query_id is null));
create unique index favourite_query_once on favourite (owner, query_id) where kind = 'query';
create unique index favourite_dashboard_once on favourite (owner, dashboard_id) where kind = 'dashboard';
create index favourite_dashboard on favourite (dashboard_id) where dashboard_id is not null;
comment on table favourite is 'A person''s stars on saved searches (kind query) and dashboards (kind dashboard)';
comment on column favourite.dashboard_id is 'The starred dashboard, for kind dashboard; null for kind query';

-- Replaces reporting.trg_favourite_rules of migration 0060: the owner of a star comes from the change set (empty with
-- sign-in off); a star never moves to another owner, saved search or dashboard.
create or replace function reporting.trg_favourite_rules() returns trigger
language plpgsql as $$
begin
    if tg_op = 'INSERT' then
        perform cmdb.current_change_set();
        new.owner := coalesce(reporting.caller(), '');
        new.created_at := now();
    elsif new.owner <> old.owner or new.kind <> old.kind or new.query_id is distinct from old.query_id
          or new.dashboard_id is distinct from old.dashboard_id then
        raise exception 'a star never moves' using errcode = 'CMD01';
    end if;
    return new;
end $$;

-- Replaces the policy of migration 0060: a person reads and writes their own stars only, on a saved search or a
-- dashboard they may read.
drop policy favourite_own on favourite;
create policy favourite_own on favourite to cairn_scoped
    using (owner = (select reporting.caller()))
    with check (owner = (select reporting.caller())
                and ((kind = 'query'
                      and exists (select 1 from reporting.saved_query q where q.id = favourite.query_id))
                     or (kind = 'dashboard'
                         and exists (select 1 from reporting.dashboard d where d.id = favourite.dashboard_id))));

-- 2. Reads -----------------------------------------------------------------------------------------------------------

-- Replaces reporting.dashboard_json of migration 0066: also `favourite`, the caller's star.
create or replace function reporting.dashboard_json(d reporting.dashboard, p_me text) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'code', d.code, 'name', d.name, 'description', d.description, 'owner_name', d.owner_name,
        'mine', coalesce(d.owner = p_me, false),
        'may_change', coalesce(d.owner = p_me, false) or reporting.may_manage(),
        'visibility', d.visibility,
        'organization', case when d.org_id is null then null
                             else jsonb_build_object('id', d.org_id, 'name', party.organization_name(d.org_id)) end,
        'favourite', exists (select 1 from reporting.favourite f
                             where f.owner = coalesce(p_me, '') and f.kind = 'dashboard' and f.dashboard_id = d.id),
        'widget_count', jsonb_array_length(d.widgets),
        'row_version', d.row_version, 'created_at', d.created_at, 'updated_at', d.updated_at,
        'updated_by', d.updated_by)
$$;

-- The dashboards the caller sees (their own, and those shared with them): the starred ones first in their order, then
-- by name; with p_favourites, the starred ones only. Each with `needs_fix` when one of its widgets does not run for the
-- caller.
create function reporting.dashboards_json(p_me text, p_favourites boolean, p_limit int, p_offset int) returns jsonb
language sql stable as $$
    with seen as (
        select d, f.position as star
        from reporting.dashboard d
        left join reporting.favourite f
               on f.owner = coalesce(p_me, '') and f.kind = 'dashboard' and f.dashboard_id = d.id
        where reporting.sees(d.owner, d.visibility, d.org_id, p_me)
          and (not p_favourites or f.dashboard_id is not null)),
    page as (
        select s.d, s.star from seen s
        order by s.star is null, s.star, lower((s.d).name), (s.d).code
        limit p_limit offset p_offset)
    select jsonb_build_object(
        'total', (select count(*) from seen), 'limit', p_limit, 'offset', p_offset,
        'items', coalesce((select jsonb_agg(reporting.dashboard_json(p.d, p_me)
                                            || jsonb_build_object('needs_fix',
                                                   reporting.widgets_problem((p.d).widgets, p_me) is not null)
                                            order by p.star is null, p.star, lower((p.d).name), (p.d).code)
                           from page p), '[]'::jsonb))
$$;

-- The numbers of a list of widgets, as the caller, in order: each with its position, title, kind and definition, and
-- either its numbers (`data`) or what is wrong (`problem`, `needs_fix`). Each widget is checked and computed in its
-- own block: one that fails does not hide the others. A time limit stops the whole call.
create function reporting.widgets_json(p_widgets jsonb, p_me text) returns jsonb
language plpgsql stable set jit = off as $$
declare
    v_widget jsonb;
    v_n int;
    v_problem text;
    v_data jsonb;
    v_out jsonb := '[]';
begin
    for v_widget, v_n in select u.w, u.n - 1 from jsonb_array_elements(p_widgets) with ordinality as u(w, n) loop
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
    return v_out;
end $$;

-- Replaces reporting.dashboard_data_json of migration 0066: the same answer, with the loop in reporting.widgets_json.
create or replace function reporting.dashboard_data_json(p_code text, p_me text) returns jsonb
language plpgsql stable set jit = off as $$
declare
    d reporting.dashboard := reporting.find_dashboard(p_code, p_me);
begin
    if d.id is null then
        return null;
    end if;
    return reporting.dashboard_json(d, p_me) || jsonb_build_object('widgets', reporting.widgets_json(d.widgets, p_me));
end $$;

-- The numbers of widgets that are not saved (the editor shows them before a save), as the caller: `{widgets}` as
-- reporting.dashboard_data_json gives them. Writes nothing. CMD01 when p_widgets is not a list of at most 12.
create function reporting.dashboard_preview_json(p_widgets jsonb, p_me text) returns jsonb
language plpgsql stable set jit = off as $$
begin
    if jsonb_typeof(p_widgets) is distinct from 'array' then
        raise exception 'widgets must be a list' using errcode = 'CMD01';
    elsif jsonb_array_length(p_widgets) > 12 then
        raise exception 'a dashboard has 12 widgets at most' using errcode = 'CMD01';
    end if;
    return jsonb_build_object('widgets', reporting.widgets_json(p_widgets, p_me));
end $$;

-- 3. Writes ----------------------------------------------------------------------------------------------------------

-- Save a new dashboard: the code is the base of its name (reporting.code_base; `dashboard` when the name has no letter
-- or digit), then `-2`, `-3`... while it is taken (also by a dashboard the caller does not see: the unique index sees
-- every code). The trigger sets the owner and checks the rights and the widgets. The definition as
-- reporting.dashboard_get gives it.
create function reporting.save_dashboard(p_name text, p_description text, p_widgets jsonb, p_visibility text,
                                         p_org uuid, p_me text)
returns jsonb language plpgsql as $$
declare
    v_base text := reporting.code_base(p_name);
    v_code text;
    d reporting.dashboard;
begin
    if v_base = 'search' and position('search' in lower(p_name)) = 0 then
        v_base := 'dashboard';
    end if;
    for n in 1..100 loop
        v_code := case when n = 1 then v_base else v_base || '-' || n end;
        begin
            insert into reporting.dashboard (code, name, description, widgets, owner, owner_name, visibility, org_id,
                                             updated_by)
            values (v_code, p_name, p_description, p_widgets, '?', '', p_visibility,
                    case when p_visibility = 'organization' then p_org end, '')
            returning * into d;
            return reporting.dashboard_get(d.code, p_me);
        exception when unique_violation then
            null;  -- the code is taken: try the next one
        end;
    end loop;
    raise exception 'too many dashboards have this name: choose another name' using errcode = 'CMD01';
end $$;

-- Change a dashboard: p_changes holds the keys to change (name, description, widgets, visibility, organization_id).
-- Null when the caller may not open it; `{"stale": true}` when p_row_version is given and the dashboard changed since
-- (also by a change that commits while this one runs: the update itself checks the row_version again); CMD03 when the caller is not its owner or an administrator (the trigger checks it again, and the rest).
create function reporting.update_dashboard(p_code text, p_me text, p_changes jsonb, p_row_version int)
returns jsonb language plpgsql as $$
declare
    d reporting.dashboard := reporting.find_dashboard(p_code, p_me);
    v_visibility text;
    v_org uuid;
begin
    if d.id is null then
        return null;
    end if;
    if d.owner is distinct from p_me and not reporting.may_manage() then
        raise exception 'only the owner or an administrator changes a dashboard' using errcode = 'CMD03';
    end if;
    if p_row_version is not null and p_row_version <> d.row_version then
        return jsonb_build_object('stale', true);
    end if;
    v_visibility := coalesce(p_changes ->> 'visibility', d.visibility);
    v_org := case when v_visibility <> 'organization' then null
                  when p_changes ? 'organization_id' then (p_changes ->> 'organization_id')::uuid
                  when d.visibility = 'organization' then d.org_id end;
    if v_visibility = 'organization' and v_org is null then
        raise exception 'choose the organization to share the dashboard with' using errcode = 'CMD01';
    end if;
    update reporting.dashboard x
    set name = case when p_changes ? 'name' then p_changes ->> 'name' else x.name end,
        description = case when p_changes ? 'description' then p_changes ->> 'description' else x.description end,
        widgets = case when p_changes ? 'widgets' then p_changes -> 'widgets' else x.widgets end,
        visibility = v_visibility,
        org_id = v_org
    where x.id = d.id and (p_row_version is null or x.row_version = p_row_version);
    -- A change that committed after the check above (the update waits for it, then reads the row again): stale.
    if not found and p_row_version is not null then
        return jsonb_build_object('stale', true);
    end if;
    return reporting.dashboard_get(p_code, p_me);
end $$;

-- Delete a dashboard (the stars go with it; a shared one keeps its versions). Null when the caller may not open it;
-- CMD03 when they may not change it.
create function reporting.delete_dashboard(p_code text, p_me text) returns boolean
language plpgsql as $$
declare
    d reporting.dashboard := reporting.find_dashboard(p_code, p_me);
begin
    if d.id is null then
        return null;
    end if;
    if d.owner is distinct from p_me and not reporting.may_manage() then
        raise exception 'only the owner or an administrator deletes a dashboard' using errcode = 'CMD03';
    end if;
    delete from reporting.dashboard where id = d.id;
    return true;
end $$;

-- Set or remove the caller's star on a dashboard. Null when the caller may not open it; else whether it has the star
-- now. A new star goes last.
create function reporting.set_dashboard_favourite(p_code text, p_me text, p_on boolean) returns boolean
language plpgsql as $$
declare
    d reporting.dashboard := reporting.find_dashboard(p_code, p_me);
begin
    if d.id is null then
        return null;
    end if;
    if p_on then
        insert into reporting.favourite (owner, kind, dashboard_id, position)
        select '', 'dashboard', d.id, coalesce(max(f.position), 0) + 1
        from reporting.favourite f where f.owner = coalesce(p_me, '') and f.kind = 'dashboard'
        on conflict do nothing;
    else
        delete from reporting.favourite f
        where f.owner = coalesce(p_me, '') and f.kind = 'dashboard' and f.dashboard_id = d.id;
    end if;
    return p_on;
end $$;
