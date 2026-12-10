-- Reconciliation, step 4: apply the plan of a run (roadmap 4.1, part 3, ADR 0031), in the schema `recon`.
--
-- After the plan (migration 0033), the job `recon.run` goes on and writes: it creates items, adds identifiers,
-- writes the claims of the source and the winners of the claims (migration 0034), and links items by the links of the
-- records. Every write is a plain insert or update of cmdb.ci, cmdb.ci_identifier and cmdb.ci_rel, as the source (its
-- roles and subject, `cmdb.begin_change` with the origin `sync`, the actor `source:<code>` and the run's uid as
-- request id): the class rights, the write scope, the lifecycle rules, the uniqueness rules, the relationship rules and
-- history apply as for an API call. No function here is SECURITY DEFINER.
--
-- - When a run applies. A run waits at `planned` for a person when it is in mode `review`, or when it is the first
--   run of its source (`source.first_run_approved` is false). `POST /sync-runs/approve` (approve_run) puts it back to
--   `loaded`: it is planned again (data may have moved) and applied. `POST /sync-runs/cancel` (cancel_run) gives it up.
-- - One run applies at a time, of all sources (the unique index run_one_applying): two sources cannot create the same
--   item at the same moment. The job matches, plans and moves a run to `applying` in one transaction that holds the
--   apply lock (apply_lock), which every batch takes too: a match is never older than the last apply of another run.
--   The worker re-adds the job of an applying run that has none (its job gave up), so the slot is never held forever.
-- - Batches (start_apply): the items to write (create, update, and an unchanged item whose source dropped a field), in
--   batches of about 1,000; then the items that only get claims (unchanged); then the links of the records; then the
--   heartbeat of items (cmdb.ci.last_seen_at, at most once a day). Each batch is one transaction (apply_batch). The run
--   keeps the last batch applied and a heartbeat: a job that is stopped goes on from the next batch, and a batch that
--   was applied is never applied again.
-- - A batch is applied in one statement per kind of write (set-based). When a trigger refuses it (rights, a rule, a
--   uniqueness rule), the job applies the same batch again item by item: a refused item is an error of its record,
--   with the message, and the others are applied.
-- - The item rows are locked (`for update`, by id) before their claims are written (ADR 0030): a sync and an edit by
--   hand of the same item take turns.
-- - Claims: the source claims exactly the fields its record gives (a field it no longer gives loses its claim); the
--   item takes the winner of each field. A field set by hand keeps its value (`manual` wins by default) and the record
--   says why. The owner organization is claimed only with an owner rule `move`: an item is never moved without one.
-- - Relationships: a record names its links (`[{"rel_type", "to": key, "to_type", "to_identifier": {"kind", "value"},
--   "direction": "out" | "in"}]`). The source claims the relationships its records give (`rel_claim`); one it no
--   longer gives loses the claim, and is deleted when a sync made it and no other source claims it. A relationship a
--   person made is never deleted by a sync.
--
-- Undo: drop the functions of this file; put back recon.prepare_run, recon.fail_run and recon.run_items_json of
-- migration 0033 and recon.run_json of migration 0032; drop the tables run_change_set and run_seen, the index
-- run_one_applying, the columns approved_at, heartbeat_at, applied_batch, batches of recon.run, link_batch of
-- recon.run_item and record_id of recon.rel_claim; put back the policy rel_claim_scoped of migration 0034 (select
-- only) and revoke insert, update and delete on rel_claim from cairn_scoped. Items, identifiers, relationships and
-- claims written by runs stay.

set local search_path = recon, public;

-- 1. What a run keeps while it applies -------------------------------------------------------------------------------

alter table run add column approved_at timestamptz;
alter table run add column heartbeat_at timestamptz;
alter table run add column applied_batch int not null default 0;
alter table run add column batches jsonb not null default '{}' check (jsonb_typeof(batches) = 'object');
comment on column run.approved_by is 'Who approved the run (it waited for a person: mode review, or the first run)';
comment on column run.heartbeat_at is 'The last time the apply step wrote a batch of the run';
comment on column run.applied_batch is 'The last batch applied: a job that is stopped goes on from the next one';
comment on column run.batches is
    'How the apply step cut the run: {"size", "write", "claims", "links", "seen"}, the number of batches of each kind';

-- One run applies at a time, of all sources.
create unique index run_one_applying on run ((true)) where state = 'applying';

alter table run_item add column link_batch int;
comment on column run_item.batch is 'The batch that writes the item (or only its claims)';
comment on column run_item.link_batch is 'The batch that writes the relationships of the record';
comment on column run_item.result is '`created`, `updated`, `unchanged` (nothing to write, or a claim of another source wins) or `error`';

alter table rel_claim add column record_id bigint references source_record;
comment on column rel_claim.record_id is 'The record that gives the relationship (the last one, when two give it)';
create index rel_claim_record on rel_claim (record_id) where record_id is not null;

-- The change sets a run wrote: one per batch that writes items or relationships.
create table run_change_set (
    run_id        bigint not null references run,
    change_set_id bigint not null,  -- a cmdb.change_set_info; no foreign key across modules (ADR 0003)
    batch         int not null,
    primary key (run_id, change_set_id)
);
comment on table run_change_set is 'The change sets a run wrote, one per batch (ADR 0031)';

-- The items whose last_seen_at the run moves (records not processed, seen again), in batches.
create table run_seen (
    run_id    bigint not null references run,
    source_id smallint not null references source,
    ci_id     uuid not null,
    batch     int not null,
    primary key (run_id, ci_id)
);
comment on table run_seen is 'Items seen by a run whose last_seen_at moves (at most once a day), in batches (ADR 0031)';
create index run_seen_batch on run_seen (run_id, batch);

-- 2. Functions of earlier steps, written again in full --------------------------------------------------------------

-- The number of batches of a run, every kind together (run.batches).
create function batch_total(b jsonb)
returns int language sql immutable set search_path = recon, public as $$
    select coalesce((b ->> 'write')::int, 0) + coalesce((b ->> 'claims')::int, 0) + coalesce((b ->> 'links')::int, 0)
           + coalesce((b ->> 'seen')::int, 0)
$$;

-- Replaces recon.run_json of migration 0032: also who approved the run and when, why it waits, its heartbeat and how
-- far the apply step is. Otherwise the same.
-- A run as JSON, as the caller sees it; null when the caller may not read it.
create or replace function run_json(p_id bigint)
returns jsonb language sql stable set search_path = recon, public as $$
    select jsonb_build_object(
        'id', r.id, 'uid', r.uid, 'source', s.code, 'source_label', s.label, 'state', r.state, 'full', r.is_full,
        'record_types', to_jsonb(r.record_types), 'mode', r.mode, 'expected', r.expected, 'received', r.received,
        'counts', r.counts, 'message', r.message, 'started_by', r.started_by, 'started_at', r.started_at,
        'loaded_at', r.loaded_at, 'ended_at', r.ended_at,
        'stop_reason', r.stop_reason, 'approved_by', r.approved_by, 'approved_at', r.approved_at,
        'heartbeat_at', r.heartbeat_at,
        'progress', case when r.batches <> '{}'::jsonb
                         then jsonb_build_object('done', r.applied_batch, 'total', batch_total(r.batches)) end)
    from run r join source s on s.id = r.source_id
    where r.id = p_id
$$;

-- Replaces recon.fail_run of migration 0033: a run that is applying can fail too (what was applied stays; the next run
-- takes its records again). Otherwise the same.
-- The job gave up on a run (an error that a retry does not fix): the run fails with the message, which names nothing
-- of an organization. Run by the worker (no roles). Returns the state.
create or replace function fail_run(p_run bigint, p_message text)
returns text language sql set search_path = recon, public as $$
    update run set state = 'failed', message = left(p_message, 2000), ended_at = now()
    where id = p_run and state in ('loaded', 'matching', 'applying')
    returning state
$$;

-- Replaces recon.prepare_run of migration 0033: a record that an earlier plan of the same run processed is taken
-- again, so that a run approved by a person (approve_run puts it back to `loaded`) is planned again with the same
-- records. Otherwise the same.
-- Step 1 of the job `recon.run`: fill run_item with the records of the run that need work, mapped. A record that did
-- not change, keeps its mapping and is linked to a live item is left out: its item already holds what it says. Taken:
-- a record that is new or changed in this run, whose mapping changed, that is not settled (new, error, unmatched,
-- ambiguous, conflict), that has a new decision of a person, whose item is gone (or hidden from the source), or whose
-- last run was never applied (cancelled or failed after it planned the record: its plan is lost). Then
-- the owner organization of a new item: the first owner rule that fits, else the organization the record names, else
-- the source's own. Safe to run again: the run's items are made again. Runs as the run's source. Returns the state.
create or replace function prepare_run(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    s source;
    n bigint;
begin
    if r.state not in ('loaded', 'matching') then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;
    select * into s from source where id = r.source_id;
    delete from run_item where run_id = r.id;

    insert into run_item (run_id, record_id, source_id, class_code, class_id, name, lifecycle, attrs, identifiers,
                          org_text, org_id, org_from, may_create, decision, prev_ci_id, mapping_version, messages)
    with types as (select * from mapping_versions(s.id)),
    todo as (
        select x.id, x.record_type, x.payload, x.decision, x.ci_id, t.version, t.class_code,
               t.record_type is not null and not t.identity as mapped, coalesce(t.may_create, false) as may_create
        from source_record x
        left join types t on t.record_type = x.record_type
        left join run p on p.id = x.processed_run
        where x.source_id = s.id and x.last_seen_run = r.id
          and (x.last_changed_run = r.id
               or x.mapping_version is distinct from t.version
               or x.status in ('new', 'error', 'unmatched', 'ambiguous', 'conflict')
               or p.state in ('cancelled', 'failed')
               or x.processed_run = r.id
               or (x.decided_at is not null and x.decided_at > coalesce(x.processed_at, '-infinity'))
               or (x.ci_id is not null
                   and not exists (select 1 from cmdb.ci c where c.id = x.ci_id and c.deleted_at is null)))),
    field as (
        select t.id, m.target,
               mapped_value(case when m.from_field is not null
                                 then t.payload #> string_to_array(m.from_field, '.') end,
                            m.transform, m.transform_arg) as v
        from todo t
        join source_mapping m on m.source_id = s.id and m.record_type = t.record_type
        where t.mapped),
    by_record as (
        select f.id,
               (array_agg(f.v) filter (where f.target = 'class' and f.v is not null))[1] as class_v,
               (array_agg(f.v) filter (where f.target = 'name' and f.v is not null))[1] as name_v,
               (array_agg(f.v) filter (where f.target = 'lifecycle' and f.v is not null))[1] as lifecycle_v,
               (array_agg(f.v) filter (where f.target = 'organization' and f.v is not null))[1] as org_v,
               coalesce(jsonb_object_agg(substr(f.target, 6), f.v)
                            filter (where f.target like 'attr:%' and f.v is not null), '{}') as attrs,
               coalesce(jsonb_object_agg(substr(f.target, 12), f.v)
                            filter (where f.target like 'identifier:%' and f.v is not null), '{}') as idents
        from field f
        group by f.id),
    -- The fields of each record: from its mapping, or from Cairn's own field names (the identity mapping). It may
    -- create items only when its `name` or `identity` row says so.
    rec as (
        select t.id, t.decision, t.ci_id, t.version, t.may_create,
               nullif(btrim(case when t.mapped then coalesce(b.class_v #>> '{}', t.class_code)
                                 else t.payload ->> 'class' end), '') as class_code,
               nullif(btrim(case when t.mapped then b.name_v #>> '{}' else t.payload ->> 'name' end), '') as name,
               nullif(btrim(case when t.mapped then b.lifecycle_v #>> '{}' else t.payload ->> 'lifecycle' end), '')
                   as lifecycle,
               nullif(btrim(case when t.mapped then b.org_v #>> '{}' else t.payload ->> 'organization' end), '')
                   as org_text,
               case when t.mapped then coalesce(b.attrs, '{}')
                    when jsonb_typeof(t.payload -> 'attrs') = 'object' then jsonb_strip_nulls(t.payload -> 'attrs')
                    else '{}' end as attrs,
               case when t.mapped then coalesce(b.idents, '{}')
                    when jsonb_typeof(t.payload -> 'identifiers') = 'object' then t.payload -> 'identifiers'
                    else '{}' end as idents
        from todo t
        left join by_record b on b.id = t.id)
    select r.id, x.id, s.id, x.class_code, k.id, x.name, x.lifecycle, av.attrs, idf.list, x.org_text,
           case when x.org_text is null then s.org_id end,
           case when x.org_text is null then 'default' else 'record' end,
           x.may_create, x.decision, x.ci_id, x.version,
           case when x.class_code is null then array['the record has no class']
                when k.id is null then array[format('unknown class "%s"', left(x.class_code, 100))]
                else '{}' end
           || case when x.lifecycle is not null and not exists (select 1 from cmdb.lifecycle_state l
                                                                where l.code = x.lifecycle)
                   then array[format('unknown lifecycle "%s"', left(x.lifecycle, 100))] else '{}' end
           || idf.errors || av.errors
    from rec x
    left join cmdb.ci_class k on k.code = x.class_code
    -- Identifiers: one value or a list of values per kind, normalized as cmdb.ci_identifier does.
    cross join lateral (
        select coalesce(jsonb_agg(jsonb_build_object('kind', e.kind, 'value', e.val,
                                                     'normalized', cmdb.normalize_identifier(ik.normalize, e.val))
                                  order by e.kind, e.val), '[]') as list,
               coalesce(array_agg(format('unknown identifier kind "%s"', left(e.kind, 100)))
                            filter (where ik.code is null), '{}')
               || coalesce(array_agg(format('%s "%s" is not valid', ik.label, left(e.val, 100)))
                               filter (where ik.code is not null
                                         and cmdb.normalize_identifier(ik.normalize, e.val) is null), '{}') as errors
        from (select i.key as kind, btrim(v.val) as val
              from jsonb_each(x.idents) i
              cross join lateral jsonb_array_elements_text(case jsonb_typeof(i.value) when 'array' then i.value
                                                                else jsonb_build_array(i.value) end) v(val)
              where btrim(v.val) <> '') e
        left join cmdb.identifier_kind ik on ik.code = e.kind) idf
    -- Attributes: text turned into the type of the attribute as in the CSV import, then checked as a write would.
    cross join lateral (
        select coalesce(jsonb_object_agg(a.key, coalesce(cv.v, a.value)), '{}') as attrs,
               coalesce(array_agg(format('class %s has no attribute "%s"', k.label, left(a.key, 100)))
                            filter (where k.id is not null and d.code is null), '{}')
               || coalesce(array_agg(format('the value of %s is not valid', d.label))
                               filter (where d.code is not null
                                         and not cmdb.attr_value_ok(d.data_type, d.enum_values, d.ref_class_id,
                                                                    coalesce(cv.v, a.value), d.lookup_list_id)),
                           '{}') as errors
        from jsonb_each(x.attrs) a
        left join cmdb.class_attr_effective d on d.class_id = k.id and d.code = a.key
        cross join lateral (
            select case when jsonb_typeof(a.value) = 'string' and d.data_type in ('int', 'decimal', 'bool', 'json')
                        then cmdb.csv_value(d.data_type, a.value #>> '{}') end as v) cv) av;
    get diagnostics n = row_count;

    -- Owner rules, first that fits by priority: equals and prefix give the organization, org_path a name or a path.
    if exists (select 1 from org_rule where source_id = s.id) then
        with hit as (
            select distinct on (i.record_id) i.record_id, o.match, o.org_id, o.on_existing,
                   nullif(btrim(x.payload #>> string_to_array(o.from_field, '.')), '') as field
            from run_item i
            join source_record x on x.id = i.record_id
            join org_rule o on o.source_id = s.id
             and case o.match
                     when 'equals' then (x.payload #>> string_to_array(o.from_field, '.')) = o.value
                     when 'prefix' then starts_with(x.payload #>> string_to_array(o.from_field, '.'), o.value)
                     else nullif(btrim(x.payload #>> string_to_array(o.from_field, '.')), '') is not null end
            where i.run_id = r.id
            order by i.record_id, o.priority)
        update run_item i set
            org_id = h.org_id,
            org_text = case when h.match = 'org_path' then h.field end,
            org_from = 'rule',
            org_move = h.on_existing = 'move'
        from hit h
        where i.run_id = r.id and i.record_id = h.record_id;
    end if;

    -- A name or a path of an organization, as the `organization` column of the CSV import, among the organizations
    -- the source may read.
    if exists (select 1 from run_item where run_id = r.id and org_text is not null) then
        with recursive tree(id, name, path, shown) as (
            select o.id, o.name, lower(o.name), o.name
            from party.organization_info o
            where o.active
              and (o.parent_id is null
                   or not exists (select 1 from party.organization_info x where x.id = o.parent_id))
            union all
            select o.id, o.name, t.path || '/' || lower(o.name), t.shown || '/' || o.name
            from party.organization_info o join tree t on o.parent_id = t.id where o.active),
        asked as (
            select distinct i.org_text,
                   lower(array_to_string(array(select btrim(p) from unnest(string_to_array(i.org_text, '/')) p),
                                         '/')) as path
            from run_item i where i.run_id = r.id and i.org_text is not null),
        found as (
            select a.org_text,
                   (select array_agg(t.id) from tree t where t.path = a.path) as by_path,
                   (select array_agg(t.id) from tree t where lower(t.name) = lower(a.org_text)) as by_name
            from asked a)
        update run_item i set
            org_id = case when cardinality(f.by_path) = 1 then f.by_path[1]
                          when cardinality(f.by_name) = 1 then f.by_name[1] end,
            messages = i.messages || case
                when cardinality(f.by_path) = 1 or cardinality(f.by_name) = 1 then '{}'::text[]
                when cardinality(f.by_name) > 1 then array[format(
                    'several active organizations are named "%s": give its path from the root', left(i.org_text, 200))]
                else array[format('unknown organization "%s"', left(i.org_text, 200))] end
        from found f
        where i.run_id = r.id and i.org_text = f.org_text;
    end if;

    -- Temporary row counts for the planner of the next steps; a scoped caller does not own the table: autovacuum
    -- does it later.
    if not rights.read_isolated() then
        analyze run_item;
    end if;
    update run set state = 'matching' where id = r.id and state = 'loaded';
    return jsonb_build_object('run_id', r.id, 'state', 'matching', 'items', n);
end $$;

-- Replaces recon.run_items_json of migration 0033: each item has its `result` (what the apply step did). Otherwise
-- the same.
-- A page of the items of run p_run, as the caller sees them: an item or an organization the caller may not read is
-- left out (null), and so are the changes of such an item. Null when the caller may not read the run.
create or replace function run_items_json(p_run bigint, p_action text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = recon, public as $$
    with page as (
        select i.*
        from run_item i
        where i.run_id = p_run and (p_action is null or i.action = p_action)
        order by i.record_id
        limit p_limit + 1 offset p_offset)
    select jsonb_build_object(
        'run_id', r.id, 'limit', p_limit, 'offset', p_offset,
        'more', (select count(*) from page) > p_limit,
        'items', coalesce((
            select jsonb_agg(jsonb_build_object(
                'record_id', p.record_id, 'record_type', x.record_type, 'key', x.external_key,
                'action', p.action, 'status', p.status, 'class_code', p.class_code, 'name', p.name,
                'organization', (select jsonb_build_object('id', o.id, 'name', o.name)
                                 from party.organization_info o where o.id = p.org_id),
                'item', item_ref(p.ci_id),
                'matched_by', p.matched_by,
                'candidates', (select coalesce(jsonb_agg(item_ref(c) order by c), '[]')
                               from unnest(p.candidates) c where item_ref(c) is not null),
                'changes', case when p.ci_id is null or item_ref(p.ci_id) is not null then p.changes end,
                'messages', to_jsonb(p.messages), 'note', p.note, 'result', p.result)
                order by p.record_id)
            from (select * from page order by record_id limit p_limit) p
            join source_record x on x.id = p.record_id), '[]'))
    from run r
    where r.id = p_run
$$;

-- 3. What a record claims ----------------------------------------------------------------------------------------------

-- The fields a record of the run gives its item, as the item stores them: these are the claims of the source. The
-- owner organization only with an owner rule `move` (never move an item without a rule, ADR 0031).
create function claim_fields(i run_item)
returns table (attr text, value jsonb) language sql immutable set search_path = recon, public as $$
    select 'name', to_jsonb(i.name) where i.name is not null
    union all
    select 'lifecycle', to_jsonb(i.lifecycle) where i.lifecycle is not null
    union all
    select 'organization', to_jsonb(i.org_id) where i.org_move and i.org_id is not null
    union all
    select 'attr:' || a.key, a.value from jsonb_each(i.attrs) a where a.value <> 'null'::jsonb
$$;

-- 4. Cutting a run into batches --------------------------------------------------------------------------------------

-- The apply lock: a transaction lock that every batch, the end of an apply, and the job's transaction that matches,
-- plans and starts a run take first. While a run matches and plans, no batch of another run commits: its plan sees
-- every item the other run wrote, or the other run is still applying and start_apply fails (run_one_applying). So two
-- sources cannot create the same item, even when a run ends while another one is matching. Returns true.
create function apply_lock()
returns boolean language sql set search_path = recon, public as $$
    select true from (select pg_advisory_xact_lock(7234880118514021713)) x  -- 'recon.apply'
$$;

-- After the plan, in the same transaction (the job calls it right after plan_run): a run waits at `planned` for a
-- person when its mode is `review` or it is the first run of its source, until approve_run. Otherwise the run is cut
-- into batches of p_size and becomes `applying`: first the items to write (create, update, or unchanged but the source
-- no longer gives a field it claimed), then the items that only get the claims of the source, then the records whose
-- relationships change or may change, then the items seen again whose last_seen_at is older than a day (and that the
-- source may change). Another run that is applying makes it fail (unique_violation, index run_one_applying): the job
-- tries again later. Runs as the run's source. Returns the state and the batches.
create function start_apply(p_run bigint, p_size int)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    s source;
    size int := greatest(1, least(coalesce(p_size, 1000), 10000));
    w int;
    c int;
    l int;
    v int;
begin
    if r.state <> 'planned' then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;
    select * into s from source where id = r.source_id;
    if r.approved_by is null and (r.mode = 'review' or not s.first_run_approved) then
        update run set stop_reason = case
            when not s.first_run_approved then 'the first run of a source waits for an administrator: approve or cancel it'
            else 'the run is in mode review: approve or cancel it' end
        where id = r.id;
        return jsonb_build_object('run_id', r.id, 'state', 'planned', 'waits', true);
    end if;

    update run_item set batch = null, link_batch = null, result = null
    where run_id = r.id and (batch is not null or link_batch is not null or result is not null);

    -- 1. Items to write.
    with todo as (
        select i.record_id, row_number() over (order by i.record_id) - 1 as n
        from run_item i
        where i.run_id = r.id
          and (i.action in ('create', 'update')
               or (i.action = 'unchanged'
                   and exists (select 1 from ci_attr_claim x
                               where x.ci_id = i.ci_id and x.source_id = r.source_id
                                 and not exists (select 1 from claim_fields(i) f where f.attr = x.attr)))))
    update run_item i set batch = 1 + t.n / size
    from todo t
    where i.run_id = r.id and i.record_id = t.record_id;
    select coalesce(max(batch), 0) into w from run_item where run_id = r.id;

    -- 2. Items that only get claims.
    with todo as (
        select i.record_id, row_number() over (order by i.record_id) - 1 as n
        from run_item i
        where i.run_id = r.id and i.action = 'unchanged' and i.batch is null)
    update run_item i set batch = w + 1 + t.n / size
    from todo t
    where i.run_id = r.id and i.record_id = t.record_id;
    select coalesce(max(batch), w) - w into c from run_item where run_id = r.id;

    -- 3. Relationships: records that give links, or gave some before.
    with todo as (
        select i.record_id, row_number() over (order by i.record_id) - 1 as n
        from run_item i
        join source_record x on x.id = i.record_id
        where i.run_id = r.id and i.action in ('create', 'update', 'unchanged')
          and (jsonb_array_length(x.links) > 0
               or exists (select 1 from rel_claim k where k.source_id = r.source_id and k.record_id = i.record_id)))
    update run_item i set link_batch = w + c + 1 + t.n / size
    from todo t
    where i.run_id = r.id and i.record_id = t.record_id;
    select coalesce(max(link_batch), w + c) - w - c into l from run_item where run_id = r.id;

    -- 4. Items seen again, not seen for a day: their last_seen_at moves (no version).
    delete from run_seen where run_id = r.id;
    insert into run_seen (run_id, source_id, ci_id, batch)
    select r.id, r.source_id, t.ci_id, w + c + l + 1 + ((row_number() over (order by t.ci_id) - 1) / size)::int
    from (select distinct x.ci_id
          from source_record x
          join cmdb.ci k on k.id = x.ci_id
          where x.source_id = r.source_id and x.last_seen_run = r.id and x.status = 'matched'
            and k.deleted_at is null and (k.last_seen_at is null or k.last_seen_at < now() - interval '1 day')
            and not exists (select 1 from run_item i
                            where i.run_id = r.id and i.record_id = x.id and i.action in ('create', 'update'))
            and rights.may(k.class_id, 'update') and rights.may_write_org(k.org_id)) t;
    select coalesce(max(batch), w + c + l) - w - c - l into v from run_seen where run_id = r.id;

    update run set
        state = 'applying', applied_batch = 0, heartbeat_at = now(), stop_reason = null,
        batches = jsonb_build_object('size', size, 'write', w, 'claims', c, 'links', l, 'seen', v)
    where id = r.id;
    return jsonb_build_object('run_id', r.id, 'state', 'applying',
                              'batches', jsonb_build_object('write', w, 'claims', c, 'links', l, 'seen', v));
end $$;

-- The kind of batch p_batch of a run cut as b (run.batches): `write`, `claims`, `links` or `seen`.
create function batch_kind(b jsonb, p_batch int)
returns text language sql immutable set search_path = recon, public as $$
    select case when p_batch <= x.w then 'write'
                when p_batch <= x.w + x.c then 'claims'
                when p_batch <= x.w + x.c + x.l then 'links'
                else 'seen' end
    from (select coalesce((b ->> 'write')::int, 0) as w, coalesce((b ->> 'claims')::int, 0) as c,
                 coalesce((b ->> 'links')::int, 0) as l) x
$$;

-- 5. Writing items ---------------------------------------------------------------------------------------------------

-- Write the items of the records p_ids of run r, as the source, in one statement per kind of write. With p_write: create
-- the new items, write the claims, write the winners of the claims to the items, add the identifiers. Without
-- (unchanged items): only the claims. First the item rows are locked, by id (ADR 0030); an item deleted since the plan
-- (or that the source can no longer see) is an error of its record. The source claims exactly the fields its record
-- gives: a field it no longer gives loses its claim. A field another claim wins (set by hand, or a source that ranks
-- before) keeps its value, and the record says so. Any refusal of a trigger stops the statement: apply_batch then
-- takes the records one by one.
create function apply_items(r run, p_ids bigint[], p_write boolean)
returns void language plpgsql set search_path = recon, public as $$
declare
    s source;
    cs bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
    changed uuid[] := '{}';
    idents uuid[] := '{}';
    items uuid[];
begin
    select * into s from source where id = r.source_id;
    perform 1 from cmdb.ci c
    where c.id in (select i.ci_id from run_item i
                   where i.run_id = r.id and i.record_id = any (p_ids) and i.ci_id is not null)
    order by c.id
    for update;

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

    -- The claims of the source: exactly the fields the records give.
    with mine as (
        select i.ci_id, f.attr, f.value
        from run_item i
        cross join lateral claim_fields(i) f
        where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null),
    dropped as (
        delete from ci_attr_claim x
        using run_item i
        where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null
          and x.ci_id = i.ci_id and x.source_id = s.id
          and not exists (select 1 from mine m where m.ci_id = x.ci_id and m.attr = x.attr))
    insert into ci_attr_claim as t (ci_id, attr, source_id, value, observed_at, run_id, org_id, change_set_id)
    select m.ci_id, m.attr, s.id, m.value, now(), r.id, c.org_id, cs
    from mine m
    join cmdb.ci c on c.id = m.ci_id
    on conflict (ci_id, attr, source_id) do update
    set value = excluded.value, observed_at = excluded.observed_at, run_id = excluded.run_id, org_id = excluded.org_id,
        change_set_id = excluded.change_set_id
    where t.value is distinct from excluded.value;

    if p_write then
        -- The winner of each field the sources may claim, where it differs from the item. A name, a lifecycle or an
        -- owner is never emptied; an attribute whose winner is empty is removed. The items are given as an array: a
        -- plain condition on ci_id goes into the view (its window is by item), a join would rank every claim.
        items := array(select i.ci_id from run_item i
                       where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null);
        with win as (
            select w.ci_id, jsonb_object_agg(w.attr, w.value) as v
            from claim_ranked w
            join cmdb.ci c on c.id = w.ci_id
            where w.ci_id = any (items) and w.place = 1
              and (w.attr in ('name', 'lifecycle', 'organization') or w.attr like 'attr:%')
              and (w.attr like 'attr:%' or w.value <> 'null'::jsonb)
              and w.value <> field_value(to_jsonb(c), w.attr)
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
            when i.ci_id = any (changed) or i.ci_id = any (idents) then 'updated'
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
          where w.source_id <> s.id and m.value <> field_value(to_jsonb(c), m.attr)
          group by m.record_id) k
    where i.run_id = r.id and i.record_id = k.record_id;

    -- The records keep their item (the link of the next run) and what happened.
    update source_record x set
        status = case when i.result = 'error' then 'error' else 'matched' end,
        ci_id = i.ci_id,
        matched_by = case when i.action = 'create' and i.result = 'created' then 'created' else x.matched_by end,
        message = left(nullif(array_to_string(i.messages || i.note, '; '), ''), 2000)
    from run_item i
    where i.run_id = r.id and i.record_id = any (p_ids) and x.id = i.record_id;
end $$;

-- 6. Writing relationships -------------------------------------------------------------------------------------------

-- Write the relationships of the records p_ids of run r, as the source. A record gives its links as
-- `[{"rel_type", "to", "to_type", "to_identifier": {"kind", "value"}, "direction"}]`: the other end is the item of the
-- record of this source with the key `to` (and the type `to_type`, when given), or the item with that identifier;
-- `direction` `out` (default: the record's item is the source of the relationship) or `in`. A link that cannot be
-- resolved is a message on its record, which is taken again by the next run; such a record loses no relationship.
-- Otherwise: the relationships the record no longer gives lose the claim of the source, and one that a sync made and no
-- other source claims is deleted (a relationship a person made is never deleted here); the new ones are created; the
-- source claims every one it gives.
create function apply_links(r run, p_ids bigint[])
returns void language plpgsql set search_path = recon, public as $$
declare
    s source;
    want jsonb;
begin
    select * into s from source where id = r.source_id;
    select coalesce(jsonb_agg(jsonb_build_object(
               'record_id', d.record_id, 'rel_type_id', d.rel_type_id, 'sym', d.sym,
               'from_ci', case when d.dir = 'in' then d.target else d.me end,
               'to_ci', case when d.dir = 'in' then d.me else d.target end,
               'error', case
                   when d.rel_type_id is null then format('unknown relationship type "%s"', left(d.rel_type, 100))
                   when d.dir not in ('out', 'in') then 'the direction of a link is "out" or "in"'
                   when d.n = 0 then format('no item is found for the link %s to %s', d.rel_type, left(d.what, 200))
                   when d.n > 1 then format('%s items are found for the link %s to %s', d.n, d.rel_type,
                                            left(d.what, 200))
                   when d.target = d.me then format('the link %s goes to the item itself', d.rel_type) end)), '[]')
    into want
    from (select i.record_id, i.ci_id as me, t.id as rel_type_id, coalesce(t.is_symmetric, false) as sym,
                 l.rel_type, coalesce(l.direction, 'out') as dir, g.n, g.target, g.what
          from run_item i
          join source_record x on x.id = i.record_id
          cross join lateral jsonb_to_recordset(x.links)
              as l(rel_type text, "to" text, to_type text, to_identifier jsonb, direction text)
          left join cmdb.rel_type t on t.code = l.rel_type
          cross join lateral (
              select count(*) as n, (array_agg(z.ci_id))[1] as target,
                     coalesce(l."to", concat_ws(' ', l.to_identifier ->> 'kind', l.to_identifier ->> 'value')) as what
              from (select y.ci_id
                    from source_record y
                    join cmdb.ci c on c.id = y.ci_id and c.deleted_at is null
                    where l."to" is not null and y.source_id = s.id and y.external_key = l."to"
                      and (l.to_type is null or y.record_type = l.to_type)
                    union
                    select d.ci_id
                    from cmdb.identifier_kind k
                    join cmdb.ci_identifier d
                      on d.kind = k.code
                     and d.normalized = cmdb.normalize_identifier(k.normalize, l.to_identifier ->> 'value')
                    join cmdb.ci c on c.id = d.ci_id and c.deleted_at is null
                    where l."to" is null and k.code = l.to_identifier ->> 'kind') z) g
          where i.run_id = r.id and i.record_id = any (p_ids) and i.ci_id is not null
            and i.result is distinct from 'error') d;

    -- Links that cannot be resolved: messages of their record.
    update run_item i set messages = i.messages || e.errors
    from (select w.record_id, array_agg(w.error order by w.error) as errors
          from jsonb_to_recordset(want) as w(record_id bigint, error text)
          where w.error is not null
          group by w.record_id) e
    where i.run_id = r.id and i.record_id = e.record_id;
    update source_record x set status = 'error', message = left(array_to_string(i.messages || i.note, '; '), 2000)
    from run_item i
    where i.run_id = r.id and x.id = i.record_id
      and i.record_id in (select w.record_id from jsonb_to_recordset(want) as w(record_id bigint, error text)
                          where w.error is not null);

    -- Relationships the records (without link errors) no longer give: the claim of the source goes; a relationship a
    -- sync made that no other source claims is deleted.
    with ok_records as (
        select i.record_id
        from run_item i
        where i.run_id = r.id and i.record_id = any (p_ids) and i.ci_id is not null
          and i.result is distinct from 'error'
          and not exists (select 1 from jsonb_to_recordset(want) as w(record_id bigint, error text)
                          where w.record_id = i.record_id and w.error is not null)),
    gone as (
        delete from rel_claim k
        where k.source_id = s.id and k.record_id in (select o.record_id from ok_records o)
          and not exists (
              select 1
              from jsonb_to_recordset(want) as w(record_id bigint, rel_type_id smallint, sym boolean,
                                                 from_ci uuid, to_ci uuid, error text)
              join cmdb.ci_rel y on y.id = k.rel_id and y.rel_type_id = w.rel_type_id and y.deleted_at is null
               and ((y.source_ci_id = w.from_ci and y.target_ci_id = w.to_ci)
                    or (w.sym and y.source_ci_id = w.to_ci and y.target_ci_id = w.from_ci))
              where w.error is null and w.record_id = k.record_id)
        returning k.rel_id)
    update cmdb.ci_rel y set deleted_at = now()
    where y.id in (select g.rel_id from gone g) and y.deleted_at is null
      and not exists (select 1 from rel_claim k where k.rel_id = y.id and k.source_id <> s.id)
      and exists (select 1 from cmdb.ci_rel_history h
                  join cmdb.change_set_info c on c.id = h.change_set_id
                  where h.rel_id = y.id and h.op = 'I' and c.origin = 'sync');

    -- New relationships.
    insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
    select distinct w.rel_type_id, w.from_ci, w.to_ci
    from jsonb_to_recordset(want) as w(rel_type_id smallint, sym boolean, from_ci uuid, to_ci uuid, error text)
    where w.error is null
      and not exists (select 1 from cmdb.ci_rel y
                      where y.rel_type_id = w.rel_type_id and y.deleted_at is null
                        and ((y.source_ci_id = w.from_ci and y.target_ci_id = w.to_ci)
                             or (w.sym and y.source_ci_id = w.to_ci and y.target_ci_id = w.from_ci)));

    -- The source claims every relationship its records give.
    insert into rel_claim as k (rel_id, source_id, last_seen_run, observed_at, record_id)
    select distinct on (y.id) y.id, s.id, r.id, now(), w.record_id
    from jsonb_to_recordset(want) as w(record_id bigint, rel_type_id smallint, sym boolean, from_ci uuid,
                                       to_ci uuid, error text)
    join cmdb.ci_rel y on y.rel_type_id = w.rel_type_id and y.deleted_at is null
     and ((y.source_ci_id = w.from_ci and y.target_ci_id = w.to_ci)
          or (w.sym and y.source_ci_id = w.to_ci and y.target_ci_id = w.from_ci))
    where w.error is null
    order by y.id, w.record_id
    on conflict (rel_id, source_id) do update
    set last_seen_run = excluded.last_seen_run, record_id = excluded.record_id
    where k.last_seen_run is distinct from excluded.last_seen_run or k.record_id is distinct from excluded.record_id;
end $$;

-- 7. The heartbeat of items ------------------------------------------------------------------------------------------

-- Move last_seen_at of the items p_cis to now, when it is older than a day: no version, no history (migration 0002).
-- The rows are locked by id first.
create function apply_seen(p_cis uuid[])
returns void language plpgsql set search_path = recon, public as $$
begin
    perform 1 from cmdb.ci c where c.id = any (p_cis) order by c.id for update;
    update cmdb.ci c set last_seen_at = now()
    where c.id = any (p_cis) and c.deleted_at is null
      and (c.last_seen_at is null or c.last_seen_at < now() - interval '1 day');
end $$;

-- 8. A batch ---------------------------------------------------------------------------------------------------------

-- A record of run r could not be applied (kind `write` or `claims`: its item; `links`: its relationships): the message
-- of the refusal is kept on it, and the next run takes it again.
create function record_failed(r run, p_kind text, p_record bigint, p_message text)
returns void language plpgsql set search_path = recon, public as $$
begin
    update run_item set
        result = case when p_kind = 'links' then result else 'error' end,
        messages = messages || left(case when p_kind = 'links' then 'relationships: ' else '' end || p_message, 500)
    where run_id = r.id and record_id = p_record;
    update source_record x set
        status = 'error',
        ci_id = case when p_kind = 'links' or i.action <> 'create' then i.ci_id end,
        message = left(array_to_string(i.messages || i.note, '; '), 2000)
    from run_item i
    where i.run_id = r.id and i.record_id = p_record and x.id = i.record_id;
end $$;

-- Apply batch p_batch of run p_run (cut by start_apply), as the source, in the transaction the job opened with its
-- set-up statement: cmdb.begin_change (origin `sync`) for the batches that write items and relationships,
-- rights.set_caller for the claims. Once: a batch already applied is skipped, and the batches go in order, so a job
-- that was stopped goes on from the next one and writes nothing twice. With p_one_by_one, the records go one at a
-- time: a refusal (rights CMD03, rules CMD01, uniqueness CMD05, row level security, a constraint, a value) is kept on
-- its record and the others are applied. The change set of the batch is kept in run_change_set, and the run gets its
-- heartbeat. Returns the state of the run and the batch.
create function apply_batch(p_run bigint, p_batch int, p_one_by_one boolean)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    kind text;
    ids bigint[];
    cis uuid[];
    one bigint;
    one_ci uuid;
    failed int := 0;
    cs bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
begin
    perform apply_lock();
    if r.state <> 'applying' then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;
    if p_batch <= r.applied_batch then
        return jsonb_build_object('run_id', r.id, 'state', r.state, 'batch', p_batch, 'skipped', true);
    end if;
    if p_batch <> r.applied_batch + 1 or p_batch > batch_total(r.batches) then
        raise exception 'the next batch of run % is %', r.id, r.applied_batch + 1;
    end if;
    kind := batch_kind(r.batches, p_batch);

    if kind = 'seen' then
        cis := array(select v.ci_id from run_seen v where v.run_id = r.id and v.batch = p_batch order by v.ci_id);
        if not p_one_by_one then
            perform apply_seen(cis);
        else
            foreach one_ci in array cis loop
                begin
                    perform apply_seen(array[one_ci]);
                exception when sqlstate 'CMD01' or sqlstate 'CMD03' or sqlstate 'CMD05' or insufficient_privilege
                               or integrity_constraint_violation or data_exception then
                    failed := failed + 1;  -- only the heartbeat of this item is lost
                end;
            end loop;
        end if;
    else
        ids := array(select i.record_id from run_item i
                     where i.run_id = r.id
                       and case when kind = 'links' then i.link_batch else i.batch end = p_batch
                     order by i.record_id);
        if not p_one_by_one then
            if kind = 'links' then
                perform apply_links(r, ids);
            else
                perform apply_items(r, ids, kind = 'write');
            end if;
        else
            foreach one in array ids loop
                begin
                    if kind = 'links' then
                        perform apply_links(r, array[one]);
                    else
                        perform apply_items(r, array[one], kind = 'write');
                    end if;
                exception when sqlstate 'CMD01' or sqlstate 'CMD03' or sqlstate 'CMD05' or insufficient_privilege
                               or integrity_constraint_violation or data_exception then
                    perform record_failed(r, kind, one, sqlerrm);
                    failed := failed + 1;
                end;
            end loop;
        end if;
    end if;

    if cs is not null then
        insert into run_change_set (run_id, change_set_id, batch) values (r.id, cs, p_batch)
        on conflict (run_id, change_set_id) do nothing;
    end if;
    update run set applied_batch = p_batch, heartbeat_at = now() where id = r.id;
    return jsonb_build_object('run_id', r.id, 'state', r.state, 'batch', p_batch, 'kind', kind, 'failed', failed);
end $$;

-- After the last batch: the run is `done`, with its counts (numbers only): created, updated, applied without a change
-- (`kept`), records with an error of the apply step (`failed`), items seen (`seen`), batches. Returns the state.
create function finish_apply(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    v_counts jsonb;
begin
    perform apply_lock();
    if r.state <> 'applying' then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;
    if r.applied_batch < batch_total(r.batches) then
        raise exception 'run % has batches left to apply', r.id;
    end if;
    select jsonb_build_object(
               'created', count(*) filter (where i.result = 'created'),
               'updated', count(*) filter (where i.result = 'updated'),
               'kept', count(*) filter (where i.result = 'unchanged' and i.action = 'update'),
               'failed', count(*) filter (where i.result = 'error' or x.status = 'error'),
               'seen', (select count(*) from run_seen v where v.run_id = r.id),
               'batches', batch_total(r.batches))
    into v_counts
    from run_item i
    join source_record x on x.id = i.record_id
    where i.run_id = r.id;
    update run set state = 'done', counts = counts || v_counts, ended_at = now(), heartbeat_at = now()
    where id = r.id;
    return jsonb_build_object('run_id', r.id, 'state', 'done', 'counts', r.counts || v_counts);
end $$;

-- 9. Approve and cancel ----------------------------------------------------------------------------------------------

-- May the caller approve or cancel a run of source s? An administrator, or an importer with write access to the
-- organization of the source; only an administrator approves the first run of a source (p_first). Callers without
-- roles are trusted. CMD03 otherwise.
create function check_run_manager(s source, p_first boolean)
returns void language plpgsql stable set search_path = recon, public as $$
declare
    roles text[] := rights.current_roles();
begin
    if roles is not null and not 'admin' = any (roles) then
        if not 'importer' = any (roles) then
            raise exception 'only an administrator or an importer approves or cancels a run' using errcode = 'CMD03';
        end if;
        if p_first then
            raise exception 'only an administrator approves the first run of a source' using errcode = 'CMD03';
        end if;
    end if;
    if not rights.may_write_org(s.org_id) then
        raise exception 'you have no write access to the organization of this source' using errcode = 'CMD03';
    end if;
end $$;

-- A person approves a planned run (it waits: mode review, or the first run of its source). The run goes back to
-- `loaded` and its job is added: it is planned again (data may have moved) and applied. Approving the first run of a
-- source marks the source (first_run_approved, in its history). Returns the run; null when the caller may not read
-- it (or it does not exist).
create function approve_run(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run;
    s source;
begin
    select * into r from run where id = p_run for update;
    if not found then
        return null;
    end if;
    select * into s from source where id = r.source_id;
    perform check_run_manager(s, not s.first_run_approved);
    if r.state <> 'planned' then
        raise exception 'the run is %: only a planned run can be approved', r.state using errcode = 'CMD01';
    end if;
    update run set state = 'loaded', approved_by = current_actor(), approved_at = now(), stop_reason = null
    where id = r.id;
    if not s.first_run_approved then
        update source set first_run_approved = true where id = s.id;
    end if;
    -- The job holds the run id only: jobs are read by every role (ADR 0017).
    insert into jobs.job (kind, payload, created_by)
    values ('recon.run', jsonb_build_object('run_id', r.id), current_actor());
    return run_json(r.id);
end $$;

-- A person gives up a run that is not finished. Nothing more of it is applied: a run that is applying stops after
-- the batch it writes, and what was applied stays (the next run takes its records again). The records of an open run
-- are dropped. Returns the run; null when the caller may not read it (or it does not exist).
create function cancel_run(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run;
    s source;
begin
    select * into r from run where id = p_run for update;
    if not found then
        return null;
    end if;
    select * into s from source where id = r.source_id;
    perform check_run_manager(s, false);
    if r.state not in ('open', 'loaded', 'matching', 'planned', 'applying', 'held') then
        raise exception 'the run is %: it cannot be cancelled', r.state using errcode = 'CMD01';
    end if;
    delete from run_record where run_id = r.id;
    update run set
        state = 'cancelled', ended_at = now(), stop_reason = null,
        message = case when r.state = 'applying'
                       then format('cancelled by %s after %s of %s batches: what was applied stays', current_actor(),
                                   r.applied_batch, batch_total(r.batches))
                       else 'cancelled by ' || current_actor() end
    where id = r.id;
    return run_json(r.id);
end $$;

-- 10. What cairn_scoped may touch ------------------------------------------------------------------------------------

-- The change sets and the heartbeat items of a run: as the run (the sources whose organization the caller may write).
-- Relationship claims: those of the relationships the caller may read; the apply step writes them as the source.
grant select, insert on run_change_set to cairn_scoped;
grant select, insert, delete on run_seen to cairn_scoped;
grant insert, update, delete on rel_claim to cairn_scoped;

alter table run_change_set enable row level security;
create policy run_change_set_scoped on run_change_set to cairn_scoped
    using (exists (select 1 from run r where r.id = run_change_set.run_id))
    with check (exists (select 1 from run r where r.id = run_change_set.run_id));

alter table run_seen enable row level security;
create policy run_seen_scoped on run_seen to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = run_seen.source_id and s.org_id = any ((select rights.write_orgs())::uuid[])))
    with check (exists (select 1 from source s
                        where s.id = run_seen.source_id and s.org_id = any ((select rights.write_orgs())::uuid[])));

drop policy rel_claim_scoped on rel_claim;
create policy rel_claim_scoped on rel_claim to cairn_scoped
    using (exists (select 1 from cmdb.ci_rel r where r.id = rel_id))
    with check (exists (select 1 from cmdb.ci_rel r where r.id = rel_id));
