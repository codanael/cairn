-- Phase 6, step 14: bulk modify (roadmap 6.7, part 2; design docs/design/phase6-search-quality-reporting.md, section
-- 3.6; ADR 0060), in the schema `cmdb`, with one function published by the module `recon`.
--
-- The items are named as for the bulk delete of migration 0068 (cmdb.delete_targets: a list of ids, at most 2,000, or
-- the items of a query of the filter engine, at most 2,000, without a date), and the set is checked the same way (its
-- count and its token, cmdb.delete_token).
--
-- The change: a JSON object with the fields to change, each key given is a change (cmdb.bulk_update_set):
-- `lifecycle`, `organization_id`, `criticality` (null empties it), `product_model_id` and `os_model_id` (null empties
-- them), and `attrs`, a merge patch of attributes (a key set to null empties the attribute). The name and the
-- identifiers are not changed in bulk: they are unique to each item.
--
-- - cmdb.update_preview(ids, query, changes): what the change will do, written nowhere (STABLE, as the caller): the
--   number of items and the token of the set (as cmdb.delete_preview), the ids that are not live items the caller may
--   read, the items by class, the items that change and those that already have the values, the number of items per
--   field that changes, the old and new values of the first 50 items that change, and the items that would be refused
--   with the reason: no `update` right on the class, no write access to the organization of the item or to the one
--   chosen, a change of lifecycle the rules of the class do not allow, an attribute the class does not define or a
--   value of the wrong type, a required attribute emptied, a model of a kind the class does not take, a field managed
--   by a source (recon.source_claims). The triggers check the same rules on apply: the preview only names them first.
--   It also counts the items that get the lock: a change by hand is a claim of `manual` (ADR 0030), so the next sync
--   no longer changes these fields; `sourced` counts the items where a source claims one of the changed fields today.
-- - cmdb.bulk_update(ids, query, changes, expected_count, expected_token): changes the set in one statement, in the
--   change set of the request, all or nothing. The live items of the set are locked first; when their number is not
--   expected_count, or their token is not expected_token (when given), nothing is written and the answer is
--   {"conflict": true} (the API answers 409). The change set must have a reason (CMD01). Only the items whose values
--   change are written. The triggers that exist check the rights, the write scope, the owner, the attribute types,
--   the lifecycle transitions, the models, the uniqueness rules and the fields managed by a source, write one version
--   per item and the claims of an edit by hand (ci_9_claims_update): one refusal cancels the whole call.
-- - recon.source_claims(items, fields): for pairs of an item and a field, the claims of sources other than `manual`,
--   and whether each ranks before `manual` (the field is managed by that source: an edit by hand is refused). The same
--   rule as recon.trg_ci_claims_update and recon.import_cis_managed of migration 0034; cmdb calls it as
--   cmdb.import_cis calls recon.import_cis_managed.
--
-- No new SECURITY DEFINER function, no new table.
--
-- Undo: drop the functions cmdb.bulk_update, cmdb.update_preview, cmdb.update_items_json, cmdb.bulk_value_text,
-- cmdb.bulk_update_row, cmdb.bulk_update_set and recon.source_claims. Items changed in bulk keep their values; each
-- change is a version in their history, with the change set and its reason.

set local search_path = cmdb, public;

-- 1. The claims of the sources, published by recon -------------------------------------------------------------------

-- For each pair (p_items[i], p_fields[i]) of an item and a field (`lifecycle`, `organization`, `criticality`,
-- `product_model`, `os_model`, `attr:<code>`), the claims of sources other than `manual`: the label of the source, and
-- `managed` when it ranks before `manual` for that field of that item (an edit by hand of the field is refused, as in
-- recon.trg_ci_claims_update). As the caller: only claims of items the caller may read.
create function recon.source_claims(p_items uuid[], p_fields text[])
returns table (ci_id uuid, field text, source text, managed boolean)
language sql stable set search_path = recon, public as $$
    select x.ci_id, x.attr, s.label,
           (select p.priority from claim_priority(c.class_id, x.attr, x.source_id) p)
           < (select p.priority from claim_priority(c.class_id, x.attr, m.id) p)
    from unnest(p_items, p_fields) as w(item, attr)
    join ci_attr_claim x on x.ci_id = w.item and x.attr = w.attr
    join source s on s.id = x.source_id and s.kind <> 'manual'
    join cmdb.ci c on c.id = x.ci_id
    cross join (select s2.id from source s2 where s2.kind = 'manual') m
$$;

-- 2. The change ------------------------------------------------------------------------------------------------------

-- The change p_changes, checked and written the same way every time (ids in lower case): only the keys given, at least
-- one. A value that no item can take is refused for the whole call (CMD01): an unknown lifecycle state, an
-- organization that is unknown, not readable or inactive, an unknown criticality or product model, an attribute code
-- that is not a code. As the caller.
create function cmdb.bulk_update_set(p_changes jsonb) returns jsonb
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_out jsonb := '{}'::jsonb;
    v_key text;
    v_value jsonb;
    v_id uuid;
    v_uuid constant text := '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$';
begin
    if p_changes is null or jsonb_typeof(p_changes) <> 'object' or p_changes = '{}'::jsonb then
        perform filter_error('{changes}', 'choose at least one field to change');
    end if;
    for v_key, v_value in select e.key, e.value from jsonb_each(p_changes) e loop
        case v_key
            when 'lifecycle' then
                if jsonb_typeof(v_value) <> 'string'
                   or not exists (select 1 from lifecycle_state s where s.code = v_value #>> '{}') then
                    perform filter_error('{changes,lifecycle}', 'unknown lifecycle state');
                end if;
                v_out := v_out || jsonb_build_object(v_key, v_value);
            when 'organization_id' then
                v_id := case when jsonb_typeof(v_value) = 'string' and (v_value #>> '{}') ~ v_uuid
                             then (v_value #>> '{}')::uuid end;
                if v_id is null or not exists (select 1 from party.organization_info o where o.id = v_id and o.active)
                then
                    perform filter_error('{changes,organization_id}', 'unknown or inactive organization');
                end if;
                v_out := v_out || jsonb_build_object(v_key, to_jsonb(v_id));
            when 'criticality' then
                if v_value <> 'null'::jsonb and (jsonb_typeof(v_value) <> 'string'
                                                 or (v_value #>> '{}') not in ('critical', 'high', 'medium', 'low')) then
                    perform filter_error('{changes,criticality}', 'unknown criticality');
                end if;
                v_out := v_out || jsonb_build_object(v_key, v_value);
            when 'product_model_id', 'os_model_id' then
                v_id := case when jsonb_typeof(v_value) = 'string' and (v_value #>> '{}') ~ v_uuid
                             then (v_value #>> '{}')::uuid end;
                if v_value <> 'null'::jsonb
                   and (v_id is null or not exists (select 1 from catalog.product_model m where m.id = v_id)) then
                    perform filter_error(array['changes', v_key], 'unknown product model');
                end if;
                v_out := v_out || jsonb_build_object(
                    v_key, case when v_value = 'null'::jsonb then v_value else to_jsonb(v_id) end);
            when 'attrs' then
                if jsonb_typeof(v_value) <> 'object' or v_value = '{}'::jsonb then
                    perform filter_error('{changes,attrs}', 'give at least one attribute');
                end if;
                if exists (select 1 from jsonb_object_keys(v_value) k where k !~ '^[a-z][a-z0-9_]*$') then
                    perform filter_error('{changes,attrs}', 'an attribute code is made of a-z, 0-9 and _');
                end if;
                v_out := v_out || jsonb_build_object(v_key, v_value);
            else
                perform filter_error('{changes}', format('%s cannot be changed in bulk', filter_name(v_key)));
        end case;
    end loop;
    return v_out;
end $$;

-- An item (to_jsonb of a cmdb.ci row) after the change p_set (from cmdb.bulk_update_set): the fields given take their
-- new value; `attrs` is merged, and an attribute set to null is removed.
create function cmdb.bulk_update_row(p_row jsonb, p_set jsonb) returns jsonb
language sql immutable as $$
    select p_row
        || case when p_set ? 'lifecycle' then jsonb_build_object('lifecycle', p_set -> 'lifecycle') else '{}' end
        || case when p_set ? 'organization_id' then jsonb_build_object('org_id', p_set -> 'organization_id')
                else '{}' end
        || case when p_set ? 'criticality' then jsonb_build_object('criticality', p_set -> 'criticality') else '{}' end
        || case when p_set ? 'product_model_id'
                then jsonb_build_object('product_model_id', p_set -> 'product_model_id') else '{}' end
        || case when p_set ? 'os_model_id' then jsonb_build_object('os_model_id', p_set -> 'os_model_id') else '{}' end
        || case when p_set ? 'attrs'
                then jsonb_build_object('attrs',
                         (coalesce(p_row -> 'attrs', '{}'::jsonb) || (p_set -> 'attrs'))
                         - array(select e.key from jsonb_each(p_set -> 'attrs') e where e.value = 'null'::jsonb))
                else '{}' end
$$;

-- The value p_value of field p_field (a field of recon.changed_fields) as people read it; null when empty. As the
-- caller: an organization the caller may not read is not named.
create function cmdb.bulk_value_text(p_field text, p_value jsonb) returns text
language sql stable set search_path = cmdb, public as $$
    select case
        when p_value is null or p_value = 'null'::jsonb then null
        when p_field = 'lifecycle' then
            coalesce((select s.label from lifecycle_state s where s.code = p_value #>> '{}'), p_value #>> '{}')
        when p_field = 'organization' then
            coalesce((select o.name from party.organization_info o where o.id = (p_value #>> '{}')::uuid),
                     'an organization you cannot see')
        when p_field in ('product_model', 'os_model') then
            (select concat_ws(' ', f.name, m.name, m.version)
             from catalog.product_model m join catalog.manufacturer f on f.id = m.manufacturer_id
             where m.id = (p_value #>> '{}')::uuid)
        when jsonb_typeof(p_value) = 'string' then p_value #>> '{}'
        else p_value::text
    end
$$;

-- 3. The preview -----------------------------------------------------------------------------------------------------

-- The items of the set p_ids (live, readable) and what the change p_set does to them, as the caller (see the head of
-- this file). Only the items whose values change are checked: an item that already has the values is not written.
-- The rights are computed once per class and per organization of the set.
create function cmdb.update_items_json(p_ids uuid[], p_set jsonb) returns jsonb
language sql stable set search_path = cmdb, public as $$
    with plan as materialized (
        select c.id, c.name, c.class_id, c.org_id, k.code as class, k.label as class_label, to_jsonb(c) as old,
               bulk_update_row(to_jsonb(c), p_set) as new
        from ci c join ci_class k on k.id = c.class_id
        where c.id = any (p_ids) and c.deleted_at is null),
    changes as materialized (
        select p.id, p.class_id, f.field, recon.field_value(p.old, f.field) as before, f.value as after
        from plan p cross join lateral recon.changed_fields(p.old, p.new) f),
    changed as materialized (
        select p.* from plan p where exists (select 1 from changes c where c.id = p.id)),
    class_ok as (
        select x.class_id, rights.may(x.class_id, 'update') as ok from (select distinct class_id from changed) x),
    org_ok as (
        select x.org_id, rights.may_write_org(x.org_id) as ok from (select distinct org_id from changed) x),
    transitions as (
        select x.class_id, x.before, x.after, lifecycle_transition_error(x.class_id, x.before, x.after) as error
        from (select distinct c.class_id, c.before #>> '{}' as before, c.after #>> '{}' as after
              from changes c where c.field = 'lifecycle') x),
    attrs as (
        select c.id, c.class_id, substr(c.field, 6) as code, c.after, e.data_type, e.enum_values, e.ref_class_id,
               e.lookup_list_id, e.is_required, e.code is not null as defined
        from changes c
        left join class_attr_effective e on e.class_id = c.class_id and e.code = substr(c.field, 6)
        where c.field like 'attr:%'),
    claims as materialized (
        select s.ci_id, s.field, s.source, s.managed
        from (select array_agg(c.id) as items, array_agg(c.field) as fields from changes c) a
        cross join lateral recon.source_claims(a.items, a.fields) s
        where a.items is not null),
    problems as (
        select p.id, 1 as ord, format('your roles do not allow changing items of class %s', p.class_label) as reason
        from changed p join class_ok k on k.class_id = p.class_id
        where not k.ok
        union all
        select p.id, 2, 'you have no write access to the organization of this item'
        from changed p join org_ok o on o.org_id = p.org_id
        where not o.ok
        union all
        select c.id, 3, 'you have no write access to the organization you chose'
        from changes c
        where c.field = 'organization' and not (select rights.may_write_org((p_set ->> 'organization_id')::uuid))
        union all
        select c.id, 4, t.error
        from changes c
        join transitions t on t.class_id = c.class_id and t.before is not distinct from (c.before #>> '{}')
                          and t.after is not distinct from (c.after #>> '{}')
        where c.field = 'lifecycle' and t.error is not null
        union all
        select a.id, 5, format('class %s does not define attribute(s): %s', k.code,
                               string_agg(a.code, ', ' order by a.code))
        from attrs a join ci_class k on k.id = a.class_id
        where not a.defined and a.after <> 'null'::jsonb
        group by a.id, k.code
        union all
        select a.id, 6, format('wrong value type for attribute(s): %s',
                               string_agg(a.code || ' (expected ' || a.data_type || ')', ', ' order by a.code))
        from attrs a
        where a.defined and a.after <> 'null'::jsonb
          and not attr_value_ok(a.data_type, a.enum_values, a.ref_class_id, a.after, a.lookup_list_id)
        group by a.id
        union all
        select a.id, 7, format('class %s requires attribute(s): %s', k.code, string_agg(a.code, ', ' order by a.code))
        from attrs a join ci_class k on k.id = a.class_id
        where a.defined and a.is_required and a.after = 'null'::jsonb
        group by a.id, k.code
        union all
        select c.id, 8, model_problem(c.class_id, c.field, m.kind)
        from changes c
        join catalog.product_model m
          on m.id = case when c.field in ('product_model', 'os_model') and c.after <> 'null'::jsonb
                         then (c.after #>> '{}')::uuid end
        where model_problem(c.class_id, c.field, m.kind) is not null
        union all
        select x.ci_id, 9, format('the field "%s" is managed by the source %s: it cannot be changed by hand',
                                  recon.field_label(p.class_id, x.field), x.source)
        from claims x join changed p on p.id = x.ci_id
        where x.managed),
    refused as (
        select p.id, p.name, p.class, string_agg(r.reason, '; ' order by r.ord, r.reason) as reason
        from problems r join changed p on p.id = r.id
        group by p.id, p.name, p.class),
    by_class as (
        select p.class, p.class_label, count(*) as n from plan p group by p.class, p.class_label),
    by_field as (
        select c.field, recon.field_label(min(c.class_id), c.field) as label, count(*) as n
        from changes c group by c.field),
    first as (
        select p.id, p.name, p.class from changed p order by lower(p.name), p.id limit 50)
    select jsonb_build_object(
        'classes', coalesce((select jsonb_agg(jsonb_build_object('class', b.class, 'label', b.class_label, 'count', b.n)
                                              order by b.n desc, b.class) from by_class b), '[]'::jsonb),
        'changed_count', (select count(*) from changed),
        'unchanged_count', (select count(*) from plan) - (select count(*) from changed),
        'fields', coalesce((select jsonb_agg(jsonb_build_object('field', f.field, 'label', f.label, 'count', f.n)
                                             order by f.field <> 'lifecycle', f.field <> 'organization',
                                                      f.field <> 'criticality', f.field <> 'product_model',
                                                      f.field <> 'os_model', f.field)
                            from by_field f), '[]'::jsonb),
        'items', coalesce((
            select jsonb_agg(jsonb_build_object(
                       'id', x.id, 'name', x.name, 'class', x.class,
                       'changes', (select jsonb_agg(jsonb_build_object(
                                                'field', c.field, 'label', recon.field_label(c.class_id, c.field),
                                                'from', bulk_value_text(c.field, c.before),
                                                'to', bulk_value_text(c.field, c.after))
                                            order by c.field <> 'lifecycle', c.field <> 'organization',
                                                     c.field <> 'criticality', c.field <> 'product_model',
                                                     c.field <> 'os_model', c.field)
                                   from changes c where c.id = x.id))
                   order by lower(x.name), x.id)
            from first x), '[]'::jsonb),
        'refused_count', (select count(*) from refused),
        'refused', coalesce((select jsonb_agg(jsonb_build_object('id', x.id, 'name', x.name, 'class', x.class,
                                                                 'reason', x.reason) order by lower(x.name), x.id)
                             from (select r.* from refused r order by lower(r.name), r.id limit 50) x), '[]'::jsonb),
        'locks', jsonb_build_object(
            'items', (select count(*) from changed),
            'sourced', (select count(distinct x.ci_id) from claims x where not x.managed)))
$$;

-- What changing the items will do (see the head of this file), as the caller. Writes nothing: STABLE, so PostgreSQL
-- refuses a write in its statements and in those of the STABLE functions it calls (every function it calls is STABLE
-- or IMMUTABLE). JIT is off, as in cmdb.delete_preview.
create function cmdb.update_preview(p_ids uuid[], p_query jsonb, p_changes jsonb) returns jsonb
language plpgsql stable set search_path = cmdb, public set jit = off as $$
declare
    v_set jsonb := bulk_update_set(p_changes);
    v_asked uuid[] := delete_targets(p_ids, p_query);
    v_ids uuid[];
begin
    v_ids := array(select c.id from ci c where c.id = any (v_asked) and c.deleted_at is null order by c.id);
    return jsonb_build_object(
        'count', cardinality(v_ids),
        'token', delete_token(v_ids),
        'missing_count', (select count(*) from unnest(v_asked) a where a <> all (v_ids)),
        'missing', coalesce((select jsonb_agg(m.a order by m.a)
                             from (select a from unnest(v_asked) a where a <> all (v_ids) order by a limit 50) m),
                            '[]'::jsonb))
        || update_items_json(v_ids, v_set);
end $$;

-- 4. The change ------------------------------------------------------------------------------------------------------

-- Change the items in the change set of the request, all or nothing (see the head of this file). Null never:
-- {"conflict": true, "count"} when the set changed since the preview, else {"updated", "unchanged", "change_set_id"}.
create function cmdb.bulk_update(p_ids uuid[], p_query jsonb, p_changes jsonb, p_expected_count int,
                                 p_expected_token text)
returns jsonb
language plpgsql set search_path = cmdb, public as $$
declare
    v_set jsonb;
    v_asked uuid[];
    v_ids uuid[];
    v_change bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
    v_updated int;
begin
    if v_change is null then
        raise exception 'no change set: call cmdb.begin_change first' using errcode = 'CMD01';
    end if;
    if (select nullif(btrim(s.reason), '') from change_set s where s.id = v_change) is null then
        raise exception 'a bulk change needs a reason' using errcode = 'CMD01';
    end if;
    if p_expected_count is null then
        perform filter_error('{expected_count}', 'give the number of items of the preview');
    end if;
    v_set := bulk_update_set(p_changes);
    v_asked := delete_targets(p_ids, p_query);
    -- The live items of the set, locked: the set cannot change between the check and the update.
    v_ids := array(select x.id
                   from (select c.id from ci c where c.id = any (v_asked) and c.deleted_at is null
                         order by c.id for update) x
                   order by x.id);
    if cardinality(v_ids) <> p_expected_count
       or (p_expected_token is not null and delete_token(v_ids) <> p_expected_token) then
        return jsonb_build_object('conflict', true, 'count', cardinality(v_ids));
    end if;
    -- One statement, for the items whose values change: the row triggers check the rights, the write scope, the owner,
    -- the transitions, the attributes, the models and the uniqueness rules, and write the version of each item; the
    -- statement trigger ci_9_claims_update refuses a field a source manages and writes the claims of an edit by hand.
    -- The first refusal stops it all.
    update ci c
    set lifecycle = x.new ->> 'lifecycle',
        org_id = (x.new ->> 'org_id')::uuid,
        criticality = x.new ->> 'criticality',
        product_model_id = (x.new ->> 'product_model_id')::uuid,
        os_model_id = (x.new ->> 'os_model_id')::uuid,
        attrs = x.new -> 'attrs'
    from (select o.id, to_jsonb(o) as old, bulk_update_row(to_jsonb(o), v_set) as new
          from ci o where o.id = any (v_ids) and o.deleted_at is null) x
    where c.id = x.id and x.new <> x.old;
    get diagnostics v_updated = row_count;
    return jsonb_build_object('updated', v_updated, 'unchanged', cardinality(v_ids) - v_updated,
                              'change_set_id', v_change);
end $$;
