-- Reconciliation, step 3: claims, winner rules and the manual lock (roadmap 4.2, part 1, ADR 0030), in the schema
-- `recon`.
--
-- - `recon.ci_attr_claim`: what each source says about each field of each item (name, lifecycle, organization,
--   criticality, product_model, os_model, or `attr:<code>`). One row per item, field and source. The winner is not
--   stored: `recon.claim_ranked` computes it from the claims and the rules, so it can always be explained.
-- - `recon.rel_claim`: the relationships a source claims (written by the apply step, step 4).
-- - `recon.recon_rule`: "which source wins" rules: a priority for a source on a field (or `*`) of a class and its
--   subclasses. Without a rule, the priority of the source holds (manual 0, files 50, others 100). Lower wins; then
--   the newest claim; then the source code, so the answer is always the same.
-- - Edits by hand are claims of the source `manual`. Two statement triggers on cmdb.ci (they run as the caller) give
--   each field that a person changes (change set origin ui, api or csv) a claim of `manual`, with the actor. A sync
--   (origin sync) or a job writes no such claim. `manual` wins by default: this is the lock. When another source that
--   claims the field ranks above `manual` (a rule), the edit is refused (CMD01, 422).
-- - Unlock: `recon.unlock_claim` removes a manual claim and writes the next winner to the item in the same statement,
--   as the caller (class right `update`, write scope).
-- - Items written before this migration: a field whose last change in cmdb.ci_history came from a person (origin ui,
--   api, csv; or no origin, before migration 0010, unless the actor is Cairn) gets a manual claim (owner question 3).
--   Other fields have no claim.
-- - The CSV import marks a row that changes a field a source manages as an error of the row, in the dry run too
--   (recon.import_cis_managed, called by cmdb.import_cis). Replaces cmdb.import_cis of migration 0031.
--
-- Who reads what (ADR 0017): a claim is read with its item (row level security of cmdb.ci). The actor, the value and
-- the time of a claim written while the item belonged to an organization the caller may not read are not shown (as
-- the versions of the history). Rules hold no data of an organization: every role reads them; administrators change
-- them. No function here is SECURITY DEFINER.
--
-- Undo: drop the triggers ci_9_claims_insert and ci_9_claims_update on cmdb.ci; drop the view claim_ranked, the
-- tables ci_attr_claim, rel_claim and recon_rule, the index source_record_ci and the functions of this file; put back
-- the checks of config_history of migration 0033 (after deleting its rows of kind `recon_rules`); create
-- cmdb.import_cis of migration 0031 again. The claims and rules are lost; the items do not change.

set local search_path = recon, public;

-- 1. Claims ----------------------------------------------------------------------------------------------------------

create table ci_attr_claim (
    ci_id         uuid not null references cmdb.ci on delete cascade,  -- ADR 0003 allows this foreign key
    attr          text not null
                  check (attr ~ '^(name|lifecycle|organization|criticality|product_model|os_model|attr:[a-z][a-z0-9_]*)$'),
    source_id     smallint not null references source,
    value         jsonb not null,  -- as the item stores it; JSON null: the field is empty
    observed_at   timestamptz not null default now(),
    run_id        bigint references run,
    actor         text,            -- for `manual`: who made the edit
    org_id        uuid,            -- the owner of the item when the claim was written (who may read its details)
    change_set_id bigint,          -- a cmdb.change_set_info; no foreign key across modules (ADR 0003)
    primary key (ci_id, attr, source_id)
);
comment on table ci_attr_claim is 'What each source says about each field of each item (ADR 0030); the winner is computed';
comment on column ci_attr_claim.attr is
    '`name`, `lifecycle`, `organization`, `criticality`, `product_model`, `os_model`, or `attr:<code>`';
comment on column ci_attr_claim.org_id is
    'The owner organization of the item when the claim was written: its value and actor are shown only to its readers';
create index ci_attr_claim_source on ci_attr_claim (source_id, ci_id);

-- The relationships a source claims. A relationship that a sync made is removed when no source claims it any more; a
-- relationship a person made is never removed by a sync (step 4).
create table rel_claim (
    rel_id        uuid not null,  -- a cmdb.ci_rel; no foreign key: ADR 0003 allows only cmdb.ci
    source_id     smallint not null references source,
    last_seen_run bigint references run,
    observed_at   timestamptz not null default now(),
    primary key (rel_id, source_id)
);
comment on table rel_claim is 'The relationships each source says exist (ADR 0030, written by the apply step)';

-- The explain panel lists the records linked to an item.
create index source_record_ci on source_record (ci_id) where ci_id is not null;

-- 2. "Which source wins" rules ---------------------------------------------------------------------------------------

create table recon_rule (
    id         int generated always as identity primary key,
    class_code text not null check (class_code ~ '^[a-z][a-z0-9_]*$'),
    attr       text not null
               check (attr ~ '^(\*|name|lifecycle|organization|criticality|product_model|os_model|attr:[a-z][a-z0-9_]*)$'),
    source_id  smallint not null references source,
    priority   int not null check (priority between 0 and 1000),
    unique (class_code, attr, source_id)
);
comment on table recon_rule is
    'Which source wins (ADR 0030): the priority of a source for a field (or `*`) of a class and its subclasses; lower wins';

-- Only administrators change the rules; the class, the attribute and the source must exist.
create function trg_recon_rule_rules()
returns trigger language plpgsql set search_path = recon, public as $$
begin
    perform check_admin();
    if not exists (select 1 from cmdb.ci_class k where k.code = new.class_code) then
        raise exception 'unknown class "%"', new.class_code using errcode = 'CMD01';
    end if;
    if new.attr like 'attr:%' and not exists (
        select 1
        from cmdb.ci_class k
        join cmdb.ci_class d on d.path <@ k.path
        join cmdb.class_attr_effective a on a.class_id = d.id
        where k.code = new.class_code and a.code = substr(new.attr, 6)) then
        raise exception 'class % and its subclasses have no attribute "%"', new.class_code, substr(new.attr, 6)
            using errcode = 'CMD01';
    end if;
    return new;
end $$;
create trigger recon_rule_0_rules before insert or update on recon_rule
    for each row execute function trg_recon_rule_rules();

-- The history of the sources keeps the changes of these rules too; they belong to no source.
alter table config_history drop constraint config_history_kind_check;
alter table config_history add constraint config_history_kind_check
    check (kind in ('source', 'config', 'mapping', 'owner_rules', 'ident_rules', 'recon_rules'));
alter table config_history drop constraint config_history_source_check;
alter table config_history add constraint config_history_source_check
    check ((source_id is null) = (kind in ('ident_rules', 'recon_rules')));

-- 3. Fields of an item -----------------------------------------------------------------------------------------------

-- The value of field p_field of an item, from the item as JSON (to_jsonb of a cmdb.ci row). JSON null when empty.
create function field_value(p_item jsonb, p_field text)
returns jsonb language sql immutable set search_path = recon, public as $$
    select coalesce(case p_field
                        when 'name' then p_item -> 'name'
                        when 'lifecycle' then p_item -> 'lifecycle'
                        when 'organization' then p_item -> 'org_id'
                        when 'criticality' then p_item -> 'criticality'
                        when 'product_model' then p_item -> 'product_model_id'
                        when 'os_model' then p_item -> 'os_model_id'
                        else p_item -> 'attrs' -> substr(p_field, 6) end, 'null'::jsonb)
$$;

-- The fields of an item that a write changed, with their new value (JSON null: emptied). p_old and p_new are the item
-- before and after, as JSON. A new item (p_old null): the fields that have a value.
create function changed_fields(p_old jsonb, p_new jsonb)
returns table (field text, value jsonb) language sql immutable set search_path = recon, public as $$
    select f.field, field_value(p_new, f.field)
    from unnest(array['name', 'lifecycle', 'organization', 'criticality', 'product_model', 'os_model']) f(field)
    where field_value(p_new, f.field) <> case when p_old is null then 'null'::jsonb
                                              else field_value(p_old, f.field) end
    union all
    select 'attr:' || k.key, coalesce(p_new -> 'attrs' -> k.key, 'null'::jsonb)
    from (select jsonb_object_keys(coalesce(p_new -> 'attrs', '{}')) as key
          union
          select jsonb_object_keys(coalesce(p_old -> 'attrs', '{}'))) k
    where (p_old is null or (p_new -> 'attrs') is distinct from (p_old -> 'attrs'))
      and coalesce(p_new -> 'attrs' -> k.key, 'null'::jsonb)
          <> coalesce(p_old -> 'attrs' -> k.key, 'null'::jsonb)
$$;

-- A field as people read it: the label of the attribute for `attr:<code>`.
create function field_label(p_class smallint, p_field text)
returns text language sql stable set search_path = recon, public as $$
    select case p_field
               when 'name' then 'Name'
               when 'lifecycle' then 'Lifecycle'
               when 'organization' then 'Owner organization'
               when 'criticality' then 'Criticality'
               when 'product_model' then 'Product model'
               when 'os_model' then 'Operating system'
               else coalesce((select a.label from cmdb.class_attr_effective a
                              where a.class_id = p_class and a.code = substr(p_field, 6) limit 1),
                             substr(p_field, 6)) end
$$;

-- 4. The winner --------------------------------------------------------------------------------------------------------

-- The priority of source p_source for field p_field of an item of class p_class: the rule on the nearest class for that
-- field; else the rule on the nearest class for `*`; else the priority of the source. With the rule that gave it
-- (null for the source's own priority). One row: `rows 1` keeps the estimates of the callers small (a large estimate
-- turned on JIT compilation for the explain panel, 0.7 s instead of 5 ms).
create function claim_priority(p_class smallint, p_field text, p_source smallint)
returns table (priority int, rule_class text, rule_attr text)
language sql stable rows 1 set search_path = recon, public as $$
    select x.priority, x.class_code, x.attr
    from (select r.priority, r.class_code, r.attr, case when r.attr = '*' then 1 else 0 end as kind,
                 nlevel(k.path) as depth
          from recon_rule r
          join cmdb.ci_class k on k.code = r.class_code
          join cmdb.ci_class c on c.id = p_class and k.path @> c.path
          where r.source_id = p_source and r.attr in (p_field, '*')
          union all
          select s.priority, null, null, 2, 0 from source s where s.id = p_source) x
    order by x.kind, x.depth desc
    limit 1
$$;

-- Every claim with its priority and its place among the claims of its item and field: place 1 is the winner. Lowest
-- priority first, then the newest claim, then the source code: the same claims always give the same winner. Read as
-- the caller: only claims of items the caller may read.
create view claim_ranked with (security_invoker = true) as
select x.ci_id, x.attr, x.source_id, s.code as source_code, s.label as source_label, s.kind as source_kind, x.value,
       x.observed_at, x.run_id, x.actor, x.org_id, x.change_set_id, p.priority, p.rule_class, p.rule_attr,
       row_number() over (partition by x.ci_id, x.attr order by p.priority, x.observed_at desc, s.code) as place
from ci_attr_claim x
join source s on s.id = x.source_id
join cmdb.ci c on c.id = x.ci_id
cross join lateral claim_priority(c.class_id, x.attr, x.source_id) p;
comment on view claim_ranked is 'Claims with their priority and place; place 1 wins (ADR 0030)';

-- 5. Edits by hand are manual claims -----------------------------------------------------------------------------------

-- The origin and actor of the change set of this transaction, when a person wrote it (origin ui, api or csv); no row
-- otherwise (a sync, a job, no change set).
create function person_change()
returns table (actor text, change_set_id bigint)
language sql stable set search_path = recon, public as $$
    select c.actor, c.id
    from cmdb.change_set_info c
    where c.id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint
      and c.origin in ('ui', 'api', 'csv')
$$;

-- After an insert into cmdb.ci (one call per statement, with the new rows): when a person wrote it, each field of a new
-- item that has a value gets a claim of the source `manual`, with the actor.
create function trg_ci_claims_insert()
returns trigger language plpgsql set search_path = recon, public as $$
declare
    who record;
begin
    select * into who from person_change();
    if not found then
        return null;
    end if;
    insert into ci_attr_claim (ci_id, attr, source_id, value, observed_at, actor, org_id, change_set_id)
    select n.id, f.field, m.id, f.value, now(), who.actor, n.org_id, who.change_set_id
    from new_rows n
    cross join lateral changed_fields(null, to_jsonb(n)) f
    cross join (select s.id from source s where s.kind = 'manual') m
    on conflict (ci_id, attr, source_id) do update
    set value = excluded.value, observed_at = excluded.observed_at, actor = excluded.actor, org_id = excluded.org_id,
        change_set_id = excluded.change_set_id, run_id = null;
    return null;
end $$;

-- After an update of cmdb.ci (one call per statement, with the rows before and after): when a person wrote it, each
-- field that changed gets a claim of the source `manual` with its new value and the actor; no other field does. An
-- update that changes no field (a heartbeat, a soft delete) writes nothing. A field that another source claims and
-- that ranks above `manual` for it is refused (CMD01): the item would show a value that is not the winner. The
-- field that recon.unlock_claim writes (the setting `recon.winner_write`, "<item> <field>") is the winner of the
-- claims: it gets no manual claim.
create function trg_ci_claims_update()
returns trigger language plpgsql set search_path = recon, public as $$
declare
    who record;
    skip text := coalesce(current_setting('recon.winner_write', true), '');
    blocked record;
begin
    select * into who from person_change();
    if not found then
        return null;
    end if;
    -- A field another source manages (it ranks above manual): refused.
    select f.field, n.class_id, s.label into blocked
    from new_rows n
    join old_rows o on o.id = n.id
    cross join lateral changed_fields(to_jsonb(o), to_jsonb(n)) f
    join ci_attr_claim x on x.ci_id = n.id and x.attr = f.field
    join source s on s.id = x.source_id and s.kind <> 'manual'
    cross join (select s2.id from source s2 where s2.kind = 'manual') m
    where n.id::text || ' ' || f.field <> skip
      and (select p.priority from claim_priority(n.class_id, f.field, x.source_id) p)
          < (select p.priority from claim_priority(n.class_id, f.field, m.id) p)
    limit 1;
    if found then
        raise exception 'the field "%" is managed by the source %: it cannot be changed by hand',
            field_label(blocked.class_id, blocked.field), blocked.label using errcode = 'CMD01';
    end if;
    insert into ci_attr_claim (ci_id, attr, source_id, value, observed_at, actor, org_id, change_set_id)
    select n.id, f.field, m.id, f.value, now(), who.actor, n.org_id, who.change_set_id
    from new_rows n
    join old_rows o on o.id = n.id
    cross join lateral changed_fields(to_jsonb(o), to_jsonb(n)) f
    cross join (select s.id from source s where s.kind = 'manual') m
    where n.id::text || ' ' || f.field <> skip
    on conflict (ci_id, attr, source_id) do update
    set value = excluded.value, observed_at = excluded.observed_at, actor = excluded.actor, org_id = excluded.org_id,
        change_set_id = excluded.change_set_id, run_id = null;
    return null;
end $$;

-- Named after every other trigger of cmdb.ci; statement triggers run after the row triggers anyway.
create trigger ci_9_claims_insert after insert on cmdb.ci
    referencing new table as new_rows
    for each statement execute function trg_ci_claims_insert();
create trigger ci_9_claims_update after update on cmdb.ci
    referencing old table as old_rows new table as new_rows
    for each statement execute function trg_ci_claims_update();

-- The CSV import: a row that would change a field a source manages is an error of the row, with its line, in the dry
-- run too; without this the dry run passes and the apply fails as a whole on trg_ci_claims_update. The same rule as
-- that trigger: a claim of another source on that field of that item ranks before `manual`. Reads the temporary
-- table imp of cmdb.import_cis (rows with the action `update`; a new item has no claim). One set-based statement.
create function import_cis_managed()
returns void language plpgsql set search_path = recon, public as $$
begin
    update imp i set action = 'error', messages = i.messages || e.refused
    from (select x.line,
                 array_agg(format('the field "%s" is managed by the source %s: it cannot be changed by hand',
                                  field_label(c.class_id, f.field), s.label) order by f.field, s.code) as refused
          from imp x
          join cmdb.ci c on c.id = x.ci_id
          cross join lateral changed_fields(
              to_jsonb(c),
              to_jsonb(c) || jsonb_build_object(
                  'attrs', c.attrs || x.attrs, 'lifecycle', coalesce(x.lifecycle, c.lifecycle),
                  'org_id', coalesce(x.org_id, c.org_id), 'criticality', coalesce(x.criticality, c.criticality),
                  'product_model_id', coalesce(x.model_id, c.product_model_id),
                  'os_model_id', coalesce(x.os_id, c.os_model_id))) f
          join ci_attr_claim a on a.ci_id = c.id and a.attr = f.field
          join source s on s.id = a.source_id and s.kind <> 'manual'
          cross join (select s2.id from source s2 where s2.kind = 'manual') m
          where x.action = 'update'
            and (select p.priority from claim_priority(c.class_id, f.field, a.source_id) p)
                < (select p.priority from claim_priority(c.class_id, f.field, m.id) p)
          group by x.line) e
    where e.line = i.line;
end $$;

-- Replaces cmdb.import_cis of migration 0031: a row that changes a field a source manages is an error of the row
-- (recon.import_cis_managed). Otherwise the same.
create or replace function cmdb.import_cis(p_rows jsonb, p_apply boolean, p_decimal_comma boolean)
returns jsonb language plpgsql set search_path = cmdb, public as $$
declare
    failed boolean;
    grants uuid[];
begin
    create temp table imp (
        line int primary key, class_code text, class_id smallint, name text, lifecycle text, cells jsonb,
        attrs jsonb not null default '{}', ci_id uuid, old_attrs jsonb, old_lifecycle text, action text,
        messages text[] not null default '{}', org_text text, org_id uuid, old_org_id uuid, criticality text,
        old_criticality text, model_text text, model_id uuid, old_model_id uuid, os_text text, os_id uuid,
        old_os_id uuid, idents jsonb not null default '{}', new_idents jsonb not null default '[]'
    ) on commit drop;

    insert into imp (line, class_code, class_id, name, lifecycle, cells, org_text, criticality, model_text, os_text,
                     idents, messages)
    select (r ->> 'line')::int, btrim(r ->> 'class'), k.id, btrim(r ->> 'name'), nullif(btrim(r ->> 'lifecycle'), ''),
           coalesce(r -> 'attrs', '{}'), nullif(btrim(r ->> 'organization'), ''),
           nullif(lower(btrim(r ->> 'criticality')), ''),
           nullif(btrim(r ->> 'product_model'), ''), nullif(btrim(r ->> 'os'), ''),
           case when jsonb_typeof(r -> 'identifiers') = 'object' then r -> 'identifiers' else '{}' end,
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
           || case when nullif(btrim(r ->> 'criticality'), '') is not null
                        and criticality_rank(lower(btrim(r ->> 'criticality'))) is null
                   then array[format('criticality: "%s" is not one of: critical, high, medium, low',
                                     btrim(r ->> 'criticality'))] else '{}' end
    from jsonb_array_elements(p_rows) r
    left join ci_class k on k.code = btrim(r ->> 'class');
    analyze imp;  -- temp tables are never analyzed on their own: give the planner row counts

    perform import_cis_organization();
    perform import_cis_check(p_decimal_comma);
    if exists (select 1 from imp where model_text is not null or os_text is not null) then
        perform import_cis_models();
    end if;
    update imp i set old_org_id = c.org_id, old_criticality = c.criticality, old_model_id = c.product_model_id,
                     old_os_id = c.os_model_id
    from ci c where c.id = i.ci_id;

    -- A new item without an organization, for a caller with a scope: their only write grant.
    if not rights.scope_all() then
        grants := rights.caller_write_grants();
        if cardinality(grants) = 1 then
            update imp set org_id = grants[1] where ci_id is null and org_id is null and org_text is null;
        end if;
    end if;

    if exists (select 1 from imp where idents <> '{}'::jsonb) then
        perform import_cis_identifiers();
    end if;
    if exists (select 1 from uniqueness_rule) then
        perform import_cis_unique();
    end if;
    if exists (select 1 from metamodel.lifecycle_transition) then
        perform import_cis_transitions();
    end if;

    update imp set action = case
        when cardinality(messages) > 0 then 'error'
        when ci_id is null then 'create'
        when old_attrs || attrs <> old_attrs or coalesce(lifecycle, old_lifecycle) <> old_lifecycle
             or coalesce(org_id, old_org_id) <> old_org_id
             or coalesce(criticality, old_criticality) is distinct from old_criticality
             or coalesce(model_id, old_model_id) is distinct from old_model_id
             or coalesce(os_id, old_os_id) is distinct from old_os_id
             or new_idents <> '[]'::jsonb then 'update'
        else 'unchanged' end;

    -- Rights, once per class (few classes, many rows): importing the class, then creating or changing its items.
    update imp i set action = 'error',
        messages = i.messages || format('your roles do not allow %s items of class %s',
                                        case when not k.may_import then 'importing'
                                             when i.action = 'create' then 'creating' else 'changing' end, k.label)
    from (select id, label, rights.may(id, 'import') as may_import, rights.may(id, 'create') as may_create,
                 rights.may(id, 'update') as may_update
          from ci_class where id in (select class_id from imp)) k
    where i.class_id = k.id
      and (not k.may_import
           or (i.action = 'create' and not k.may_create)
           or (i.action = 'update' and not k.may_update));

    -- Write scope (ADR 0017): the organization of the item, old and new.
    if not rights.scope_all() then
        update imp set action = 'error', messages = messages || case
            when action = 'create' and org_id is null and cardinality(grants) = 0
                then 'you have no write access to any organization'
            when action = 'create' and org_id is null
                then 'you have write access to several organizations: choose the organization of the new item '
                     '(column organization)'
            when action = 'update' and not rights.may_write_org(old_org_id)
                then 'you have no write access to the organization of this item'
            else format('you have no write access to organization "%s"', org_text) end
        where (action = 'create' and (org_id is null or not rights.may_write_org(org_id)))
           or (action = 'update' and (not rights.may_write_org(old_org_id)
                                      or (org_id is not null and not rights.may_write_org(org_id))));
    end if;

    -- A field a source manages (migration 0034): an error of the row, as the trigger would refuse the apply.
    if exists (select 1 from imp where action = 'update') then
        perform recon.import_cis_managed();
    end if;

    failed := exists (select 1 from imp where action = 'error');
    if p_apply and not failed then
        -- Fresh row counts: with the counts of the first analyze (no action yet) the planner expects one new item
        -- and matches the new items to their rows with a nested loop, which grows with the square of the rows.
        analyze imp;
        with made as (
            insert into ci (class_id, name, lifecycle, attrs, org_id, criticality, product_model_id, os_model_id)
            select class_id, name, coalesce(lifecycle, 'planned'), attrs, org_id, criticality, model_id, os_id
            from imp
            where action = 'create'
            order by line
            returning id, class_id, name)
        update imp i set ci_id = m.id from made m
        where i.action = 'create' and i.class_id = m.class_id and i.name = m.name;

        update ci c set attrs = c.attrs || i.attrs, lifecycle = coalesce(i.lifecycle, c.lifecycle),
                        org_id = coalesce(i.org_id, c.org_id), criticality = coalesce(i.criticality, c.criticality),
                        product_model_id = coalesce(i.model_id, c.product_model_id),
                        os_model_id = coalesce(i.os_id, c.os_model_id)
        from imp i where i.action = 'update' and c.id = i.ci_id;

        insert into ci_identifier (ci_id, kind, value, source)
        select i.ci_id, n ->> 'kind', n ->> 'value', 'csv'
        from imp i cross join lateral jsonb_array_elements(i.new_idents) n
        where i.action in ('create', 'update')
        order by i.line, n ->> 'kind';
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

-- 6. Items written before this migration -----------------------------------------------------------------------------

-- A manual claim for each field of an item whose last change in cmdb.ci_history came from a person (change set origin
-- ui, api or csv), with the actor and the time of that change (owner question 3). A change set without an origin
-- (written before migration 0010, which added it) counts as made by a person too, unless its actor is Cairn itself
-- (`cairn`, or a name that starts with `cairn-` such as `cairn-migrate`). A field that was empty when the item
-- was created and never changed gets none; other fields have no claim: the first source that claims them wins. A claim
-- that exists stays. Run once by this migration, as the owner. Returns how many claims it wrote.
create function backfill_manual_claims()
returns bigint language sql set search_path = recon, public as $$
    with last_change as (
        select distinct on (h.ci_id, k.field) h.ci_id, k.field, h.op, h.change_set_id, h.valid_from, h.org_id
        from cmdb.ci_history h
        cross join lateral (
            select case d.key when 'org_id' then 'organization' when 'product_model_id' then 'product_model'
                              when 'os_model_id' then 'os_model'
                              else case when d.key like 'attrs.%' then 'attr:' || substr(d.key, 7) else d.key end
                   end as field
            from jsonb_object_keys(h.diff) d(key)
            where d.key in ('name', 'lifecycle', 'org_id', 'criticality', 'product_model_id', 'os_model_id')
               or d.key like 'attrs.%') k
        where k.field ~ '^(name|lifecycle|organization|criticality|product_model|os_model|attr:[a-z][a-z0-9_]*)$'
        order by h.ci_id, k.field, h.row_version desc),
    claimed as (
        insert into ci_attr_claim (ci_id, attr, source_id, value, observed_at, actor, org_id, change_set_id)
        select c.id, l.field, m.id, field_value(to_jsonb(c), l.field), l.valid_from, cs.actor,
               coalesce(l.org_id, c.org_id), l.change_set_id
        from last_change l
        join cmdb.ci c on c.id = l.ci_id
        join cmdb.change_set_info cs on cs.id = l.change_set_id
                                    and (cs.origin in ('ui', 'api', 'csv')
                                         or (cs.origin is null and cs.actor <> 'cairn' and cs.actor not like 'cairn-%'))
        cross join (select s.id from source s where s.kind = 'manual') m
        where l.op <> 'I' or field_value(to_jsonb(c), l.field) <> 'null'::jsonb
        on conflict (ci_id, attr, source_id) do nothing
        returning 1)
    select count(*) from claimed
$$;

select backfill_manual_claims();

-- 7. Reading claims: the explain panel -------------------------------------------------------------------------------

-- May the caller read the details (value, actor, time) of a claim written while the item belonged to p_org? Always,
-- unless reading is by organization (migration 0016) and p_org is not readable: as the versions of the history.
create function claim_shown(p_org uuid)
returns boolean language sql stable set search_path = recon, public as $$
    select p_org is null or not rights.read_isolated() or rights.may_read_org(p_org)
$$;

-- A claim of claim_ranked as JSON, against the winner w of its field: why it lost, in plain words.
create function claim_json(x claim_ranked, w claim_ranked)
returns jsonb language sql stable set search_path = recon, public as $$
    select jsonb_build_object(
        'source', x.source_code, 'source_label', x.source_label, 'kind', x.source_kind,
        'value', case when claim_shown(x.org_id) then x.value end,
        'observed_at', case when claim_shown(x.org_id) then x.observed_at end,
        'actor', case when claim_shown(x.org_id) then x.actor end,
        'run_id', case when claim_shown(x.org_id) then x.run_id end, 'hidden', not claim_shown(x.org_id),
        'priority', x.priority,
        'rule', case when x.rule_class is not null then jsonb_build_object(
                    'class_code', x.rule_class, 'attr', x.rule_attr,
                    'class_label', (select k.label from cmdb.ci_class k where k.code = x.rule_class)) end,
        'wins', x.place = 1,
        'why', case
            when x.place = 1 then null
            when x.priority > w.priority then
                format('priority %s against %s', x.priority, w.priority)
                || coalesce(' (rule on class ' || (select k.label from cmdb.ci_class k
                                                   where k.code = coalesce(w.rule_class, x.rule_class)) || ')', '')
            when x.observed_at < w.observed_at then format('same priority (%s), an older claim', x.priority)
            else format('same priority (%s) and time: the source code comes later', x.priority) end)
$$;

-- What the sources say about item p_ci, as the caller sees it (the explain panel): for each field, the value of the
-- item, the winning claim, the other claims and why they lost, and who set it by hand; the records of the sources
-- linked to the item that the caller may read (row level security of recon.source_record), with their payload. Null
-- when the caller may not read the item, or it does not exist.
create function ci_sources_json(p_ci uuid)
returns jsonb language sql stable set search_path = recon, public as $$
    with item as (
        select c.id, c.class_id, c.org_id, c.name, to_jsonb(c) as j from cmdb.ci c where c.id = p_ci),
    claims as (
        select r from claim_ranked r where r.ci_id = p_ci),
    fields as (
        select f.field
        from item i
        cross join lateral (
            select x.field from unnest(array['name', 'lifecycle', 'organization', 'criticality', 'product_model',
                                             'os_model']) x(field)
            union
            select 'attr:' || k from jsonb_object_keys(i.j -> 'attrs') k
            union
            select (c.r).attr from claims c) f),
    per_field as (
        select f.field, field_value(i.j, f.field) as value,
               (select c.r from claims c where (c.r).attr = f.field and (c.r).place = 1) as w
        from fields f cross join item i)
    select jsonb_build_object(
        'ci_id', i.id, 'name', i.name,
        'may_unlock', rights.may(i.class_id, 'update') and rights.may_write_org(i.org_id),
        'fields', coalesce((
            select jsonb_agg(jsonb_build_object(
                'field', p.field, 'label', field_label(i.class_id, p.field), 'value', p.value,
                'claimed', (p.w).ci_id is not null,
                'winner', case when (p.w).ci_id is not null then claim_json(p.w, p.w) end,
                'differs', (p.w).ci_id is not null and claim_shown((p.w).org_id) and (p.w).value <> p.value,
                'set_by_hand', (select jsonb_build_object(
                                    'actor', case when claim_shown((c.r).org_id) then (c.r).actor end,
                                    'at', case when claim_shown((c.r).org_id) then (c.r).observed_at end,
                                    'wins', (c.r).place = 1)
                                from claims c where (c.r).attr = p.field and (c.r).source_kind = 'manual'),
                'claims', (select coalesce(jsonb_agg(claim_json(c.r, p.w) order by (c.r).place), '[]')
                           from claims c where (c.r).attr = p.field))
                order by case p.field when 'name' then 1 when 'lifecycle' then 2 when 'organization' then 3
                                      when 'criticality' then 4 when 'product_model' then 5 when 'os_model' then 6
                                      else 7 end, p.field)
            from per_field p
            where p.value <> 'null'::jsonb or (p.w).ci_id is not null), '[]'),
        'records', coalesce((
            select jsonb_agg(jsonb_build_object(
                'id', x.id, 'source', s.code, 'source_label', s.label, 'record_type', x.record_type,
                'key', x.external_key, 'status', x.status, 'matched_by', x.matched_by,
                'first_seen_run', x.first_seen_run, 'last_seen_run', x.last_seen_run, 'last_seen_at', x.last_seen_at,
                'payload', x.payload)
                order by s.code, x.record_type, x.external_key)
            from source_record x join source s on s.id = x.source_id
            where x.ci_id = i.id), '[]'))
    from item i
$$;

-- 8. Unlock --------------------------------------------------------------------------------------------------------------

-- Remove the manual claim of field p_field of item p_ci, and write the next winner (if a source claims the field and
-- its value differs) to the item in the same statement, as the caller: the class right `update` and the write scope
-- apply (CMD03), and every trigger of cmdb.ci checks the new value (a lifecycle transition the rules refuse: CMD01; a
-- value the item cannot hold: CMD01 too).
-- When the next winner is a claim the caller may not read (written while the item belonged to an organization they
-- may not read, claim_shown), the unlock is refused (CMD03) and nothing changes.
-- Without another claim, the item keeps its value. Returns the explain panel of the item; null when the item does not
-- exist, the caller may not read it, or the field has no manual claim.
create function unlock_claim(p_ci uuid, p_field text)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    c record;
    w claim_ranked;
begin
    select i.id, i.class_id, i.org_id, to_jsonb(i) as j into c
    from cmdb.ci i where i.id = p_ci and i.deleted_at is null
    for update;
    if not found then
        return null;
    end if;
    if not rights.may(c.class_id, 'update') then
        raise exception 'your roles do not allow changing items of class %',
            (select k.label from cmdb.ci_class k where k.id = c.class_id) using errcode = 'CMD03';
    end if;
    if not rights.may_write_org(c.org_id) then
        raise exception 'you have no write access to the organization of this item' using errcode = 'CMD03';
    end if;
    delete from ci_attr_claim x
    using source s
    where x.ci_id = c.id and x.attr = p_field and s.id = x.source_id and s.kind = 'manual';
    if not found then
        return null;
    end if;
    select * into w from claim_ranked r where r.ci_id = c.id and r.attr = p_field and r.place = 1;
    -- The next winner was written while the item belonged to an organization the caller may not read: its value
    -- is not shown to them, so they may not write it either (skipping it would change the winner). Refused before
    -- any comparison with the item, so the answer says nothing about the hidden value.
    if found and not claim_shown(w.org_id) then
        raise exception 'the next value of this field comes from a claim you may not read: ask a person who may '
                        'read the former organization of this item to unlock it' using errcode = 'CMD03';
    end if;
    if found and w.value <> field_value(c.j, p_field) then
        perform set_config('recon.winner_write', c.id::text || ' ' || p_field, true);
        begin
            update cmdb.ci set
                name = case when p_field = 'name' then w.value #>> '{}' else name end,
                lifecycle = case when p_field = 'lifecycle' then w.value #>> '{}' else lifecycle end,
                org_id = case when p_field = 'organization' then (w.value #>> '{}')::uuid else org_id end,
                criticality = case when p_field = 'criticality' then w.value #>> '{}' else criticality end,
                product_model_id = case when p_field = 'product_model' then (w.value #>> '{}')::uuid
                                        else product_model_id end,
                os_model_id = case when p_field = 'os_model' then (w.value #>> '{}')::uuid else os_model_id end,
                attrs = case when p_field not like 'attr:%' then attrs
                             when w.value = 'null'::jsonb then attrs - substr(p_field, 6)
                             else attrs || jsonb_build_object(substr(p_field, 6), w.value) end
            where id = c.id;
        exception when check_violation or not_null_violation or invalid_text_representation then
            raise exception 'the value that % gives is not valid for this field: it cannot be written',
                w.source_label using errcode = 'CMD01';
        end;
        perform set_config('recon.winner_write', '', true);
    end if;
    return ci_sources_json(c.id);
end $$;

-- 9. Reading and writing the rules ---------------------------------------------------------------------------------------

-- Every "which source wins" rule, by class (from the root down), field and priority.
create function recon_rules_json()
returns jsonb language sql stable set search_path = recon, public as $$
    select coalesce(jsonb_agg(jsonb_build_object(
        'class_code', r.class_code, 'class_label', k.label, 'attr', r.attr,
        'attr_label', case when r.attr = '*' then 'Every field' else field_label(k.id, r.attr) end,
        'source', s.code, 'source_label', s.label, 'priority', r.priority)
        order by k.path, r.attr, r.priority, s.code), '[]')
    from recon_rule r
    join cmdb.ci_class k on k.code = r.class_code
    join source s on s.id = r.source_id
$$;

-- Replace every "which source wins" rule with p_rules, `[{class_code, attr, source, priority}]` (administrators only,
-- checked by the trigger). An unknown source is refused (CMD01). Rules equal to the current ones change nothing; a real
-- change is kept in config_history. Returns every rule.
create function set_recon_rules(p_rules jsonb)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    old_rules jsonb;
    new_rules jsonb;
    bad text;
begin
    perform check_admin();
    -- One change of the rules at a time.
    perform pg_advisory_xact_lock(hashtext('recon.recon_rule'));
    select x.source into bad
    from jsonb_to_recordset(p_rules) as x(source text)
    where not exists (select 1 from source s where s.code = x.source)
    limit 1;
    if found then
        raise exception 'unknown source "%"', left(bad, 100) using errcode = 'CMD01';
    end if;
    select format('%s, %s, %s', x.class_code, x.attr, x.source) into bad
    from jsonb_to_recordset(p_rules) as x(class_code text, attr text, source text)
    group by x.class_code, x.attr, x.source having count(*) > 1
    limit 1;
    if found then
        raise exception 'the rules give the class, field and source % twice', bad using errcode = 'CMD01';
    end if;
    select coalesce(jsonb_agg(jsonb_build_object('class_code', r.class_code, 'attr', r.attr, 'source', s.code,
                                                 'priority', r.priority)
                              order by r.class_code, r.attr, s.code), '[]')
    into old_rules
    from recon_rule r join source s on s.id = r.source_id;
    select coalesce(jsonb_agg(jsonb_build_object('class_code', x.class_code, 'attr', x.attr, 'source', x.source,
                                                 'priority', x.priority)
                              order by x.class_code, x.attr, x.source), '[]')
    into new_rules
    from jsonb_to_recordset(p_rules) as x(class_code text, attr text, source text, priority int);
    if new_rules <> old_rules then
        delete from recon_rule;
        insert into recon_rule (class_code, attr, source_id, priority)
        select x.class_code, x.attr, s.id, x.priority
        from jsonb_to_recordset(new_rules) as x(class_code text, attr text, source text, priority int)
        join source s on s.code = x.source;
        insert into config_history (change_set_id, source_id, kind, op, diff)
        values (nullif(current_setting('cmdb.change_set_id', true), '')::bigint, null, 'recon_rules', 'U',
                jsonb_build_object('recon_rules', jsonb_build_array(old_rules, new_rules)));
    end if;
    return recon_rules_json();
end $$;

-- 10. What cairn_scoped may touch ------------------------------------------------------------------------------------

-- Claims: those of the items the caller may read (row level security of cmdb.ci), as cmdb.ci_identifier. The triggers
-- of cmdb.ci write the manual claims as the caller, and unlock_claim deletes one. Relationship claims: those of the
-- relationships the caller may read. Rules: every row (configuration); only administrators write them, and they are
-- never scoped.
grant select, insert, update, delete on ci_attr_claim to cairn_scoped;
grant select on rel_claim, recon_rule, claim_ranked to cairn_scoped;

alter table ci_attr_claim enable row level security;
create policy ci_attr_claim_scoped on ci_attr_claim to cairn_scoped
    using (exists (select 1 from cmdb.ci c where c.id = ci_id))
    with check (exists (select 1 from cmdb.ci c where c.id = ci_id));

alter table rel_claim enable row level security;
create policy rel_claim_scoped on rel_claim for select to cairn_scoped
    using (exists (select 1 from cmdb.ci_rel r where r.id = rel_id));

alter table recon_rule enable row level security;
create policy recon_rule_all on recon_rule for select to cairn_scoped using (true);
