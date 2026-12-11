-- Phase 6, step 6: saved searches and favourites (roadmap 6.3; design docs/design/phase6-search-quality-reporting.md,
-- sections 3.0 and 3.2; ADR 0055), in the new schema `reporting` of the new module `reporting`.
--
-- - `reporting.saved_query`: a query of the filter engine (ADR 0052) with a name. A saved search is a definition,
--   not data: running it always runs the engine as the caller (`cmdb.search_json`, `cmdb.search_rows`), so two
--   people who open the same shared search see different items, each those they may read.
-- - `reporting.favourite`: a person's stars on saved searches (dashboards come later).
-- - `reporting.history`: the versions of shared searches (each write of a shared search, and the write that stops
--   sharing it or deletes it). Private searches keep only `updated_at`.
--
-- Who is who. The owner of a search or a star is the Keycloak subject of the person (or machine client) who made it;
-- with sign-in off, the declared actor of the change set. The database reads it from the change set of the write
-- (`cmdb.change_set_info`), never from the input. For a read, the policies read the subject that `rights.set_caller`
-- set for a scoped caller; a trusted caller (an administrator, sign-in off, or read isolation off) is let through the
-- policies, so the read functions below also filter by the subject the API gives them (`p_me`; null with sign-in
-- off: then every search is visible, as every item is).
--
-- Rights (design question 4, decided by the owner), checked by the trigger `saved_query_0_rules` (CMD03, 403):
-- - every role may save private searches and set stars, also the read-only roles (RSSI, risk manager, IT manager):
--   these are the person's own settings, not CMDB data;
-- - only the owner or an administrator changes or deletes a search;
-- - sharing with an organization needs a role that may write (`rights.user_role.can_write`) and write access to that
--   organization; sharing with everyone needs an administrator.
--
-- Who reads (ADR 0017, docs/data-access.md rule 13): every table has row level security and a policy for
-- `cairn_scoped`. A private search is visible to its owner only; a search shared with an organization to the readers
-- of that organization (`rights.read_orgs()`); a search shared with everyone to everyone. A version of the history
-- follows the same rule, with the sharing of that version. A star is visible to its owner only. No function here is
-- SECURITY DEFINER; none builds SQL text (the engine of the module cmdb does, under the rules of ADR 0052).
--
-- When the model changes, a search can name a field that is gone. It stays stored; the list marks it "needs a fix"
-- (`reporting.query_problem`), and running it gives the plain error of the engine (CMD01, 422).
--
-- No new extension. `normalize` needs a UTF-8 database (the codes of searches are made from their names).
--
-- Undo: `drop schema reporting cascade;` (every saved search, star and version is lost; nothing else refers to them).

create schema reporting;
grant usage on schema reporting to cairn_scoped;
set local search_path = reporting, public;

-- 1. Tables ----------------------------------------------------------------------------------------------------------

create table saved_query (
    id          bigint generated always as identity primary key,
    code        text not null unique check (code ~ '^[a-z0-9]+(-[a-z0-9]+)*$' and length(code) <= 80),
    name        text not null check (length(btrim(name)) between 1 and 200),
    description text check (length(description) <= 2000),
    query       jsonb not null check (jsonb_typeof(query) = 'object' and octet_length(query::text) <= 65536),
    owner       text not null check (owner <> ''),
    owner_name  text not null,
    visibility  text not null default 'private' check (visibility in ('private', 'organization', 'everyone')),
    org_id      uuid,
    row_version int not null default 1,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    updated_by  text not null,
    constraint saved_query_org check ((visibility = 'organization') = (org_id is not null))
);
comment on table saved_query is
    'A named query of the filter engine (ADR 0052, ADR 0055): a definition; running it gives the rows of the caller';
comment on column saved_query.code is 'Made by the server from the name (linux-servers, linux-servers-2); never changes';
comment on column saved_query.owner is
    'The Keycloak subject of the person who saved it; with sign-in off, the declared actor. Never changes';
comment on column saved_query.owner_name is 'The actor name of the owner (the preferred username), for people';
comment on column saved_query.org_id is
    'For visibility organization: shared with the readers of this organization (party.organization_info; no foreign '
    'key across modules)';
create index saved_query_owner on saved_query (owner);
create index saved_query_org on saved_query (org_id) where org_id is not null;

create table favourite (
    owner      text not null,
    kind       text not null default 'query' check (kind in ('query')),
    query_id   bigint not null references saved_query (id) on delete cascade,
    position   int not null default 0,
    created_at timestamptz not null default now(),
    primary key (owner, kind, query_id)
);
comment on table favourite is 'A person''s stars on saved searches (dashboards come with phase 6, step 11)';
comment on column favourite.owner is
    'The Keycloak subject of the person; empty with sign-in off (one list for everybody: nobody signs in)';
create index favourite_query on favourite (query_id);

create table history (
    id            bigint generated always as identity primary key,
    kind          text not null check (kind in ('saved_query')),
    code          text not null,
    row_version   int not null,
    op            text not null check (op in ('insert', 'update', 'delete')),
    at            timestamptz not null default now(),
    change_set_id bigint not null,  -- a cmdb.change_set_info; no foreign key across modules (ADR 0003)
    owner         text not null,
    visibility    text not null check (visibility in ('private', 'organization', 'everyone')),
    org_id        uuid,
    snapshot      jsonb not null
);
comment on table history is
    'Versions of shared searches: who changed what and when. A version is visible as the search was then';
create index history_code on history (kind, code, id desc);

-- 2. Who calls -------------------------------------------------------------------------------------------------------

-- The subject of the caller: of the change set of a write, else the one rights.set_caller set for a scoped caller.
-- Null for a read of a trusted caller and with sign-in off.
create function reporting.caller() returns text
language sql stable as $$
    select coalesce(
        (select i.actor_subject from cmdb.change_set_info i
         where i.id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint),
        rights.caller_subject())
$$;

-- May the caller change any search: an administrator, or a caller without roles (sign-in off, a trusted caller).
create function reporting.may_manage() returns boolean
language sql stable as $$
    select rights.current_roles() is null or 'admin' = any (rights.current_roles())
$$;

-- Does the caller p_me see a search with this owner and sharing? The rule of the policies, for the read functions of
-- a trusted caller (the policies do not apply to them). A null p_me (sign-in off) sees every search.
create function reporting.sees(p_owner text, p_visibility text, p_org uuid, p_me text) returns boolean
language sql stable as $$
    select p_me is null or p_owner = p_me or p_visibility = 'everyone'
           or (p_visibility = 'organization' and rights.may_read_org(p_org))
$$;

-- 3. Rules -----------------------------------------------------------------------------------------------------------

-- May the caller share a search this way? CMD03 (403) when not: everyone needs an administrator; an organization
-- needs a role that may write and write access to it. CMD01 for an organization the caller does not see.
create function reporting.check_share(p_visibility text, p_org uuid) returns void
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
        raise exception 'only an administrator shares a search with everyone' using errcode = 'CMD03';
    end if;
    if not exists (select 1 from rights.user_role r where r.code = any (v_roles) and r.can_write)
       or not rights.may_write_org(p_org) then
        raise exception 'to share a search with an organization, you need a role that may write and write access to '
                        'that organization' using errcode = 'CMD03';
    end if;
    if not exists (select 1 from party.organization_info o where o.id = p_org) then
        raise exception 'unknown organization' using errcode = 'CMD01';
    end if;
end $$;

-- The owner, the bookkeeping and the rights of a search. The owner comes from the change set (cmdb.current_change_set
-- raises CMD01 without one), never from the input. Only the owner or an administrator changes or deletes a search;
-- its code and owner never change. A new or changed query must pass the engine's check (cmdb.filter_check).
create function reporting.trg_saved_query_rules() returns trigger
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
            raise exception 'only the owner or an administrator changes a saved search' using errcode = 'CMD03';
        end if;
        if tg_op = 'DELETE' then
            return old;
        end if;
        if new.id <> old.id or new.code <> old.code or new.owner <> old.owner or new.owner_name <> old.owner_name
           or new.created_at <> old.created_at then
            raise exception 'the code and the owner of a saved search never change' using errcode = 'CMD01';
        end if;
        new.row_version := old.row_version + 1;
    end if;
    new.updated_at := now();
    new.updated_by := v_actor;
    if new.visibility <> 'private'
       and (tg_op = 'INSERT' or new.visibility <> old.visibility or new.org_id is distinct from old.org_id) then
        perform reporting.check_share(new.visibility, new.org_id);
    end if;
    if tg_op = 'INSERT' or new.query <> old.query then
        v_problem := cmdb.filter_check(new.query) ->> 0;
        if v_problem is not null then
            raise exception 'the query is not valid: %', v_problem using errcode = 'CMD01';
        end if;
    end if;
    return new;
end $$;

create trigger saved_query_0_rules before insert or update or delete on saved_query
    for each row execute function reporting.trg_saved_query_rules();

-- A version of a shared search: each write while it is shared, and the write that stops sharing it or deletes it.
-- Written as the caller (no SECURITY DEFINER): the insert policy of `history` lets a scoped caller write versions of
-- their own searches in their own change set, and only from inside a trigger.
create function reporting.trg_saved_query_history() returns trigger
language plpgsql as $$
declare
    r reporting.saved_query;
begin
    if tg_op = 'DELETE' then
        r := old;
    else
        r := new;
    end if;
    if (tg_op <> 'DELETE' and new.visibility <> 'private') or (tg_op <> 'INSERT' and old.visibility <> 'private') then
        insert into reporting.history (kind, code, row_version, op, change_set_id, owner, visibility, org_id,
                                       snapshot)
        values ('saved_query', r.code, r.row_version, lower(tg_op), cmdb.current_change_set(), r.owner, r.visibility,
                r.org_id,
                jsonb_build_object('name', r.name, 'description', r.description, 'query', r.query,
                                   'visibility', r.visibility, 'org_id', r.org_id, 'owner_name', r.owner_name,
                                   'updated_by', r.updated_by));
    end if;
    return null;
end $$;

create trigger saved_query_history after insert or update or delete on saved_query
    for each row execute function reporting.trg_saved_query_history();

-- The owner of a star comes from the change set (empty with sign-in off); a star never moves to another owner or
-- search.
create function reporting.trg_favourite_rules() returns trigger
language plpgsql as $$
begin
    if tg_op = 'INSERT' then
        perform cmdb.current_change_set();
        new.owner := coalesce(reporting.caller(), '');
        new.created_at := now();
    elsif new.owner <> old.owner or new.kind <> old.kind or new.query_id <> old.query_id then
        raise exception 'a star never moves' using errcode = 'CMD01';
    end if;
    return new;
end $$;

create trigger favourite_0_rules before insert or update on favourite
    for each row execute function reporting.trg_favourite_rules();

-- 4. Policies and grants ---------------------------------------------------------------------------------------------

-- Each `(select ...)` is computed once per statement.
alter table saved_query enable row level security;
create policy saved_query_read on saved_query for select to cairn_scoped
    using (owner = (select reporting.caller()) or visibility = 'everyone'
           or (visibility = 'organization' and org_id = any ((select rights.read_orgs())::uuid[])));
create policy saved_query_add on saved_query for insert to cairn_scoped
    with check (owner = (select reporting.caller()));
create policy saved_query_change on saved_query for update to cairn_scoped
    using (owner = (select reporting.caller())) with check (owner = (select reporting.caller()));
create policy saved_query_remove on saved_query for delete to cairn_scoped
    using (owner = (select reporting.caller()));

alter table favourite enable row level security;
create policy favourite_own on favourite to cairn_scoped
    using (owner = (select reporting.caller()))
    with check (owner = (select reporting.caller())
                and exists (select 1 from reporting.saved_query q where q.id = favourite.query_id));

alter table history enable row level security;
create policy history_read on history for select to cairn_scoped
    using (owner = (select reporting.caller()) or visibility = 'everyone'
           or (visibility = 'organization' and org_id = any ((select rights.read_orgs())::uuid[])));
-- A version only from inside a trigger (trg_saved_query_history), for the caller's own search, in the change set of
-- this transaction: a plain `insert into reporting.history` of a scoped caller is refused (as catalog.history).
create policy history_add on history for insert to cairn_scoped
    with check (pg_trigger_depth() > 0
                and owner = (select reporting.caller())
                and change_set_id = (select cmdb.current_change_set()));

grant select, insert, update, delete on saved_query, favourite to cairn_scoped;
grant select, insert on history to cairn_scoped;

-- 5. What the API calls ----------------------------------------------------------------------------------------------

-- What is wrong with a stored query now, in words (the first error of cmdb.filter_check); null when it runs. A query
-- that the engine cannot read at all gives a plain message, never an error: the list of searches must still open.
create function reporting.query_problem(p_query jsonb) returns text
language plpgsql stable as $$
begin
    return cmdb.filter_check(p_query) ->> 0;
exception when others then
    return 'the saved query cannot be read';
end $$;

-- One search as the API gives it, for the caller p_me (the subject; null with sign-in off).
create function reporting.saved_query_json(q reporting.saved_query, p_me text) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'code', q.code, 'name', q.name, 'description', q.description, 'query', q.query,
        'class', q.query ->> 'class', 'owner_name', q.owner_name, 'mine', coalesce(q.owner = p_me, false),
        'may_change', coalesce(q.owner = p_me, false) or reporting.may_manage(),
        'visibility', q.visibility,
        'organization', case when q.org_id is null then null
                             else jsonb_build_object('id', q.org_id, 'name', party.organization_name(q.org_id)) end,
        'favourite', exists (select 1 from reporting.favourite f
                             where f.owner = coalesce(p_me, '') and f.kind = 'query' and f.query_id = q.id),
        'problem', p.problem, 'needs_fix', p.problem is not null,
        'row_version', q.row_version, 'created_at', q.created_at, 'updated_at', q.updated_at,
        'updated_by', q.updated_by)
    from (select reporting.query_problem(q.query) as problem) p
$$;

-- The searches the caller sees (their own, and those shared with them), favourites first in their order, then by
-- name; with p_favourites, the favourites only. Every search the caller sees, whatever its owner.
create function reporting.saved_queries_json(p_me text, p_favourites boolean, p_limit int, p_offset int)
returns jsonb language sql stable as $$
    with seen as (
        select q, f.position as star
        from reporting.saved_query q
        left join reporting.favourite f on f.owner = coalesce(p_me, '') and f.kind = 'query' and f.query_id = q.id
        where reporting.sees(q.owner, q.visibility, q.org_id, p_me)
          and (not p_favourites or f.query_id is not null)),
    page as (
        select s.q from seen s
        order by s.star is null, s.star, lower((s.q).name), (s.q).code
        limit p_limit offset p_offset)
    select jsonb_build_object(
        'total', (select count(*) from seen), 'limit', p_limit, 'offset', p_offset,
        'items', coalesce((select jsonb_agg(reporting.saved_query_json(p.q, p_me)) from page p), '[]'::jsonb))
$$;

-- The search with this code if the caller may open it (they see it, or they may change any search); else null.
create function reporting.find(p_code text, p_me text) returns reporting.saved_query
language sql stable as $$
    select q from reporting.saved_query q
    where q.code = p_code and (reporting.sees(q.owner, q.visibility, q.org_id, p_me) or reporting.may_manage())
$$;

create function reporting.saved_query_get(p_code text, p_me text) returns jsonb
language plpgsql stable as $$
declare
    q reporting.saved_query := reporting.find(p_code, p_me);
begin
    if q.id is null then
        return null;
    end if;
    return reporting.saved_query_json(q, p_me);
end $$;

-- The base of the code of a search: its name in lower case, without accents, words joined by `-` (60 characters at
-- most); `search` when nothing is left.
create function reporting.code_base(p_name text) returns text
language sql immutable as $$
    select coalesce(nullif(btrim(left(btrim(regexp_replace(
               regexp_replace(normalize(lower(p_name), NFKD), '[̀-ͯ]', '', 'g'),
               '[^a-z0-9]+', '-', 'g'), '-'), 60), '-'), ''), 'search')
$$;

-- Save a search: the code is the base of its name, then `-2`, `-3`... while it is taken (also by a search the caller
-- does not see: the unique index sees every code). The trigger sets the owner and checks the rights and the query.
create function reporting.save_query(p_name text, p_description text, p_query jsonb, p_visibility text, p_org uuid)
returns jsonb language plpgsql as $$
declare
    v_base text := reporting.code_base(p_name);
    v_code text;
    q reporting.saved_query;
begin
    for n in 1..100 loop
        v_code := case when n = 1 then v_base else v_base || '-' || n end;
        begin
            insert into reporting.saved_query (code, name, description, query, owner, owner_name, visibility, org_id,
                                     updated_by)
            values (v_code, p_name, p_description, p_query, '?', '', p_visibility,
                    case when p_visibility = 'organization' then p_org end, '')
            returning * into q;
            return reporting.saved_query_json(q, reporting.caller());
        exception when unique_violation then
            null;  -- the code is taken: try the next one
        end;
    end loop;
    raise exception 'too many saved searches have this name: choose another name' using errcode = 'CMD01';
end $$;

-- Change a search: p_changes holds the keys to change (name, description, query, visibility, organization_id).
-- Null when the caller may not open it; `{"stale": true}` when p_row_version is given and the search changed since;
-- CMD03 when the caller is not its owner or an administrator.
create function reporting.update_saved_query(p_code text, p_me text, p_changes jsonb, p_row_version int)
returns jsonb language plpgsql as $$
declare
    q reporting.saved_query := reporting.find(p_code, p_me);
    v_visibility text;
    v_org uuid;
begin
    if q.id is null then
        return null;
    end if;
    if q.owner is distinct from p_me and not reporting.may_manage() then
        raise exception 'only the owner or an administrator changes a saved search' using errcode = 'CMD03';
    end if;
    if p_row_version is not null and p_row_version <> q.row_version then
        return jsonb_build_object('stale', true);
    end if;
    v_visibility := coalesce(p_changes ->> 'visibility', q.visibility);
    v_org := case when v_visibility <> 'organization' then null
                  when p_changes ? 'organization_id' then (p_changes ->> 'organization_id')::uuid
                  when q.visibility = 'organization' then q.org_id end;
    if v_visibility = 'organization' and v_org is null then
        raise exception 'choose the organization to share the search with' using errcode = 'CMD01';
    end if;
    update reporting.saved_query s
    set name = case when p_changes ? 'name' then p_changes ->> 'name' else s.name end,
        description = case when p_changes ? 'description' then p_changes ->> 'description' else s.description end,
        query = case when p_changes ? 'query' then p_changes -> 'query' else s.query end,
        visibility = v_visibility,
        org_id = v_org
    where s.id = q.id
    returning * into q;
    return reporting.saved_query_json(q, p_me);
end $$;

-- Delete a search (its stars go with it). Null when the caller may not open it; CMD03 when they may not change it.
create function reporting.delete_saved_query(p_code text, p_me text) returns boolean
language plpgsql as $$
declare
    q reporting.saved_query := reporting.find(p_code, p_me);
begin
    if q.id is null then
        return null;
    end if;
    if q.owner is distinct from p_me and not reporting.may_manage() then
        raise exception 'only the owner or an administrator deletes a saved search' using errcode = 'CMD03';
    end if;
    delete from reporting.saved_query where id = q.id;
    return true;
end $$;

-- The query of a search the caller may open, ready to run; null when they may not open it. A query that names what
-- the model no longer has is CMD01 (422) with the error of the engine: "this saved search needs a fix: ...".
create function reporting.runnable(p_code text, p_me text) returns reporting.saved_query
language plpgsql stable as $$
declare
    q reporting.saved_query := reporting.find(p_code, p_me);
    v_problem text;
begin
    if q.id is null then
        return null;
    end if;
    v_problem := reporting.query_problem(q.query);
    if v_problem is not null then
        raise exception 'this saved search needs a fix: %', v_problem using errcode = 'CMD01';
    end if;
    return q;
end $$;

-- Run a search: a page of its items as the caller (cmdb.search_json: the items, the total and the sort positions
-- follow the caller's read scope), with its code and name. Null when the caller may not open it.
create function reporting.run_json(p_code text, p_me text, p_limit int, p_offset int) returns jsonb
language plpgsql stable set jit = off as $$
declare
    q reporting.saved_query := reporting.runnable(p_code, p_me);
begin
    if q.id is null then
        return null;
    end if;
    return cmdb.search_json(q.query, p_limit, p_offset) || jsonb_build_object('code', q.code, 'name', q.name);
end $$;

-- The rows of a search for an export by URL (cmdb.search_rows, as the caller: the header first, then one array of
-- texts per item). No row when the caller may not open it.
create function reporting.saved_query_rows(p_code text, p_me text, p_max int) returns setof jsonb
language plpgsql stable set jit = off as $$
declare
    q reporting.saved_query := reporting.runnable(p_code, p_me);
begin
    if q.id is null then
        return;
    end if;
    return query select r from cmdb.search_rows(q.query, p_max) r;
end $$;

-- Set or remove the caller's star on a search. Null when the caller may not open the search; else whether it has the
-- star now. A new star goes last.
create function reporting.set_favourite(p_code text, p_me text, p_on boolean) returns boolean
language plpgsql as $$
declare
    q reporting.saved_query := reporting.find(p_code, p_me);
begin
    if q.id is null then
        return null;
    end if;
    if p_on then
        insert into reporting.favourite (owner, kind, query_id, position)
        select '', 'query', q.id, coalesce(max(f.position), 0) + 1
        from reporting.favourite f where f.owner = coalesce(p_me, '') and f.kind = 'query'
        on conflict do nothing;
    else
        delete from reporting.favourite f where f.owner = coalesce(p_me, '') and f.kind = 'query' and f.query_id = q.id;
    end if;
    return p_on;
end $$;
