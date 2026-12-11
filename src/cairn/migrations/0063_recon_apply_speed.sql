-- Reconciliation: a faster plan and apply of a large run (ADR 0031). No table, no index; what is written is the same.
--
-- Measured on the first load of 100,000 records (`tests/test_recon_apply_scale.py`, docs/data-access.md):
--
-- - `recon.plan_run` analyzes `recon.run_item` once the actions are set. `prepare_run` analyzes it before the match,
--   when no row has an action or an item yet: the planner then expected one row for `action = 'create'` instead of
--   97,504. It asked `rights.may` for every record instead of once per class (18 seconds), `start_apply` looked
--   for the items seen again with a nested loop over every record to create (52 seconds), and each statement of a
--   batch read every record to create instead of the 1,000 of the batch.
-- - `recon.apply_items` finds the claims a source no longer gives by the items of the batch. With the join to the
--   records and no claim of the source in the statistics (a first load), the first batches of each connection of the
--   worker read every claim of the source, and every record of the batch for each of them: up to 8 seconds a batch
--   instead of half a second.
-- - `rights.roles_allow` keeps one plan. Its generic plan expects 10 roles (`unnest` of a parameter), which costs more
--   than a plan made for the call, so PostgreSQL planned the statement again at every call: 85 microseconds instead of
--   12, for each row a trigger checks. The plan is the same one.
-- - `cmdb.row_diff` flattens each row once. Its subquery was inlined, so `cmdb.flat_row` ran for each of the six
--   places that name a side.
--
-- Undo: run the definitions of `cmdb.row_diff` (migration 0002), `recon.plan_run` (migration 0033) and
-- `recon.apply_items` (migration 0038) again, and
-- `alter function rights.roles_allow(text[], smallint, text) reset plan_cache_mode`.

alter function rights.roles_allow(text[], smallint, text) set plan_cache_mode = force_generic_plan;

-- Replaces cmdb.row_diff of migration 0002: the two flat rows are computed once (a materialized CTE is not inlined).
-- Otherwise the same.
-- {"field": [old, new]} for what changed; bookkeeping columns do not count.
create or replace function cmdb.row_diff(o jsonb, n jsonb) returns jsonb
language sql immutable set search_path = cmdb, public as $$
    with flat as materialized (select flat_row(coalesce(o, '{}')) f_o, flat_row(coalesce(n, '{}')) f_n)
    select coalesce(jsonb_object_agg(k, jsonb_build_array(f_o -> k, f_n -> k)), '{}')
    from flat,
         lateral (select jsonb_object_keys(f_o || f_n) k) keys
    where (f_o -> k) is distinct from (f_n -> k)
      and k not in ('updated_at', 'row_version', 'last_seen_at')
$$;

set local search_path = recon, public;

-- Replaces recon.plan_run of migration 0033: `run_item` is analyzed once the actions are set. Otherwise the same.
-- The action of each record, without writing to items (see migration 0033). Safe to run again until the run is
-- planned.
create or replace function plan_run(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    seen bigint;
    v_counts jsonb;
begin
    if r.state <> 'matching' then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;

    update run_item set
        action = case when status = 'suppressed' then 'skip'
                      when cardinality(messages) > 0 then 'error'
                      when status in ('ambiguous', 'conflict') then 'review'
                      when status = 'matched' then 'unchanged'
                      when status = 'new' or may_create then 'create'
                      else 'skip' end,
        status = case when status = 'suppressed' then status
                      when cardinality(messages) > 0 then 'error'
                      when status is not null then status
                      when may_create then 'new'
                      else 'unmatched' end,
        note = case when status is null and cardinality(messages) = 0 and not may_create
                    then 'no item matches, and the mapping does not let this source create items'
                    else note end,
        changes = null
    where run_id = r.id;

    -- What a matched record would change on its item.
    with diff as (
        select i.record_id, c.org_id as item_org,
               jsonb_strip_nulls(jsonb_build_object(
                   'name', case when i.name is not null and i.name is distinct from c.name
                                then jsonb_build_array(c.name, i.name) end,
                   'lifecycle', case when i.lifecycle is not null and i.lifecycle is distinct from c.lifecycle
                                     then jsonb_build_array(c.lifecycle, i.lifecycle) end,
                   'organization', case when i.org_move and i.org_id is not null and i.org_id is distinct from c.org_id
                                        then jsonb_build_array(c.org_id, i.org_id) end))
               || coalesce((select jsonb_object_agg('attr:' || a.key, jsonb_build_array(c.attrs -> a.key, a.value))
                            from jsonb_each(i.attrs) a
                            where (c.attrs -> a.key) is distinct from a.value), '{}')
               || coalesce((select jsonb_object_agg('identifier:' || n.kind, jsonb_build_array(null, n.vals))
                            from (select e.kind, jsonb_agg(e.value order by e.value) as vals
                                  from jsonb_to_recordset(i.identifiers) as e(kind text, value text, normalized text)
                                  where e.normalized is not null
                                    and not exists (select 1 from cmdb.ci_identifier y
                                                    where y.ci_id = c.id and y.kind = e.kind
                                                      and y.normalized = e.normalized)
                                  group by e.kind) n), '{}') as changes
        from run_item i
        join cmdb.ci c on c.id = i.ci_id
        where i.run_id = r.id and i.action = 'unchanged')
    update run_item i set
        changes = d.changes,
        action = case when d.changes = '{}' then 'unchanged' else 'update' end,
        note = case when not i.org_move and i.org_from <> 'default' and i.org_id is not null
                         and i.org_id is distinct from d.item_org
                    then 'the item belongs to another organization than the one the record gives: it keeps its owner'
                    else i.note end
    from diff d
    where i.run_id = r.id and i.record_id = d.record_id;

    -- Row counts of the actions for the planner, here and in the apply step: the counts taken by prepare_run know no
    -- action. A scoped caller does not own the table: autovacuum does it later.
    if not rights.read_isolated() then
        analyze run_item;
    end if;

    -- A new item needs a name, a class that holds items and an active owner the source may read.
    update run_item i set action = 'error', status = 'error', messages = i.messages || case
            when i.name is null then 'the record has no name: a new item needs one'
            when k.is_abstract then format('class %s groups other classes and cannot hold items', k.label)
            when exists (select 1 from cmdb.ci_class d where d.path @> k.path and d.deprecated)
                then format('class %s is deprecated: no new items can be created in it', k.label)
            else 'the owner organization of the new item is not active, or the source cannot see it' end
    from cmdb.ci_class k
    where i.run_id = r.id and i.action = 'create' and k.id = i.class_id
      and (i.name is null or k.is_abstract
           or exists (select 1 from cmdb.ci_class d where d.path @> k.path and d.deprecated)
           or not exists (select 1 from party.organization_info o where o.id = i.org_id and o.active));

    -- The class rights of the source's roles, once per class.
    update run_item i set action = 'error', status = 'error',
        messages = i.messages || format('the roles of the source do not allow %s items of class %s',
                                        case when i.action = 'create' then 'creating' else 'changing' end, k.label)
    from (select c.id, c.label, rights.may(c.id, 'create') as may_create, rights.may(c.id, 'update') as may_update
          from cmdb.ci_class c
          where c.id in (select x.class_id from run_item x where x.run_id = r.id and x.action in ('create', 'update')))
         k
    where i.run_id = r.id and i.class_id = k.id
      and ((i.action = 'create' and not k.may_create) or (i.action = 'update' and not k.may_update));

    -- The write scope of the source (ADR 0017): the organization of the new item, or of the item and its new owner.
    if not rights.scope_all() then
        update run_item i set action = 'error', status = 'error',
            messages = i.messages || 'the source has no write access to the organization of this item'::text
        from (select x.record_id, c.org_id
              from run_item x left join cmdb.ci c on c.id = x.ci_id
              where x.run_id = r.id and x.action in ('create', 'update')) o
        where i.run_id = r.id and i.record_id = o.record_id
          and ((i.action = 'create' and not rights.may_write_org(i.org_id))
               or (i.action = 'update' and (not rights.may_write_org(o.org_id)
                                            or (i.changes ? 'organization' and not rights.may_write_org(i.org_id)))));
    end if;

    -- The records keep what the run found: the next run starts from it.
    update source_record x set
        status = i.status,
        ci_id = case when i.status in ('matched', 'error', 'suppressed') then i.ci_id end,
        matched_by = case when i.matched_by = 'sticky' then x.matched_by else i.matched_by end,
        candidates = i.candidates,
        message = left(nullif(array_to_string(i.messages || i.note, '; '), ''), 2000),
        mapping_version = i.mapping_version,
        class_code = i.class_code,
        name = i.name,
        processed_run = r.id,
        processed_at = now()
    from run_item i
    where i.run_id = r.id and x.id = i.record_id;

    -- Counts: every record of the run; those not processed did not change and are linked to their item.
    select count(*) into seen from source_record where source_id = r.source_id and last_seen_run = r.id;
    select coalesce(jsonb_object_agg(x.action, x.n), '{}') into v_counts
    from (select action, count(*) as n from run_item where run_id = r.id group by action) x;
    v_counts := jsonb_build_object('create', 0, 'update', 0, 'unchanged', 0, 'review', 0, 'error', 0, 'skip', 0)
                || v_counts
                || jsonb_build_object('records', seen,
                                      'processed', (select count(*) from run_item where run_id = r.id));
    v_counts := v_counts || jsonb_build_object('unchanged', (v_counts ->> 'unchanged')::bigint + seen
                                                            - (v_counts ->> 'processed')::bigint);
    update run set state = 'planned', counts = v_counts where id = r.id;
    return jsonb_build_object('run_id', r.id, 'state', 'planned', 'counts', v_counts);
end $$;

-- Replaces recon.apply_items of migration 0038: the claims the source no longer gives are found by the items of the
-- batch, given as an array. Otherwise the same.
-- Write the items of the records p_ids of run r, as the source, in one statement per kind of write (see migrations
-- 0035, 0037 and 0038).
create or replace function apply_items(r run, p_ids bigint[], p_write boolean)
returns void language plpgsql set search_path = recon, public as $$
declare
    s source;
    cs bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
    changed uuid[] := '{}';
    idents uuid[] := '{}';
    items uuid[];
    one uuid;
    by_hand boolean := r.own_records;
    claimer smallint;
begin
    select * into s from source where id = r.source_id;
    -- An import by hand claims as `manual`, with the person who sent the file as the actor.
    if by_hand then
        select m.id into claimer from source m where m.kind = 'manual';
    else
        claimer := s.id;
    end if;
    perform 1 from cmdb.ci c
    where c.id in (select i.ci_id from run_item i
                   where i.run_id = r.id and i.record_id = any (p_ids) and i.ci_id is not null)
    order by c.id
    for update;

    -- Items a sync deleted when their record was missing, seen again (match_deleted): restored first, as the source
    -- (cmdb.restore_ci: the right `delete` on the class, the write scope, the uniqueness rules), with the
    -- relationships deleted with them. A refusal stops the statement, and the record is then an error of its own.
    if p_write then
        for one in
            select i.ci_id from run_item i
            where i.run_id = r.id and i.record_id = any (p_ids) and i.restore and i.result is null
            order by i.ci_id
        loop
            perform cmdb.restore_ci(one);
        end loop;
    end if;

    update run_item i set result = 'error',
        messages = i.messages || 'the item was deleted since the plan, or the source can no longer see it'::text
    where i.run_id = r.id and i.record_id = any (p_ids) and i.action <> 'create' and i.result is null
      and not exists (select 1 from cmdb.ci c where c.id = i.ci_id and c.deleted_at is null);

    if p_write then
        update run_item set ci_id = uuidv7()
        where run_id = r.id and record_id = any (p_ids) and action = 'create' and result is null;
        insert into cmdb.ci (id, class_id, name, lifecycle, attrs, org_id, last_seen_at)
        select i.ci_id, i.class_id, i.name, coalesce(i.lifecycle, 'planned'), i.attrs, i.org_id, now()
        from run_item i
        where i.run_id = r.id and i.record_id = any (p_ids) and i.action = 'create' and i.result is null
        order by i.record_id;
    end if;

    -- The claims of the source: exactly the fields the records give. An import by hand only adds or changes manual
    -- claims: a field its row does not give keeps the claim a person made before.
    -- The items are given as an array (as for the winners below): joined to the records, the claims the source
    -- already has were read first, and for each of them every record of the batch, while the planner knew no claim
    -- of a source that had just started its first load.
    items := array(select i.ci_id from run_item i
                   where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null);
    with mine as (
        select i.ci_id, f.attr, f.value
        from run_item i
        cross join lateral claim_fields(i) f
        where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null),
    dropped as (
        delete from ci_attr_claim x
        where x.ci_id = any (items) and x.source_id = s.id and not by_hand
          and not exists (select 1 from mine m where m.ci_id = x.ci_id and m.attr = x.attr))
    insert into ci_attr_claim as t (ci_id, attr, source_id, value, observed_at, run_id, org_id, change_set_id, actor)
    select m.ci_id, m.attr, claimer, m.value, now(), r.id, c.org_id, cs, case when by_hand then r.started_by end
    from mine m
    join cmdb.ci c on c.id = m.ci_id
    on conflict (ci_id, attr, source_id) do update
    set value = excluded.value, observed_at = excluded.observed_at, run_id = excluded.run_id, org_id = excluded.org_id,
        change_set_id = excluded.change_set_id, actor = excluded.actor
    where t.value is distinct from excluded.value;

    if p_write then
        -- The winner of each field the sources may claim, where it differs from the item. A name, a lifecycle or an
        -- owner is never emptied; an attribute whose winner is empty is removed. The items are given as an array: a
        -- plain condition on ci_id goes into the view (its window is by item), a join would rank every claim. An
        -- import by hand writes only the fields its rows give, and only where an edit by hand wins: its change set
        -- is a person's (origin csv), and a field a source manages is refused to people (migration 0034).
        with win as (
            select w.ci_id, jsonb_object_agg(w.attr, w.value) as v
            from claim_ranked w
            join cmdb.ci c on c.id = w.ci_id
            where w.ci_id = any (items) and w.place = 1
              and (w.attr in ('name', 'lifecycle', 'organization') or w.attr like 'attr:%')
              and (w.attr like 'attr:%' or w.value <> 'null'::jsonb)
              and w.value <> field_value(to_jsonb(c), w.attr)
              and (not by_hand
                   or (w.source_kind = 'manual'
                       and exists (select 1 from run_item i cross join lateral claim_fields(i) f
                                   where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null
                                     and i.ci_id = w.ci_id and f.attr = w.attr)))
            group by w.ci_id),
        written as (
            update cmdb.ci c set
                name = coalesce(w.v ->> 'name', c.name),
                lifecycle = coalesce(w.v ->> 'lifecycle', c.lifecycle),
                org_id = coalesce((w.v ->> 'organization')::uuid, c.org_id),
                attrs = (c.attrs - array(select substr(e.key, 6) from jsonb_each(w.v) e
                                         where e.key like 'attr:%' and e.value = 'null'::jsonb))
                        || coalesce((select jsonb_object_agg(substr(e.key, 6), e.value) from jsonb_each(w.v) e
                                     where e.key like 'attr:%' and e.value <> 'null'::jsonb), '{}'),
                last_seen_at = now()
            from win w
            where c.id = w.ci_id
            returning c.id)
        select coalesce(array_agg(x.id), '{}') into changed from written x;

        -- Identifiers add up: the ones the item does not have yet, with the code of the source.
        with added as (
            insert into cmdb.ci_identifier (ci_id, kind, value, source)
            select distinct on (i.ci_id, e.kind, e.normalized) i.ci_id, e.kind, e.value, s.code
            from run_item i
            cross join lateral jsonb_to_recordset(i.identifiers) as e(kind text, value text, normalized text)
            where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null and e.normalized is not null
              and not exists (select 1 from cmdb.ci_identifier y
                              where y.ci_id = i.ci_id and y.kind = e.kind and y.normalized = e.normalized)
            order by i.ci_id, e.kind, e.normalized
            returning ci_id)
        select coalesce(array_agg(distinct x.ci_id), '{}') into idents from added x;
    end if;

    update run_item i set result = case
            when i.action = 'create' and p_write then 'created'
            when i.ci_id = any (changed) or i.ci_id = any (idents) or (i.restore and p_write) then 'updated'
            else 'unchanged' end
    where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null;

    -- A field the record gives that keeps another value: another claim wins. Said on the record.
    items := array(select i.ci_id from run_item i
                   where i.run_id = r.id and i.record_id = any (p_ids) and i.result in ('updated', 'unchanged'));
    update run_item i set note = left(concat_ws('; ', i.note, 'not changed, another claim wins: ' || k.fields), 2000)
    from (select m.record_id,
                 string_agg(format('%s (%s)', field_label(c.class_id, m.attr),
                                   case when w.source_kind = 'manual' then 'set by hand'
                                        else 'source ' || w.source_label end), ', ' order by m.attr) as fields
          from (select i2.record_id, i2.ci_id, f.attr, f.value
                from run_item i2
                cross join lateral claim_fields(i2) f
                where i2.run_id = r.id and i2.record_id = any (p_ids) and i2.result in ('updated', 'unchanged')) m
          join cmdb.ci c on c.id = m.ci_id
          join claim_ranked w on w.ci_id = m.ci_id and w.attr = m.attr and w.place = 1 and w.ci_id = any (items)
          where w.source_id <> claimer and m.value <> field_value(to_jsonb(c), m.attr)
          group by m.record_id) k
    where i.run_id = r.id and i.record_id = k.record_id;

    -- The records keep their item (the link of the next run) and what happened.
    update source_record x set
        status = case when i.result = 'error' then 'error' else 'matched' end,
        ci_id = i.ci_id,
        matched_by = case when i.action = 'create' and i.result = 'created' then 'created' else x.matched_by end,
        message = left(nullif(array_to_string(i.messages || i.note, '; '), ''), 2000),
        dropped_run = case when i.result = 'error' then x.dropped_run end
    from run_item i
    where i.run_id = r.id and i.record_id = any (p_ids) and x.id = i.record_id;
end $$;
