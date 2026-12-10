-- Reconciliation, step 6: missing and stale records, and the safety stop (roadmap 4.3, ADR 0032), in the schema
-- `recon`.
--
-- - Missing. Only a full run (`run.is_full`) says that a record is missing: a record of the run's types (every type
--   when the run names none) that the run did not send. Each full run without it adds 1 to
--   `source_record.missing_runs`; a run that sends it again puts it back to 0. When the count reaches
--   `source.missing_grace_runs`, the missing step of the run acts (in batches, as the source, origin `sync`):
--   1. the claims and relationship claims of this source on the item go, and each field takes the winner of the
--      claims left (another source may win now); a relationship a sync made that no other source claims is deleted;
--   2. when a sync created the item and no other source still sees it (a record of another source, or a claim of
--      another source), the policy of the source applies: `nothing` (no change), `mark` (the record is `gone`: the
--      item page says "not seen since"), `retire` (lifecycle `retired`, through the transition rules) or `delete`
--      (a soft delete, which can be restored);
--   3. an item a person created, or that another source still sees, only loses the claims of this source.
--   With read isolation, a run that cannot see the records of every other source (they are of organizations it may
--   not write) never retires or deletes: `retire` and `delete` then act as 3.
--   The record keeps the run that dropped its claims (`dropped_run`): the next run that sends it again takes it again
--   (prepare_run), and it gets its claims back. An item that a sync deleted is restored (`cmdb.restore_ci`, as the
--   source); an item that a person deleted is not: the record becomes `suppressed` and waits in the review queue
--   (match_deleted).
-- - Stale. For a source that never sends a full list: a record not seen for `stale_after_hours` counts as missing at
--   once (no grace), checked only inside a run of that source that is applied. A source that stops sending never
--   retires anything: a daily job (`recon_check_silent`) only notes "no successful run since ..." (`source_silence`).
-- - The safety stop, after the plan and before any write: the first run of a source; a run in mode `review`; a run
--   with no record; more missing records than `stop_missing_pct` of the source's live records; more creates or updates
--   than `stop_create_pct` or `stop_update_pct` of the records known before the run; a full run with fewer records
--   than `stop_min_records_pct` of the last full run that was applied. Then the whole run waits for a person in
--   `planned`, with every reason in `stop_reason`, and nothing is written (not even the counters of missing
--   records). An administrator, or an importer with write access to the source's organization, approves it (only an
--   administrator approves the first run): it is planned again and applied without the stop. The state `planned` with
--   a `stop_reason` is the "held" state of the design (ADR 0032 says why the state `held` is not used).
-- - The heartbeat batch of a run (cmdb.ci.last_seen_at) opens no change set of its own when the run has the change set
--   that opened it: a daily run that changes nothing leaves no empty change set.
--
-- Replaces (each from its latest definition): recon.prepare_run, recon.start_apply, recon.batch_total,
-- recon.batch_kind, recon.apply_items, recon.record_failed, recon.apply_batch and recon.finish_apply of migration 0035;
-- recon.review_page of migration 0033; recon.source_json of migration 0032.
--
-- No function here is SECURITY DEFINER: everything runs as the caller (the run as its source).
--
-- Undo: drop the functions match_deleted, apply_missing and check_silent_sources; create the functions above again
-- from the migrations they replace; drop the table source_silence and delete the schedule `recon_check_silent`; drop
-- the index source_record_suppressed, the column dropped_run of recon.source_record and the columns restore,
-- missing_runs and missing_policy of recon.run_item; put back the check of run_item.action of migration 0033 (after
-- deleting the rows with the action `missing`). Items retired, deleted or restored by runs stay as they are.

set local search_path = recon, public;

-- 1. What records and the work rows of a run keep -------------------------------------------------------------------

alter table source_record add column dropped_run bigint references run;
comment on column source_record.missing_runs is 'Full runs in a row without the record (0 when the last run sent it)';
comment on column source_record.dropped_run is
    'The run that removed the claims of the record when it was missing; the next run that sends it takes it again';

alter table run_item add column restore boolean not null default false;
alter table run_item add column missing_runs int;
alter table run_item add column missing_policy text
    check (missing_policy in ('nothing', 'mark', 'retire', 'delete', 'claims'));
comment on column run_item.restore is
    'The item of the record was deleted by a sync when it was missing: it is restored';
comment on column run_item.missing_runs is
    'A record the run did not send (or stale): the count of full runs without it, with this one; null for the others';
comment on column run_item.missing_policy is
    'What the missing step does: the policy of the source (nothing, mark, retire, delete), or `claims` (the item only '
    'loses the claims of the source); null before the grace is over';

alter table run_item drop constraint run_item_action_check;
alter table run_item add constraint run_item_action_check
    check (action in ('create', 'update', 'unchanged', 'link', 'retire', 'delete', 'missing', 'review', 'error',
                      'skip'));

-- The review queue also holds the records whose item a person deleted.
create index source_record_suppressed on source_record (source_id, id) where status = 'suppressed' and decision is null;

-- Sources with no successful run for a while (the daily check). Only a note for people: nothing acts on it.
create table source_silence (
    source_id  smallint primary key references source,
    since      timestamptz not null,
    checked_at timestamptz not null default now()
);
comment on table source_silence is
    'Sources with no successful run since `since` (a daily check, ADR 0032); a note only: nothing is retired';
comment on column source_silence.since is
    'The end of the last run of the source that was applied, or when it was added';

-- 2. Functions of earlier steps, written again in full --------------------------------------------------------------

-- Replaces recon.batch_total of migration 0035: the batches of the missing step count too. Otherwise the same.
-- The number of batches of a run, every kind together (run.batches).
create or replace function batch_total(b jsonb)
returns int language sql immutable set search_path = recon, public as $$
    select coalesce((b ->> 'write')::int, 0) + coalesce((b ->> 'claims')::int, 0) + coalesce((b ->> 'links')::int, 0)
           + coalesce((b ->> 'missing')::int, 0) + coalesce((b ->> 'seen')::int, 0)
$$;

-- Replaces recon.batch_kind of migration 0035: the batches of the missing step come after the links. Otherwise the
-- same.
-- The kind of batch p_batch of a run cut as b (run.batches): `write`, `claims`, `links`, `missing` or `seen`.
create or replace function batch_kind(b jsonb, p_batch int)
returns text language sql immutable set search_path = recon, public as $$
    select case when p_batch <= x.w then 'write'
                when p_batch <= x.w + x.c then 'claims'
                when p_batch <= x.w + x.c + x.l then 'links'
                when p_batch <= x.w + x.c + x.l + x.m then 'missing'
                else 'seen' end
    from (select coalesce((b ->> 'write')::int, 0) as w, coalesce((b ->> 'claims')::int, 0) as c,
                 coalesce((b ->> 'links')::int, 0) as l, coalesce((b ->> 'missing')::int, 0) as m) x
$$;

-- Replaces recon.prepare_run of migration 0035: a record that lost its claims when it was missing (dropped_run) and a
-- record whose item a person deleted (suppressed, no decision) are taken again. Otherwise the same.
-- Step 1 of the job `recon.run`: fill run_item with the records of the run that need work, mapped. A record that did
-- not change, keeps its mapping and is linked to a live item is left out: its item already holds what it says. Taken:
-- a record that is new or changed in this run, whose mapping changed, that is not settled (new, error, unmatched,
-- ambiguous, conflict), that has a new decision of a person, whose item is gone (or hidden from the source), whose
-- last run was never applied (cancelled or failed after it planned the record: its plan is lost), that lost its
-- claims when it was missing (dropped_run), or whose item a person deleted and that waits in the review queue. Then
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
               or x.dropped_run is not null
               or (x.status = 'suppressed' and x.decision is null)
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

-- 3. Items deleted, seen again ---------------------------------------------------------------------------------------

-- Step 2b of the job, right after match_run (same transaction): a record of the run whose item is deleted, and that no
-- rule matched to another live item. When the last version of the item is a sync (it deleted the item when the record
-- was missing), the record matches it again and the item will be restored (`restore`, an update in start_apply).
-- Otherwise a person deleted it: the item is not brought back; the record is `suppressed` (it keeps its item, with no
-- candidate to link) and waits in the review queue (a person links it to an item, creates a new one, or ignores it). Runs as the run's source. Safe to run
-- again. Returns the counts.
create function match_deleted(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    restored bigint;
    suppressed bigint;
begin
    if r.state <> 'matching' then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;
    with gone as (
        select i.record_id, c.id as ci_id,
               exists (select 1 from cmdb.ci_history h
                       join cmdb.change_set_info k on k.id = h.change_set_id
                       where h.ci_id = c.id and h.row_version = c.row_version and k.origin = 'sync') as by_sync
        from run_item i
        join cmdb.ci c on c.id = i.prev_ci_id
        where i.run_id = r.id and i.status is null and c.deleted_at is not null)
    update run_item i set
        ci_id = g.ci_id,
        candidates = case when g.by_sync then array[g.ci_id] else '{}' end,
        status = case when g.by_sync then 'matched' else 'suppressed' end,
        matched_by = case when g.by_sync then 'sticky' end,
        restore = g.by_sync,
        note = case when g.by_sync
                    then 'seen again: the item a sync deleted when the record was missing is restored'
                    else 'a person deleted the item of this record: link the record to an item, create a new item, '
                         'or ignore it' end
    from gone g
    where i.run_id = r.id and i.record_id = g.record_id;
    select count(*) filter (where restore), count(*) filter (where status = 'suppressed' and matched_by is null)
    into restored, suppressed
    from run_item where run_id = r.id;
    return jsonb_build_object('run_id', r.id, 'state', r.state, 'restore', restored, 'suppressed', suppressed);
end $$;

-- 4. The missing records and the safety stop -------------------------------------------------------------------------

-- Replaces recon.start_apply of migration 0035: before it cuts the run into batches, it plans the restore of items a
-- sync deleted, the records the run no longer sees (missing, stale) and the safety stop; the missing step gets its
-- batches, after the relationships. Otherwise the same.
-- After the plan, in the same transaction (the job calls it right after plan_run):
-- 1. An item a sync deleted, seen again (match_deleted), is an update that restores it: it needs the right `delete`
--    on the class and write access to the item's organization.
-- 2. The records the run no longer sees get a work row with the action `missing` (or `retire`, `delete`): for a full
--    run, the records of its types it did not send; for another run of a source with `stale_after_hours`, the records
--    not seen for that long. A full run counts one more run without the record; when the count reaches the grace (a
--    stale record at once), the row says what the missing step will do (missing_policy). Retire and delete need the
--    rights of the source on the item (class right, write scope), else the row is an error.
-- 3. The counts of the plan, with the missing records.
-- 4. The safety stop, unless a person approved the run: the run waits at `planned` with every reason in
--    stop_reason, and nothing is written.
-- 5. Otherwise the counters of the records move (0 for the records the run sent, the new count for the missing ones)
--    and the run is cut into batches of p_size and becomes `applying`: first the items to write (create, update, or
--    unchanged but the source no longer gives a field it claimed), then the items that only get the claims of the
--    source, then the records whose relationships change or may change, then the missing records whose grace is over,
--    then the items seen again whose last_seen_at is older than a day (and that the source may change). Another run
--    that is applying makes it fail (unique_violation, index run_one_applying): the job tries again later. Runs as the
--    run's source. Returns the state and the batches.
create or replace function start_apply(p_run bigint, p_size int)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    s source;
    size int := greatest(1, least(coalesce(p_size, 1000), 10000));
    w int;
    c int;
    l int;
    m int;
    v int;
    by_action jsonb;
    v_counts jsonb;
    seen bigint;
    live bigint;
    known bigint;
    missing bigint;
    last_good bigint;
    stops text[] := '{}';
    blind boolean;
begin
    if r.state <> 'planned' then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;
    select * into s from source where id = r.source_id;

    -- 1. Items a sync deleted, seen again: restored by the update.
    update run_item i set
        action = case when k.allowed then 'update' else 'error' end,
        status = case when k.allowed then i.status else 'error' end,
        changes = case when k.allowed then coalesce(i.changes, '{}') || '{"deleted": [true, false]}'::jsonb
                       else i.changes end,
        messages = case when k.allowed then i.messages
                        else i.messages || 'the source may not restore this item: it needs the right to delete items '
                                           'of its class and write access to its organization'::text end
    from (select x.record_id,
                 rights.may(c.class_id, 'delete') and (rights.scope_all() or rights.may_write_org(c.org_id)) as allowed
          from run_item x
          join cmdb.ci c on c.id = x.ci_id
          where x.run_id = r.id and x.restore and x.action in ('update', 'unchanged')) k
    where i.run_id = r.id and i.record_id = k.record_id;

    -- 2. The records the run no longer sees.
    -- With read isolation, the run sees only the records of the sources whose organization it may write: when another
    -- source's records are hidden from it, it cannot know that no other source sees an item, and never retires or
    -- deletes one (its claims still go).
    blind := coalesce(current_setting('cairn.read_isolated', true), '') = 'on' and not rights.scope_all()
             and exists (select 1 from source o
                         where o.id <> s.id and o.kind <> 'manual'
                           and not coalesce(o.org_id = any ((select rights.write_orgs())::uuid[]), false));
    delete from run_item where run_id = r.id and missing_runs is not null;
    insert into run_item (run_id, record_id, source_id, class_code, class_id, name, prev_ci_id, ci_id, action,
                          missing_runs, missing_policy, note)
    with gone as (
        select x.id, x.class_code, x.name, x.ci_id,
               case when r.is_full then x.missing_runs + 1 else x.missing_runs end as runs,
               not r.is_full or x.missing_runs + 1 >= s.missing_grace_runs as acts
        from source_record x
        where x.source_id = s.id and x.last_seen_run <> r.id and x.dropped_run is null
          and case when r.is_full then cardinality(r.record_types) = 0 or x.record_type = any (r.record_types)
                   else s.stale_after_hours is not null
                        and x.last_seen_at < now() - make_interval(hours => s.stale_after_hours) end),
    judged as (
        select g.*, c.id as item, c.class_id,
               case when not g.acts then null
                    when s.on_missing = 'nothing' then 'nothing'
                    when c.id is not null and c.deleted_at is null
                         -- a sync created the item
                         and exists (select 1 from cmdb.ci_history h
                                     join cmdb.change_set_info k on k.id = h.change_set_id
                                     where h.ci_id = c.id and h.op = 'I' and k.origin = 'sync')
                         -- no other source still sees it: no live record, no claim of another source
                         and not exists (select 1 from source_record y
                                         where y.ci_id = c.id and y.id <> g.id and y.dropped_run is null
                                           and (y.source_id <> s.id or y.last_seen_run = r.id))
                         and not exists (select 1 from ci_attr_claim k join source o on o.id = k.source_id
                                         where k.ci_id = c.id and k.source_id <> s.id and o.kind <> 'manual')
                         and not (blind and s.on_missing in ('retire', 'delete'))
                    then s.on_missing
                    else 'claims' end as policy
        from gone g
        left join cmdb.ci c on c.id = g.ci_id)
    select r.id, j.id, s.id, j.class_code, j.class_id, j.name, j.ci_id, j.item,
           case j.policy when 'retire' then 'retire' when 'delete' then 'delete' else 'missing' end,
           j.runs, j.policy,
           case when j.policy is null
                    then format('not in this full run: %s of %s full runs without it before it counts as missing',
                                j.runs, s.missing_grace_runs)
                else concat(case when r.is_full then format('missing from %s full runs', j.runs)
                                 else format('not seen for more than %s hours', s.stale_after_hours) end,
                            ': the values of this source are removed',
                            case when j.item is null then ''
                                 else case j.policy
                                          when 'nothing' then '; the item stays as it is (this source does nothing)'
                                          when 'mark' then '; the item is marked as not seen by this source'
                                          when 'retire' then '; the item is retired'
                                          when 'delete' then '; the item is deleted (it can be restored)'
                                          else '; the item stays: a person made it, or another source still sees it'
                                               || case when blind and s.on_missing in ('retire', 'delete')
                                                       then ' (or may: the sources of other organizations are hidden '
                                                            'from this run)'
                                                       else '' end
                                      end end) end
    from judged j;

    -- Retire and delete need the rights of the source on the item, as any other write.
    update run_item i set action = 'error',
        messages = i.messages || case
            when not rights.may(i.class_id, case when i.missing_policy = 'retire' then 'update' else 'delete' end)
                then format('the roles of the source do not allow %s items of class %s',
                            case when i.missing_policy = 'retire' then 'retiring' else 'deleting' end, k.label)
            else 'the source has no write access to the organization of this item' end
    from cmdb.ci_class k, cmdb.ci c
    where i.run_id = r.id and i.missing_policy in ('retire', 'delete') and k.id = i.class_id and c.id = i.ci_id
      and (not rights.may(i.class_id, case when i.missing_policy = 'retire' then 'update' else 'delete' end)
           or not (rights.scope_all() or rights.may_write_org(c.org_id)));

    -- 3. The counts of the plan: every action, the missing records among them.
    select coalesce(jsonb_object_agg(x.action, x.n), '{}') into by_action
    from (select action, count(*) as n from run_item where run_id = r.id group by action) x;
    seen := coalesce((r.counts ->> 'records')::bigint, 0);
    select count(*) into missing from run_item where run_id = r.id and missing_runs is not null;
    v_counts := r.counts
                || jsonb_build_object('create', 0, 'update', 0, 'unchanged', 0, 'review', 0, 'error', 0, 'skip', 0,
                                      'retire', 0, 'delete', 0)
                || by_action
                || jsonb_build_object(
                       'unchanged', coalesce((by_action ->> 'unchanged')::bigint, 0) + seen
                                    - coalesce((r.counts ->> 'processed')::bigint, 0),
                       'missing', missing,
                       'gone', (select count(*) from run_item where run_id = r.id and missing_policy is not null));
    update run set counts = v_counts where id = r.id;

    -- 4. The safety stop.
    if r.approved_by is null then
        select count(*) filter (where x.first_seen_run <> r.id),
               count(*) filter (where not r.is_full or cardinality(r.record_types) = 0
                                      or x.record_type = any (r.record_types))
        into known, live
        from source_record x
        where x.source_id = s.id and x.dropped_run is null;
        select (g.counts ->> 'records')::bigint into last_good
        from run g
        where g.source_id = s.id and g.id < r.id and g.state = 'done' and g.is_full
        order by g.id desc
        limit 1;
        if not s.first_run_approved then
            stops := stops || 'the first run of a source waits for an administrator: approve or cancel it'::text;
        end if;
        if r.mode = 'review' then
            stops := stops || 'the run is in mode review: approve or cancel it'::text;
        end if;
        if seen = 0 then
            stops := stops || 'the run has no records'::text;
        end if;
        if s.stop_missing_pct is not null and missing > 0 and missing * 100 > s.stop_missing_pct * live then
            stops := stops || format('%s of %s records are missing, more than %s%%', missing, live,
                                     s.stop_missing_pct);
        end if;
        if r.is_full and s.stop_min_records_pct is not null and last_good > 0
           and seen * 100 < s.stop_min_records_pct * last_good then
            stops := stops || format('the run has %s records, fewer than %s%% of the %s records of the last full run',
                                     seen, s.stop_min_records_pct, last_good);
        end if;
        if s.stop_create_pct is not null
           and (v_counts ->> 'create')::bigint * 100 > s.stop_create_pct * greatest(known, 1) then
            stops := stops || format('%s items to create, more than %s%% of the %s records known before the run',
                                     v_counts ->> 'create', s.stop_create_pct, known);
        end if;
        if s.stop_update_pct is not null
           and (v_counts ->> 'update')::bigint * 100 > s.stop_update_pct * greatest(known, 1) then
            stops := stops || format('%s items to update, more than %s%% of the %s records known before the run',
                                     v_counts ->> 'update', s.stop_update_pct, known);
        end if;
        if cardinality(stops) > 0 then
            update run set stop_reason = left(array_to_string(stops, '; '), 2000) where id = r.id;
            return jsonb_build_object('run_id', r.id, 'state', 'planned', 'waits', true);
        end if;
    end if;

    -- 5. The records whose item may not be restored are errors, the counters of missing records move, then the
    --    batches.
    update source_record x set status = 'error', message = left(array_to_string(i.messages || i.note, '; '), 2000)
    from run_item i
    where i.run_id = r.id and i.restore and i.action = 'error' and x.id = i.record_id;
    update source_record x set missing_runs = 0
    where x.source_id = s.id and x.last_seen_run = r.id and x.missing_runs <> 0;
    update source_record x set missing_runs = i.missing_runs
    from run_item i
    where i.run_id = r.id and i.missing_runs is not null and x.id = i.record_id and x.missing_runs <> i.missing_runs;

    update run_item set batch = null, link_batch = null, result = null
    where run_id = r.id and (batch is not null or link_batch is not null or result is not null);

    -- 5.1 Items to write.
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

    -- 5.2 Items that only get claims.
    with todo as (
        select i.record_id, row_number() over (order by i.record_id) - 1 as n
        from run_item i
        where i.run_id = r.id and i.action = 'unchanged' and i.batch is null)
    update run_item i set batch = w + 1 + t.n / size
    from todo t
    where i.run_id = r.id and i.record_id = t.record_id;
    select coalesce(max(batch), w) - w into c from run_item where run_id = r.id;

    -- 5.3 Relationships: records that give links, or gave some before.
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

    -- 5.4 Missing records whose grace is over.
    with todo as (
        select i.record_id, row_number() over (order by i.record_id) - 1 as n
        from run_item i
        where i.run_id = r.id and i.missing_policy is not null and i.action in ('missing', 'retire', 'delete'))
    update run_item i set batch = w + c + l + 1 + t.n / size
    from todo t
    where i.run_id = r.id and i.record_id = t.record_id;
    select coalesce(max(batch), w + c + l) - w - c - l into m
    from run_item where run_id = r.id and missing_runs is not null;

    -- 5.5 Items seen again, not seen for a day: their last_seen_at moves (no version).
    delete from run_seen where run_id = r.id;
    insert into run_seen (run_id, source_id, ci_id, batch)
    select r.id, r.source_id, t.ci_id, w + c + l + m + 1 + ((row_number() over (order by t.ci_id) - 1) / size)::int
    from (select distinct x.ci_id
          from source_record x
          join cmdb.ci k on k.id = x.ci_id
          where x.source_id = r.source_id and x.last_seen_run = r.id and x.status = 'matched'
            and k.deleted_at is null and (k.last_seen_at is null or k.last_seen_at < now() - interval '1 day')
            and not exists (select 1 from run_item i
                            where i.run_id = r.id and i.record_id = x.id and i.action in ('create', 'update'))
            and rights.may(k.class_id, 'update') and rights.may_write_org(k.org_id)) t;
    select coalesce(max(batch), w + c + l + m) - w - c - l - m into v from run_seen where run_id = r.id;

    update run set
        state = 'applying', applied_batch = 0, heartbeat_at = now(), stop_reason = null,
        batches = jsonb_build_object('size', size, 'write', w, 'claims', c, 'links', l, 'missing', m, 'seen', v)
    where id = r.id;
    return jsonb_build_object('run_id', r.id, 'state', 'applying',
                              'batches', jsonb_build_object('write', w, 'claims', c, 'links', l, 'missing', m,
                                                            'seen', v));
end $$;

-- 5. The missing step ------------------------------------------------------------------------------------------------

-- Apply the missing records p_ids of run r whose grace is over (start_apply gave them their missing_policy), as the
-- source, in one statement per kind of write. The item rows are locked first, by id. Then:
-- 1. the claims of the source on the items go (unless another record of the source that the run sent gives the same
--    item), and so do the relationship claims of the records; a relationship a sync made that no other source claims
--    is deleted (one a person made never is);
-- 2. each field of a live item takes the winner of the claims left (another source or a person may win now);
-- 3. the policy: `retire` sets the lifecycle `retired` (the transition rules apply), `delete` deletes the item (soft
--    delete: it can be restored); `nothing`, `mark` and `claims` change nothing more;
-- 4. the records keep the run that dropped their claims; their status is `gone` (except with `nothing`).
-- A refusal of a trigger stops the statement: apply_batch then takes the records one by one.
create function apply_missing(r run, p_ids bigint[])
returns void language plpgsql set search_path = recon, public as $$
declare
    s source;
    items uuid[];
begin
    select * into s from source where id = r.source_id;
    perform 1 from cmdb.ci c
    where c.id in (select i.ci_id from run_item i
                   where i.run_id = r.id and i.record_id = any (p_ids) and i.ci_id is not null)
    order by c.id
    for update;

    -- 1. Claims and relationship claims.
    delete from ci_attr_claim x
    using run_item i
    where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null
      and x.ci_id = i.ci_id and x.source_id = s.id
      and not exists (select 1 from source_record y
                      where y.source_id = s.id and y.ci_id = i.ci_id and y.id <> i.record_id
                        and y.last_seen_run = r.id);
    with gone as (
        delete from rel_claim k
        where k.source_id = s.id
          and k.record_id in (select i.record_id from run_item i
                              where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null)
        returning k.rel_id)
    update cmdb.ci_rel y set deleted_at = now()
    where y.id in (select g.rel_id from gone g) and y.deleted_at is null
      and not exists (select 1 from rel_claim k where k.rel_id = y.id and k.source_id <> s.id)
      and exists (select 1 from cmdb.ci_rel_history h
                  join cmdb.change_set_info c on c.id = h.change_set_id
                  where h.rel_id = y.id and h.op = 'I' and c.origin = 'sync');

    -- 2. The winners of the claims left, where they differ from the item (as apply_items: a name, a lifecycle or an
    --    owner is never emptied). The items are given as an array (see apply_items).
    items := array(select i.ci_id from run_item i
                   where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null and i.ci_id is not null);
    with win as (
        select w.ci_id, jsonb_object_agg(w.attr, w.value) as v
        from claim_ranked w
        join cmdb.ci c on c.id = w.ci_id
        where w.ci_id = any (items) and w.place = 1 and c.deleted_at is null
          and (w.attr in ('name', 'lifecycle', 'organization') or w.attr like 'attr:%')
          and (w.attr like 'attr:%' or w.value <> 'null'::jsonb)
          and w.value <> field_value(to_jsonb(c), w.attr)
        group by w.ci_id)
    update cmdb.ci c set
        name = coalesce(w.v ->> 'name', c.name),
        lifecycle = coalesce(w.v ->> 'lifecycle', c.lifecycle),
        org_id = coalesce((w.v ->> 'organization')::uuid, c.org_id),
        attrs = (c.attrs - array(select substr(e.key, 6) from jsonb_each(w.v) e
                                 where e.key like 'attr:%' and e.value = 'null'::jsonb))
                || coalesce((select jsonb_object_agg(substr(e.key, 6), e.value) from jsonb_each(w.v) e
                             where e.key like 'attr:%' and e.value <> 'null'::jsonb), '{}')
    from win w
    where c.id = w.ci_id;

    -- 3. The policy of the source.
    update cmdb.ci c set lifecycle = 'retired'
    from run_item i
    where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null and i.missing_policy = 'retire'
      and c.id = i.ci_id and c.deleted_at is null and c.lifecycle <> 'retired';
    update cmdb.ci c set deleted_at = now()
    from run_item i
    where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null and i.missing_policy = 'delete'
      and c.id = i.ci_id and c.deleted_at is null;

    -- 4. What the records keep.
    update run_item i set
        result = case i.missing_policy when 'retire' then 'retired' when 'delete' then 'deleted' else 'gone' end
    where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null;
    update source_record x set
        status = case when i.missing_policy = 'nothing' then x.status else 'gone' end,
        dropped_run = r.id,
        message = left(i.note, 2000)
    from run_item i
    where i.run_id = r.id and i.record_id = any (p_ids) and x.id = i.record_id and i.result <> 'error';
end $$;

-- 6. Applying a batch ------------------------------------------------------------------------------------------------

-- Replaces recon.apply_items of migration 0035: an item a sync deleted, seen again, is restored first
-- (cmdb.restore_ci, as the source; its result is `updated`), and a record applied without an error no longer counts
-- as dropped. Otherwise the same.
-- Write the items of the records p_ids of run r, as the source, in one statement per kind of write. With p_write: create
-- the new items, write the claims, write the winners of the claims to the items, add the identifiers. Without
-- (unchanged items): only the claims. First the item rows are locked, by id (ADR 0030); an item deleted since the plan
-- (or that the source can no longer see) is an error of its record. The source claims exactly the fields its record
-- gives: a field it no longer gives loses its claim. A field another claim wins (set by hand, or a source that ranks
-- before) keeps its value, and the record says so. Any refusal of a trigger stops the statement: apply_batch then
-- takes the records one by one.
create or replace function apply_items(r run, p_ids bigint[], p_write boolean)
returns void language plpgsql set search_path = recon, public as $$
declare
    s source;
    cs bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
    changed uuid[] := '{}';
    idents uuid[] := '{}';
    items uuid[];
    one uuid;
begin
    select * into s from source where id = r.source_id;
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
          where w.source_id <> s.id and m.value <> field_value(to_jsonb(c), m.attr)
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

-- Replaces recon.record_failed of migration 0035: a missing record that could not be applied (kind `missing`) keeps
-- its status and only gets the message; the next full run tries again. Otherwise the same.
-- A record of run r could not be applied (kind `write` or `claims`: its item; `links`: its relationships; `missing`:
-- the missing step): the message of the refusal is kept on it, and the next run takes it again.
create or replace function record_failed(r run, p_kind text, p_record bigint, p_message text)
returns void language plpgsql set search_path = recon, public as $$
begin
    if p_kind = 'missing' then
        update run_item set result = 'error', messages = messages || left(p_message, 500)
        where run_id = r.id and record_id = p_record;
        update source_record set message = left(p_message, 2000) where id = p_record;
        return;
    end if;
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

-- Replaces recon.apply_batch of migration 0035: the batches of the missing step (apply_missing), and a heartbeat batch
-- without a change set of its own uses the change set that opened the run. Otherwise the same.

-- Apply batch p_batch of run p_run (cut by start_apply), as the source, in the transaction the job opened with its
-- set-up statement: cmdb.begin_change (origin `sync`) for the batches that write items and relationships,
-- rights.set_caller for the claims. Once: a batch already applied is skipped, and the batches go in order, so a job
-- that was stopped goes on from the next one and writes nothing twice. With p_one_by_one, the records go one at a
-- time: a refusal (rights CMD03, rules CMD01, uniqueness CMD05, row level security, a constraint, a value) is kept on
-- its record and the others are applied. The change set of the batch is kept in run_change_set, and the run gets its
-- heartbeat. Returns the state of the run and the batch.
create or replace function apply_batch(p_run bigint, p_batch int, p_one_by_one boolean)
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
        -- The heartbeat writes no version (migration 0002), but the history trigger of cmdb.ci needs a change set:
        -- when the job opened none for this batch, the change set that opened the run stands for it. No row points
        -- to it, so a run that changes nothing leaves no empty change set of its own.
        if cs is null and r.change_set_id is not null then
            perform set_config('cmdb.change_set_id', r.change_set_id::text, true);
        end if;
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
            elsif kind = 'missing' then
                perform apply_missing(r, ids);
            else
                perform apply_items(r, ids, kind = 'write');
            end if;
        else
            foreach one in array ids loop
                begin
                    if kind = 'links' then
                        perform apply_links(r, array[one]);
                    elsif kind = 'missing' then
                        perform apply_missing(r, array[one]);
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

-- Replaces recon.finish_apply of migration 0035: the counts of the missing step too (`retired`, `deleted`, `dropped`:
-- records whose claims were removed), and a missing record counts as failed only when the missing step refused it.
-- Otherwise the same.
-- After the last batch: the run is `done`, with its counts (numbers only): created, updated, applied without a change
-- (`kept`), records with an error of the apply step (`failed`), items seen (`seen`), what the missing step did,
-- batches. Returns the state.
create or replace function finish_apply(p_run bigint)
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
               'failed', count(*) filter (where i.result = 'error'
                                                or (x.status = 'error' and i.missing_runs is null)),
               'dropped', count(*) filter (where i.result in ('gone', 'retired', 'deleted')),
               'retired', count(*) filter (where i.result = 'retired'),
               'deleted', count(*) filter (where i.result = 'deleted'),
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

-- 7. The review queue and the sources --------------------------------------------------------------------------------

-- Replaces recon.review_page of migration 0033: the records whose item a person deleted (suppressed, with no decision)
-- wait for a person too. Otherwise the same.
-- The records that wait for a person: ambiguous, in conflict, unmatched, or whose item a person deleted (or only
-- p_status), of the sources whose organization the caller may write (row level security), oldest first.
create or replace function review_page(p_source text, p_status text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = recon, public as $$
    with hit as (
        select x.id
        from source_record x
        where (x.status in ('ambiguous', 'conflict', 'unmatched') or (x.status = 'suppressed' and x.decision is null))
          and (p_status is null or x.status = p_status)
          and (p_source is null or x.source_id = (select s.id from source s where s.code = p_source))
        order by x.id
        limit p_limit + 1 offset p_offset)
    select jsonb_build_object(
        'limit', p_limit, 'offset', p_offset, 'more', (select count(*) from hit) > p_limit,
        'items', (select coalesce(jsonb_agg(review_json(h.id) order by h.id), '[]')
                  from (select id from hit order by id limit p_limit) h))
$$;

-- Replaces recon.source_json of migration 0032: a source also says since when it has had no successful run, when the
-- daily check found it silent and no run was applied since (only to callers who may read its runs, as the last run).
-- Otherwise the same.
-- A source as JSON, as the caller sees it: its organization only when the caller may read it, the last run only
-- when the caller may read the runs of the source, the settings only for administrators.
create or replace function source_json(p_id smallint)
returns jsonb language sql stable set search_path = recon, public as $$
    select jsonb_build_object(
        'id', s.id, 'code', s.code, 'label', s.label, 'kind', s.kind, 'connector', s.connector,
        'priority', s.priority,
        'organization', (select jsonb_build_object('id', o.id, 'name', o.name)
                         from party.organization_info o where o.id = s.org_id),
        'subject', s.subject, 'roles', to_jsonb(s.roles), 'enabled', s.enabled, 'on_missing', s.on_missing,
        'missing_grace_runs', s.missing_grace_runs, 'stale_after_hours', s.stale_after_hours,
        'stop_missing_pct', s.stop_missing_pct, 'stop_update_pct', s.stop_update_pct,
        'stop_create_pct', s.stop_create_pct, 'stop_min_records_pct', s.stop_min_records_pct,
        'first_run_approved', s.first_run_approved, 'row_version', s.row_version, 'created_at', s.created_at,
        'updated_at', s.updated_at,
        'last_run', (select jsonb_build_object('id', r.id, 'state', r.state, 'started_at', r.started_at,
                                               'ended_at', r.ended_at)
                     from run r where r.source_id = s.id order by r.id desc limit 1),
        'silent_since', (select x.since from source_silence x
                         where x.source_id = s.id
                           and not exists (select 1 from run r
                                           where r.source_id = s.id and r.state = 'done' and r.ended_at > x.since)),
        'config', case when caller_is_admin() then
                      (select jsonb_build_object('settings', c.settings, 'secret_name', c.secret_name)
                       from source_config c where c.source_id = s.id) end)
    from source s
    where s.id = p_id
$$;

-- 8. Silent sources --------------------------------------------------------------------------------------------------

-- The daily check (job `recon.check_silent`, run by the worker): a source that is on and has had no run applied for
-- `stale_after_hours` (24 hours when it has none) is silent since the end of its last run that was applied (or since it
-- was added). It is only noted in source_silence, for people: nothing is retired, marked or changed. A source that
-- runs again, or is turned off, is no longer silent. Returns the counts.
create function check_silent_sources()
returns jsonb language sql set search_path = recon, public as $$
    with last_done as (
        select s.id,
               coalesce((select max(r.ended_at) from run r where r.source_id = s.id and r.state = 'done'),
                        s.created_at) as since,
               make_interval(hours => coalesce(s.stale_after_hours, 24)) as wait
        from source s
        where s.kind <> 'manual' and s.enabled),
    silent as (
        select d.id, d.since from last_done d where d.since < now() - d.wait),
    cleared as (
        delete from source_silence x
        where not exists (select 1 from silent y where y.id = x.source_id)
        returning 1),
    noted as (
        insert into source_silence as t (source_id, since, checked_at)
        select y.id, y.since, now() from silent y
        on conflict (source_id) do update set since = excluded.since, checked_at = excluded.checked_at
        returning 1)
    select jsonb_build_object('silent', (select count(*) from noted), 'cleared', (select count(*) from cleared))
$$;

insert into jobs.job_schedule (name, kind, description, payload, cron)
values ('recon_check_silent', 'recon.check_silent',
        'Note the sources that have had no successful run for a while (nothing is retired)', '{}', '45 3 * * *');

-- 9. What cairn_scoped may touch -------------------------------------------------------------------------------------

-- Silent sources: as the runs (the sources whose organization the caller may write). Only the worker writes them.
grant select on source_silence to cairn_scoped;
alter table source_silence enable row level security;
create policy source_silence_scoped on source_silence for select to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = source_silence.source_id and s.org_id = any ((select rights.write_orgs())::uuid[])));
