-- Phase 6, step 16: templates of items (roadmap 6.7, part 4; design docs/design/phase6-search-quality-reporting.md,
-- section 3.6; ADR 0063).
--
-- A template is a named set of values that a new item starts with: its class, and the lifecycle, the business
-- criticality, the product model, the operating system and the attributes. A template is not an item: it is in no list
-- of items, no report, no search and no uniqueness rule. Using one is a matter of the screen: the form "New item" fills
-- its fields from the template, and the item is made by the normal `POST /cis`, with every check of a new item.
--
-- The tables are in the schema `catalog` (owned by the cmdb module, next to the product models), not in `cmdb`: the
-- schema `cmdb` keeps the tables of the data model, and a template is not data of the model (ADR 0063).
--
-- - `catalog.ci_template`: code (made by the server from the name: `linux-vm`, then `linux-vm-2`), name, description,
--   class, organization (empty: a template for every organization) and the values (`item_values`).
-- - `catalog.ci_template_history`: every version of a template (insert, change, delete) with the change set of the
--   write (who, when, why).
--
-- The values are checked against the data model on every write that sets them (`catalog.template_problem`, CMD01):
-- the class is concrete and not deprecated, the lifecycle state exists, the criticality is on the scale, the models
-- exist and are of a kind the class takes, and every attribute is defined by the class and has the right type. No
-- attribute of type `ci_ref`: the id of an item would be shown to readers who may not read that item (a template for
-- every organization is read by all of them). A required attribute may be missing: the form asks for it. When the model changes later (an attribute is removed, a
-- model deleted), the template stays; the list marks it "needs a fix" with the reason.
--
-- Rights (design question 14), checked by the trigger `ci_template_0_rules` (CMD03, 403) with the roles and the write
-- scope of the change set:
-- - an administrator (and a trusted caller: sign-in off, the demo loader) manages every template;
-- - a template for every organization: administrators only;
-- - a template of an organization: a role that may write (`rights.user_role.can_write`), the right `create` on its
--   class (`rights.may`), and write access to that organization (`rights.may_write_org`). The same holds for the old
--   row of a change or a delete, and for the new organization of a change.
-- The code, the class and the creation time of a template never change.
--
-- Who reads (ADR 0017, docs/data-access.md rule 13): every role reads the templates for every organization and those
-- of the organizations it may read, as the items. Both tables have row level security and policies for
-- `cairn_scoped`; the history follows the organization of each version. No function here is SECURITY DEFINER; the
-- history is written by a trigger that runs as the caller, and its insert policy accepts a row only from inside a
-- trigger, in the change set of the transaction.
--
-- No new extension. `normalize` needs a UTF-8 database (the codes are made from the names).
--
-- Undo: `drop table catalog.ci_template_history, catalog.ci_template;` and drop the functions catalog.template_* (also catalog.template_model),
-- catalog.templates_json, catalog.save_template, catalog.update_template, catalog.delete_template and
-- catalog.trg_ci_template_*. Every template and its versions are lost; nothing else refers to them.

-- 1. Tables ----------------------------------------------------------------------------------------------------------

create table catalog.ci_template (
    id          bigint generated always as identity primary key,
    code        text not null unique check (code ~ '^[a-z0-9]+(-[a-z0-9]+)*$' and length(code) <= 80),
    name        text not null check (length(btrim(name)) between 1 and 200),
    description text check (length(description) <= 2000),
    class_id    smallint not null references cmdb.ci_class on delete cascade,
    org_id      uuid,  -- a party.organization_info; no foreign key across modules (ADR 0003)
    item_values jsonb not null default '{}'::jsonb
        check (jsonb_typeof(item_values) = 'object' and octet_length(item_values::text) <= 65536),
    row_version int not null default 1,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    updated_by  text not null
);
comment on table catalog.ci_template is
    'Templates of items (ADR 0063): the values a new item of a class starts with. Not items: in no list or report';
comment on column catalog.ci_template.code is 'Made by the server from the name (linux-vm, linux-vm-2); never changes';
comment on column catalog.ci_template.class_id is 'The class of the items made from it; never changes';
comment on column catalog.ci_template.org_id is
    'The organization the template belongs to: its readers see it, its writers manage it. Null: for every organization '
    '(administrators manage it)';
comment on column catalog.ci_template.item_values is
    'The values of a new item: lifecycle, criticality, product_model_id, os_model_id and attrs (each one optional)';
create index ci_template_class on catalog.ci_template (class_id);
create index ci_template_org on catalog.ci_template (org_id) where org_id is not null;

create table catalog.ci_template_history (
    id            bigint generated always as identity primary key,
    change_set_id bigint not null references cmdb.change_set,
    at            timestamptz not null default clock_timestamp(),
    template_id   bigint not null,  -- no foreign key: the versions stay after the template is deleted
    code          text not null,
    op            char(1) not null check (op in ('I', 'U', 'D')),
    org_id        uuid,  -- the organization of the template in this version: who may read the version
    snapshot      jsonb not null
);
comment on table catalog.ci_template_history is
    'Every version of a template, with its change set. A version is visible to the readers of its organization then';
create index ci_template_history_template on catalog.ci_template_history (template_id, id);

-- 2. Rules -----------------------------------------------------------------------------------------------------------

-- Why the caller of this transaction may not manage a template of class p_class_id and organization p_org (null: for
-- every organization); null when they may. A caller without roles (sign-in off, a trusted caller) and an
-- administrator manage every template; a template for every organization needs an administrator; a template of an
-- organization needs a role that may write, the right `create` on the class and write access to the organization.
create function catalog.template_refusal(p_class_id smallint, p_org uuid) returns text
language plpgsql stable as $$
declare
    v_roles text[] := rights.current_roles();
begin
    if v_roles is null or 'admin' = any (v_roles) then
        return null;
    end if;
    if p_org is null then
        return 'only an administrator manages the templates for every organization';
    end if;
    if not exists (select 1 from rights.user_role r where r.code = any (v_roles) and r.can_write) then
        return 'your roles may not change templates';
    end if;
    if not rights.may(p_class_id, 'create') then
        return format('your roles do not allow creating items of class %s, so you may not manage its templates',
                      (select k.label from cmdb.ci_class k where k.id = p_class_id));
    end if;
    if not rights.may_write_org(p_org) then
        return 'you have no write access to the organization of this template';
    end if;
    return null;
end $$;

-- What is wrong with the values p_values of a template of class p_class_id, in words; null when they fit the data
-- model of today. The first problem only. Required attributes may be missing. Never raises: a value it cannot read is a
-- problem, so the list of templates still opens.
create function catalog.template_problem(p_class_id smallint, p_values jsonb) returns text
language plpgsql stable as $$
declare
    k cmdb.ci_class;
    v_bad text;
    v_kind text;
    v_field text;
    uuid_re constant text := '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$';
begin
    select * into k from cmdb.ci_class c where c.id = p_class_id;
    if k.id is null then
        return 'unknown class';
    end if;
    if k.is_abstract then
        return format('class %s is abstract: it has no items', k.label);
    end if;
    if exists (select 1 from cmdb.ci_class d where d.path @> k.path and d.deprecated) then
        return format('class %s is deprecated: no new items can be created in it', k.label);
    end if;
    if jsonb_typeof(p_values) is distinct from 'object' then
        return 'the values must be a JSON object';
    end if;
    select string_agg(key, ', ' order by key) into v_bad
    from jsonb_object_keys(p_values) key
    where key not in ('lifecycle', 'criticality', 'product_model_id', 'os_model_id', 'attrs');
    if v_bad is not null then
        return format('unknown value(s): %s', v_bad);
    end if;
    if p_values ? 'lifecycle' and not exists (select 1 from cmdb.lifecycle_state s
                                              where jsonb_typeof(p_values -> 'lifecycle') = 'string'
                                                and s.code = p_values ->> 'lifecycle') then
        return format('unknown lifecycle state: %s', p_values ->> 'lifecycle');
    end if;
    if p_values ? 'criticality' and (jsonb_typeof(p_values -> 'criticality') is distinct from 'string'
                                     or p_values ->> 'criticality' not in ('critical', 'high', 'medium', 'low')) then
        return format('unknown business criticality: %s', p_values ->> 'criticality');
    end if;
    foreach v_field in array array['product_model', 'os_model'] loop
        if p_values ? (v_field || '_id') then
            if jsonb_typeof(p_values -> (v_field || '_id')) is distinct from 'string'
               or p_values ->> (v_field || '_id') !~ uuid_re then
                return format('%s_id must be the id of a product model', v_field);
            end if;
            select m.kind into v_kind from catalog.product_model m
            where m.id = (p_values ->> (v_field || '_id'))::uuid;
            if v_kind is null then
                return case v_field when 'os_model' then 'unknown operating system model' else 'unknown product model' end;
            end if;
            v_bad := cmdb.model_problem(p_class_id, v_field, v_kind);
            if v_bad is not null then
                return v_bad;
            end if;
        end if;
    end loop;
    if p_values ? 'attrs' then
        if jsonb_typeof(p_values -> 'attrs') is distinct from 'object' then
            return 'attrs must be a JSON object';
        end if;
        select string_agg(a.key, ', ' order by a.key) into v_bad
        from jsonb_object_keys(p_values -> 'attrs') a(key)
        where not exists (select 1 from cmdb.class_attr_effective e where e.class_id = p_class_id and e.code = a.key);
        if v_bad is not null then
            return format('class %s does not define attribute(s): %s', k.label, v_bad);
        end if;
        -- A reference to an item names one item of one organization: the readers of the template (every organization
        -- for a shared one) may not read it, and a new item rarely points to the same one. Templates keep none.
        select string_agg(e.code, ', ' order by e.code) into v_bad
        from cmdb.class_attr_effective e
        join jsonb_each(p_values -> 'attrs') a on a.key = e.code
        where e.class_id = p_class_id and e.data_type = 'ci_ref';
        if v_bad is not null then
            return format('a template keeps no reference to an item: remove attribute(s) %s', v_bad);
        end if;
        select string_agg(e.code || ' (expected ' || e.data_type || ')', ', ' order by e.code) into v_bad
        from cmdb.class_attr_effective e
        join jsonb_each(p_values -> 'attrs') a on a.key = e.code
        where e.class_id = p_class_id
          and not cmdb.attr_value_ok(e.data_type, e.enum_values, e.ref_class_id, a.value, e.lookup_list_id);
        if v_bad is not null then
            return format('wrong value type for attribute(s): %s', v_bad);
        end if;
    end if;
    return null;
exception when others then
    return 'the values of the template cannot be read';
end $$;

-- The rights, the checks and the bookkeeping of a template. Needs a change set (cmdb.current_change_set raises CMD01
-- without one). The rights hold for the old row (a change, a delete) and for the new one (an insert, a change of
-- organization); the code, the class and the creation time never change; new or changed values must fit the data
-- model; a new organization must exist and be active.
create function catalog.trg_ci_template_rules() returns trigger
language plpgsql as $$
declare
    v_actor text;
    v_refusal text;
    v_problem text;
begin
    select i.actor into v_actor from cmdb.change_set_info i where i.id = cmdb.current_change_set();
    if tg_op <> 'INSERT' then
        v_refusal := catalog.template_refusal(old.class_id, old.org_id);
        if v_refusal is not null then
            raise exception '%', v_refusal using errcode = 'CMD03';
        end if;
        if tg_op = 'DELETE' then
            return old;
        end if;
        if new.id <> old.id or new.code <> old.code or new.class_id <> old.class_id
           or new.created_at <> old.created_at then
            raise exception 'the code and the class of a template never change' using errcode = 'CMD01';
        end if;
        new.row_version := old.row_version + 1;
    else
        new.row_version := 1;
        new.created_at := now();
    end if;
    if tg_op = 'INSERT' or new.org_id is distinct from old.org_id then
        v_refusal := catalog.template_refusal(new.class_id, new.org_id);
        if v_refusal is not null then
            raise exception '%', v_refusal using errcode = 'CMD03';
        end if;
        if new.org_id is not null
           and not exists (select 1 from party.organization_info o where o.id = new.org_id and o.active) then
            raise exception 'unknown or inactive organization' using errcode = 'CMD01';
        end if;
    end if;
    if tg_op = 'INSERT' or new.item_values <> old.item_values then
        v_problem := catalog.template_problem(new.class_id, new.item_values);
        if v_problem is not null then
            raise exception 'the values of the template do not fit: %', v_problem using errcode = 'CMD01';
        end if;
    end if;
    new.updated_at := now();
    new.updated_by := v_actor;
    return new;
end $$;

create trigger ci_template_0_rules before insert or update or delete on catalog.ci_template
    for each row execute function catalog.trg_ci_template_rules();

-- A version of a template for each write, with the change set of the transaction. Written as the caller (no SECURITY
-- DEFINER): the insert policy of the history lets a scoped caller write a version only from inside a trigger, in their
-- own change set.
create function catalog.trg_ci_template_history() returns trigger
language plpgsql as $$
declare
    r catalog.ci_template;
begin
    if tg_op = 'DELETE' then
        r := old;
    else
        r := new;
    end if;
    insert into catalog.ci_template_history (change_set_id, template_id, code, op, org_id, snapshot)
    values (cmdb.current_change_set(), r.id, r.code, left(tg_op, 1), r.org_id,
            jsonb_build_object('name', r.name, 'description', r.description,
                               'class', (select k.code from cmdb.ci_class k where k.id = r.class_id),
                               'org_id', r.org_id, 'values', r.item_values, 'row_version', r.row_version,
                               'updated_by', r.updated_by));
    return null;
end $$;

create trigger ci_template_history after insert or update or delete on catalog.ci_template
    for each row execute function catalog.trg_ci_template_history();

-- 3. Policies and grants ---------------------------------------------------------------------------------------------

-- Each `(select ...)` is computed once per statement. The trigger refuses a write the caller may not make with a plain
-- message (CMD03) before the policies are checked; the policies keep a scoped caller inside their organizations.
alter table catalog.ci_template enable row level security;
create policy ci_template_read on catalog.ci_template for select to cairn_scoped
    using (org_id is null or org_id = any ((select rights.read_orgs())::uuid[]));
create policy ci_template_add on catalog.ci_template for insert to cairn_scoped
    with check (org_id = any ((select rights.write_orgs())::uuid[]));
create policy ci_template_change on catalog.ci_template for update to cairn_scoped
    using (org_id is null or org_id = any ((select rights.read_orgs())::uuid[]))
    with check (org_id = any ((select rights.write_orgs())::uuid[]));
create policy ci_template_remove on catalog.ci_template for delete to cairn_scoped
    using (org_id is null or org_id = any ((select rights.read_orgs())::uuid[]));

alter table catalog.ci_template_history enable row level security;
create policy ci_template_history_read on catalog.ci_template_history for select to cairn_scoped
    using (org_id is null or org_id = any ((select rights.read_orgs())::uuid[]));
-- A version only from inside a trigger (trg_ci_template_history), in the change set of this transaction: a plain
-- `insert into catalog.ci_template_history` of a scoped caller is refused (as catalog.history).
create policy ci_template_history_add on catalog.ci_template_history for insert to cairn_scoped
    with check (pg_trigger_depth() > 0 and change_set_id = (select cmdb.current_change_set()));

grant select, insert, update, delete on catalog.ci_template to cairn_scoped;
grant select, insert on catalog.ci_template_history to cairn_scoped;
grant usage on sequence catalog.ci_template_id_seq, catalog.ci_template_history_id_seq to cairn_scoped;

-- 4. What the API calls ----------------------------------------------------------------------------------------------

-- The product model that the key p_key of the values of a template names, as an item gives it (cmdb.product_model_ref);
-- null when there is none, or the value is not an id.
create function catalog.template_model(p_values jsonb, p_key text) returns jsonb
language sql stable as $$
    select cmdb.product_model_ref(case when p_values ->> p_key ~* '^[0-9a-f]{8}-([0-9a-f]{4}-){3}[0-9a-f]{12}$'
                                       then (p_values ->> p_key)::uuid end)
$$;

-- One template as the API gives it, for the caller of this transaction: the class, the organization (its name is null
-- when the caller may not read it), the values, the product models of the values, whether the caller may change it,
-- and what needs a fix.
create function catalog.template_json(t catalog.ci_template) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'code', t.code, 'name', t.name, 'description', t.description, 'class', k.code, 'class_label', k.label,
        'organization', case when t.org_id is null then null
                             else jsonb_build_object('id', t.org_id, 'name', party.organization_name(t.org_id)) end,
        'values', t.item_values,
        'product_model', catalog.template_model(t.item_values, 'product_model_id'),
        'os_model', catalog.template_model(t.item_values, 'os_model_id'),
        'may_change', catalog.template_refusal(t.class_id, t.org_id) is null,
        'problem', p.problem, 'needs_fix', p.problem is not null,
        'row_version', t.row_version, 'created_at', t.created_at, 'updated_at', t.updated_at,
        'updated_by', t.updated_by)
    from cmdb.ci_class k, lateral (select catalog.template_problem(t.class_id, t.item_values) as problem) p
    where k.id = t.class_id
$$;

-- The templates the caller sees (row level security filters a scoped caller), by class label then name; only those of
-- class p_class (a code) when given. One page of p_limit from p_offset, with the total.
create function catalog.templates_json(p_class text, p_limit int, p_offset int) returns jsonb
language sql stable as $$
    with seen as (
        select t, k.label
        from catalog.ci_template t
        join cmdb.ci_class k on k.id = t.class_id
        where p_class is null or k.code = p_class),
    page as (
        select s.t from seen s
        order by lower(s.label), lower((s.t).name), (s.t).code
        limit p_limit offset p_offset)
    select jsonb_build_object(
        'total', (select count(*) from seen), 'limit', p_limit, 'offset', p_offset,
        'items', coalesce((select jsonb_agg(catalog.template_json(p.t)) from page p), '[]'::jsonb))
$$;

-- The template with this code, if the caller sees it; else null.
create function catalog.template_get(p_code text) returns jsonb
language sql stable as $$
    select catalog.template_json(t) from catalog.ci_template t where t.code = p_code
$$;

-- The base of the code of a template: its name in lower case, without accents, words joined by `-` (60 characters at
-- most); `template` when nothing is left. As reporting.code_base for saved searches.
create function catalog.template_code_base(p_name text) returns text
language sql immutable as $$
    select coalesce(nullif(btrim(left(btrim(regexp_replace(
               regexp_replace(normalize(lower(p_name), NFKD), '[̀-ͯ]', '', 'g'),
               '[^a-z0-9]+', '-', 'g'), '-'), 60), '-'), ''), 'template')
$$;

-- Save a template of class p_class (a code; CMD01 when unknown) for the organization p_org (null: for every
-- organization). The code is the base of its name, then `-2`, `-3`... while it is taken (also by a template the caller
-- does not see: the unique index sees every code). The trigger checks the rights and the values.
create function catalog.save_template(p_name text, p_description text, p_class text, p_org uuid, p_values jsonb)
returns jsonb language plpgsql as $$
declare
    v_class smallint := (select k.id from cmdb.ci_class k where k.code = p_class);
    v_base text := catalog.template_code_base(p_name);
    v_code text;
    t catalog.ci_template;
begin
    if v_class is null then
        raise exception 'unknown class: %', p_class using errcode = 'CMD01';
    end if;
    for n in 1..100 loop
        v_code := case when n = 1 then v_base else v_base || '-' || n end;
        begin
            insert into catalog.ci_template (code, name, description, class_id, org_id, item_values, updated_by)
            values (v_code, p_name, p_description, v_class, p_org, coalesce(p_values, '{}'::jsonb), '')
            returning * into t;
            return catalog.template_json(t);
        exception when unique_violation then
            null;  -- the code is taken: try the next one
        end;
    end loop;
    raise exception 'too many templates have this name: choose another name' using errcode = 'CMD01';
end $$;

-- Change a template: p_changes holds the keys to change (name, description, organization_id, values; the values are
-- replaced as a whole). Null when the caller does not see it; `{"stale": true}` when p_row_version is given and the
-- template changed since (checked again in the update, so two changes from one version cannot both pass); CMD03 when
-- the caller may not change it (the trigger).
create function catalog.update_template(p_code text, p_changes jsonb, p_row_version int) returns jsonb
language plpgsql as $$
declare
    t catalog.ci_template;
begin
    select * into t from catalog.ci_template c where c.code = p_code;
    if t.id is null then
        return null;
    end if;
    update catalog.ci_template c
    set name = case when p_changes ? 'name' then p_changes ->> 'name' else c.name end,
        description = case when p_changes ? 'description' then p_changes ->> 'description' else c.description end,
        org_id = case when p_changes ? 'organization_id' then (p_changes ->> 'organization_id')::uuid else c.org_id end,
        item_values = case when p_changes ? 'values' then p_changes -> 'values' else c.item_values end
    where c.id = t.id and (p_row_version is null or c.row_version = p_row_version)
    returning * into t;
    if not found then
        return jsonb_build_object('stale', true);
    end if;
    return catalog.template_json(t);
end $$;

-- Delete a template (its versions stay). Null when the caller does not see it; CMD03 when they may not delete it.
create function catalog.delete_template(p_code text) returns boolean
language plpgsql as $$
begin
    delete from catalog.ci_template c where c.code = p_code;
    if not found then
        return null;
    end if;
    return true;
end $$;
