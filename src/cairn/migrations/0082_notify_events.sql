-- Phase 7, step 4: events from change sets (roadmap 7.2, part 1; section 2.4 of the phase 7 design; ADR 0070).
--
-- An event is one fact that happened ("item X was changed"), with its owner organization. Events are made by the job
-- worker, not by the request: a request writes what it writes today, and the worker reads the history of the change
-- sets that are not read yet. No new trigger on cmdb.ci or cmdb.ci_rel, no new index on a history table, and no
-- SECURITY DEFINER function: the worker runs as the owner of the tables (src/cairn/jobs/registry.py).
--
-- - `cmdb.change_set.events_pending`: true for every new change set (the default; cmdb.begin_change does not change),
--   false for the change sets written before this migration. A partial index holds the pending ones.
-- - `cmdb.take_pending_changes(p_limit)`: takes up to p_limit pending change sets with `for no key update skip
--   locked`, clears their flag and returns their ids. Only committed change sets are visible, so a change set that
--   commits late is taken by a later pass: none is lost, and two collectors at once never take the same one. `no key`
--   because a history row holds a FOR KEY SHARE lock on its change set: the two locks do not wait for each other.
-- - Each module that has events publishes `<schema>.events_of(bigint[])`, as it publishes `ci_delete_effects`
--   (migration 0068): `cmdb.events_of` reads cmdb.ci_history and cmdb.ci_rel_history, `collab.events_of` reads the
--   notes and collab.history (web links, files, ticket links). Same columns in both.
-- - The schema `notify`: `notify.setting` (rows of settings), `notify.event`, `notify.collect_rule()`,
--   `notify.collect(p_limit)` (one pass: take, build, keep, insert, in one transaction) and `notify.cleanup()`.
-- - Volume guard (until step 6 brings triggers): `notify.collect_rule()` says which origins and which types are kept.
--   Today it reads the setting `collect_origins` (default: every origin but `sync`) and keeps every type. Step 6
--   replaces only this function, with "the types and origins that an enabled trigger listens to". The flag of a
--   change set is cleared in all cases, also when nothing of it is kept.
-- - Schedules: `notify_pump` (job `notify.pump`, every minute) and `notify_cleanup` (job `notify.cleanup`, daily).
--
-- Tenancy: an event carries the organization of the item at that version (cmdb.ci_history.org_id; for a relationship
-- the organization of its source; for a note, a file, a link or a ticket link the organization of the item). A move
-- gives `ci.moved` to the new organization and `ci.moved_out`, with the old name only, to the old one. The policy of
-- notify.event for cairn_scoped is `org_id = any (rights.read_orgs())`, as for cmdb.ci.
--
-- Undo: `drop schema notify cascade; drop function cmdb.take_pending_changes(int), cmdb.events_of(bigint[]),
-- collab.events_of(bigint[]); drop index collab.note_change_set, collab.history_change_set; alter table
-- cmdb.change_set drop column events_pending; delete from jobs.job_schedule where name in ('notify_pump',
-- 'notify_cleanup');` Every event is lost; nothing else refers to them. The flags can be dropped: history keeps
-- everything the events were read from.

-- 1. What the module cmdb publishes for it ---------------------------------------------------------------------------

set local search_path = cmdb, public;

-- Old change sets were never read for events: false. Then the default true for the new ones (a constant default, so
-- the table is not written again).
alter table change_set add column events_pending boolean not null default false;
alter table change_set alter column events_pending set default true;
comment on column change_set.events_pending is
    'True until the job notify.pump has read the events of this change set (ADR 0070); false before migration 0082';
create index change_set_events_pending on change_set (id) where events_pending;

-- Take up to p_limit pending change sets, oldest first: clear their flag and return their ids. For the job
-- notify.pump (as the owner of the tables). A change set locked by another collector is skipped, so two collectors
-- never take the same one; a change set not committed yet is not visible, and a later pass takes it.
create function cmdb.take_pending_changes(p_limit int) returns setof bigint
language sql set search_path = cmdb, public as $$
    with taken as (
        select c.id from change_set c
        where c.events_pending
        order by c.id
        limit p_limit
        for no key update skip locked)
    update change_set c set events_pending = false
    from taken t
    where c.id = t.id
    returning c.id
$$;
revoke execute on function cmdb.take_pending_changes(int) from public;

-- The events of the change sets p_ids, read from the history of items and relationships. Published for the module
-- notify (ADR 0003, ADR 0070), with the columns of every `<schema>.events_of`:
-- type, at (when), org_id (the organization the event belongs to), ci_id, class_code, subject_name (the name of the
-- item), changed (codes of the changed fields, `attrs.<code>` for an attribute), change_set_id, data (small).
--
-- One version of an item gives one event per kind of change: `ci.created` (insert), `ci.deleted` (op D: a delete or
-- a hard delete, but not the hard delete of an item already deleted: it had its `ci.deleted`), `ci.restored`
-- (deleted_at back to null), `ci.lifecycle_changed` (data: from, to), `ci.moved` (to the new organization) with
-- `ci.moved_out` (to the old one, with the old name and nothing else), and `ci.updated` for every other changed
-- field. A relationship version gives `rel.created` (insert, or a restore) or `rel.deleted`,
-- in the organization of its source at that time, with the name of the source at that time. The ids of the
-- relationship and of its target are given only when both ends were in the same organization: a relationship is
-- visible only to who reads both ends (policy of migration 0016), and an event has one organization. Otherwise data
-- says `other_organization` and the type of the relationship, nothing more.
--
-- History has no index on change_set_id, and this function adds none (no cost on writes). A history row is written
-- after the start of its change set (`change_set.at` is the start of the transaction, `valid_from` the clock at the
-- write), so the rows are read from the oldest start of p_ids on (an hour earlier, for a clock that moved back),
-- through the BRIN indexes on valid_from of migration 0002; plan_cache_mode makes each call plan with that time.
create function cmdb.events_of(p_ids bigint[])
returns table (type text, at timestamptz, org_id uuid, ci_id uuid, class_code text, subject_name text,
               changed text[], change_set_id bigint, data jsonb)
language plpgsql stable set search_path = cmdb, public set plan_cache_mode = force_custom_plan as $$
#variable_conflict use_column
declare
    v_since timestamptz;
begin
    select min(c.at) - interval '1 hour' into v_since from change_set c where c.id = any (p_ids);
    if v_since is null then
        return;
    end if;
    return query
    with item_version as materialized (
        select h.ci_id, h.op, h.valid_from, h.org_id, h.change_set_id, h.snapshot, h.diff, k.code as class_code,
               array(select d.key from jsonb_object_keys(h.diff) d (key)
                     where d.key not in ('org_id', 'lifecycle', 'deleted_at') order by d.key) as other_fields
        from ci_history h
        left join ci_class k on k.id = (h.snapshot ->> 'class_id')::smallint
        where h.valid_from >= v_since and h.change_set_id = any (p_ids)),
    rel_version as materialized (
        select r.rel_id, r.op, r.valid_from, r.source_org_id, r.target_org_id, r.source_ci_id, r.target_ci_id,
               r.change_set_id,
               (r.snapshot ->> 'rel_type_id')::smallint as rel_type_id
        from ci_rel_history r
        where r.valid_from >= v_since and r.change_set_id = any (p_ids)
          and (r.op in ('I', 'D') or (r.diff ? 'deleted_at' and r.snapshot ->> 'deleted_at' is null)))
    select 'ci.created', v.valid_from, v.org_id, v.ci_id, v.class_code, v.snapshot ->> 'name', '{}'::text[],
           v.change_set_id, '{}'::jsonb
    from item_version v where v.op = 'I'
    union all
    select 'ci.deleted', v.valid_from, v.org_id, v.ci_id, v.class_code, v.snapshot ->> 'name', '{}'::text[],
           v.change_set_id, '{}'::jsonb
    from item_version v where v.op = 'D' and v.diff -> 'deleted_at' ->> 0 is null
    union all
    select 'ci.restored', v.valid_from, v.org_id, v.ci_id, v.class_code, v.snapshot ->> 'name', '{}'::text[],
           v.change_set_id, '{}'::jsonb
    from item_version v where v.op = 'U' and v.diff ? 'deleted_at' and v.snapshot ->> 'deleted_at' is null
    union all
    select 'ci.lifecycle_changed', v.valid_from, v.org_id, v.ci_id, v.class_code, v.snapshot ->> 'name',
           array['lifecycle'], v.change_set_id,
           jsonb_build_object('from', v.diff -> 'lifecycle' -> 0, 'to', v.diff -> 'lifecycle' -> 1)
    from item_version v where v.op = 'U' and v.diff ? 'lifecycle'
    union all
    select 'ci.moved', v.valid_from, v.org_id, v.ci_id, v.class_code, v.snapshot ->> 'name', array['org_id'],
           v.change_set_id, '{}'::jsonb
    from item_version v where v.op = 'U' and v.diff ? 'org_id'
    union all
    select 'ci.moved_out', v.valid_from, (v.diff -> 'org_id' ->> 0)::uuid, v.ci_id, v.class_code,
           coalesce(v.diff -> 'name' ->> 0, v.snapshot ->> 'name'), '{}'::text[], v.change_set_id, '{}'::jsonb
    from item_version v where v.op = 'U' and v.diff ? 'org_id' and v.diff -> 'org_id' ->> 0 is not null
    union all
    select 'ci.updated', v.valid_from, v.org_id, v.ci_id, v.class_code, v.snapshot ->> 'name', v.other_fields,
           v.change_set_id, '{}'::jsonb
    from item_version v where v.op = 'U' and cardinality(v.other_fields) > 0
    union all
    select case when r.op = 'D' then 'rel.deleted' else 'rel.created' end, r.valid_from, r.source_org_id,
           r.source_ci_id, k.code, s.name, '{}'::text[], r.change_set_id,
           case when r.target_org_id is not distinct from r.source_org_id
                then jsonb_build_object('relationship_id', r.rel_id, 'rel_type', t.code, 'target_ci_id', r.target_ci_id)
                else jsonb_build_object('rel_type', t.code, 'other_organization', true) end
    from rel_version r
    join rel_type t on t.id = r.rel_type_id
    left join lateral (
        select h.snapshot ->> 'name' as name, (h.snapshot ->> 'class_id')::smallint as class_id
        from ci_history h
        where h.ci_id = r.source_ci_id and h.valid_from <= r.valid_from
        order by h.row_version desc
        limit 1) s on true
    left join ci_class k on k.id = s.class_id;
end $$;
revoke execute on function cmdb.events_of(bigint[]) from public;

-- 2. What the module collab publishes for it -------------------------------------------------------------------------

set local search_path = collab, public;

-- The rows of one change set, for collab.events_of. Small: a note or a version is one row per user action.
create index note_change_set on note (change_set_id);
create index history_change_set on history (change_set_id);

-- The events of the change sets p_ids in the module collab, with the columns of cmdb.events_of: `note.added` (data:
-- note_id), `link.added` (link_id), `attachment.added` (attachment_id; never the file name) and `ticket.linked`
-- (ticket_id, system, ref). The organization, the class and the name are those of the item now: a note, a link, a
-- file or a ticket link belongs to its item (ADR 0067). Published for the module notify (ADR 0070).
create function collab.events_of(p_ids bigint[])
returns table (type text, at timestamptz, org_id uuid, ci_id uuid, class_code text, subject_name text,
               changed text[], change_set_id bigint, data jsonb)
language sql stable set search_path = collab, public as $$
    select 'note.added', n.created_at, i.org_id, n.ci_id, i.class, i.name, '{}'::text[], n.change_set_id,
           jsonb_build_object('note_id', n.id)
    from note n
    join cmdb.ci_info i on i.id = n.ci_id
    where n.change_set_id = any (p_ids)
    union all
    select case h.kind when 'link' then 'link.added' when 'attachment' then 'attachment.added' else 'ticket.linked' end,
           h.at, i.org_id, h.ci_id, i.class, i.name, '{}'::text[], h.change_set_id,
           case h.kind
               when 'link' then jsonb_build_object('link_id', h.ref)
               when 'attachment' then jsonb_build_object('attachment_id', h.ref)
               else jsonb_build_object('ticket_id', h.ref, 'system', h.snapshot ->> 'system',
                                       'ref', h.snapshot ->> 'ref') end
    from history h
    join cmdb.ci_info i on i.id = h.ci_id
    where h.change_set_id = any (p_ids) and h.op = 'insert' and h.kind in ('link', 'attachment', 'ticket')
$$;
revoke execute on function collab.events_of(bigint[]) from public;

-- 3. The module notify -----------------------------------------------------------------------------------------------

create schema notify;
grant usage on schema notify to cairn_scoped;
set local search_path = notify, public;

-- Settings of the module, one row each. `collect_origins` holds only origins of a change set; `event_days` is a
-- whole number of days (notify.cleanup reads it as an int). Read by the worker only: no data of an organization, and
-- no grant to cairn_scoped. Changed by the deployer in SQL for now (step 6 brings the triggers and their screens).
create table setting (
    key         text primary key check (key ~ '^[a-z][a-z0-9_]*$'),
    value       jsonb not null,
    description text not null,
    updated_at  timestamptz not null default now(),
    updated_by  text not null,
    constraint setting_value check (case key
        when 'collect_origins' then jsonb_typeof(value) = 'array'
            and value <@ '["ui", "api", "csv", "sync", "job"]'::jsonb  -- the origins of cmdb.change_set (0010)
        when 'event_days' then jsonb_typeof(value) = 'number' and (value::text) ~ '^[0-9]+$'
            and (value::text)::numeric between 1 and 3650
        else true end)
);
comment on table setting is 'Settings of the module notify (ADR 0070): the volume guard and the retention';
alter table setting enable row level security;

insert into setting (key, value, description, updated_by) values
    ('collect_origins', '["ui", "api", "csv", "job"]',
     'The origins of the change sets whose events are kept (ui, api, csv, sync, job). Not sync by default: a first '
     'sync writes 100,000 items. Step 6 of phase 7 replaces this with the origins that an enabled trigger listens to',
     'migration 0082'),
    ('event_days', '30', 'Days an event is kept; the daily job notify.cleanup deletes the older ones',
     'migration 0082');

create table event (
    id            bigint generated always as identity primary key,
    type          text not null check (type in ('ci.created', 'ci.updated', 'ci.deleted', 'ci.restored',
                                                'ci.lifecycle_changed', 'ci.moved', 'ci.moved_out', 'rel.created',
                                                'rel.deleted', 'note.added', 'attachment.added', 'link.added',
                                                'ticket.linked')),
    at            timestamptz not null,
    collected_at  timestamptz not null default now(),
    org_id        uuid not null,  -- a party.organization_info; no foreign key across modules (ADR 0003)
    ci_id         uuid,           -- a cmdb.ci_info
    class_code    text,
    subject_name  text,
    changed       text[] not null default '{}',
    origin        text,
    actor         text not null,
    change_set_id bigint,         -- a cmdb.change_set_info
    data          jsonb not null default '{}' check (jsonb_typeof(data) = 'object')
);
comment on table event is
    'Events (ADR 0070): one fact that happened, with the organization it belongs to, read from the history of a '
    'change set by the job notify.pump. The id gives the order';
comment on column event.org_id is
    'The organization of the item at that version (the source item of a relationship); the old one for ci.moved_out';
comment on column event.changed is 'Codes of the changed fields (attrs.<code> for an attribute) of ci.updated';
create index event_org on event (org_id, id desc);
create index event_type on event (type, id desc);
create index event_ci on event (ci_id, id desc);
create index event_at on event using brin (at);

alter table event enable row level security;
create policy event_scoped on event for select to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[]));
grant select on event to cairn_scoped;

-- Which events a pass keeps: the origins of their change set, and the types (null: every type). Today from the
-- setting `collect_origins`, every type. Step 6 of phase 7 replaces this function, and only this one, with the
-- origins and types that at least one enabled trigger listens to.
create function notify.collect_rule(out origins text[], out types text[])
language sql stable set search_path = notify, public as $$
    select coalesce((select array(select jsonb_array_elements_text(s.value)) from setting s
                     where s.key = 'collect_origins'), array['ui', 'api', 'csv', 'job']),
           null::text[]
$$;

-- One pass of the collector, for the job notify.pump (as the owner of the tables), in one transaction: take up to
-- p_limit pending change sets (their flag is cleared, whatever is kept), build the events of those whose origin the
-- rule keeps (cmdb.events_of, collab.events_of), keep the types of the rule, and insert them in the order of the change
-- sets and of the versions. Returns `{changes, kept, events, by_type}`: the change sets taken, those read, and the
-- events inserted, in all and by type.
create function notify.collect(p_limit int) returns jsonb
language plpgsql set search_path = notify, public as $$
declare
    v_rule record := notify.collect_rule();
    v_taken bigint[];
    v_kept bigint[];
    v_by_type jsonb;
begin
    v_taken := array(select t from cmdb.take_pending_changes(p_limit) t);
    v_kept := array(select c.id from cmdb.change_set_info c
                    where c.id = any (v_taken) and c.origin = any (v_rule.origins) order by c.id);
    if cardinality(v_kept) = 0 then
        return jsonb_build_object('changes', cardinality(v_taken), 'kept', 0, 'events', 0, 'by_type', '{}'::jsonb);
    end if;
    with built as (
        select e.* from cmdb.events_of(v_kept) e
        union all
        select e.* from collab.events_of(v_kept) e),
    added as (
        insert into event (type, at, org_id, ci_id, class_code, subject_name, changed, origin, actor, change_set_id,
                           data)
        select b.type, b.at, b.org_id, b.ci_id, b.class_code, b.subject_name, b.changed, c.origin, c.actor,
               b.change_set_id, b.data
        from built b
        join cmdb.change_set_info c on c.id = b.change_set_id
        where b.org_id is not null and (v_rule.types is null or b.type = any (v_rule.types))
        order by b.change_set_id, b.at, b.type
        returning event.type)
    select coalesce(jsonb_object_agg(a.type, a.n), '{}'::jsonb)
    into v_by_type
    from (select x.type, count(*) as n from added x group by x.type) a;
    return jsonb_build_object(
        'changes', cardinality(v_taken), 'kept', cardinality(v_kept),
        'events', (select coalesce(sum(value::int), 0) from jsonb_each_text(v_by_type)), 'by_type', v_by_type);
end $$;
revoke execute on function notify.collect(int) from public;

-- The job notify.cleanup: delete the events older than the setting `event_days` (30 by default).
create function notify.cleanup() returns jsonb
language sql set search_path = notify, public as $$
    with gone as (
        delete from event e
        where e.at < now() - make_interval(days => coalesce(
            (select (s.value::text)::int from setting s where s.key = 'event_days'), 30))
        returning 1)
    select jsonb_build_object('deleted', count(*)) from gone
$$;
revoke execute on function notify.cleanup() from public;

-- 4. Schedules -------------------------------------------------------------------------------------------------------

insert into jobs.job_schedule (name, kind, description, payload, cron, updated_by) values
    ('notify_pump', 'notify.pump', 'Read the new changes and make their events', '{}', '* * * * *',
     'migration 0082'),
    ('notify_cleanup', 'notify.cleanup', 'Delete events older than 30 days', '{}', '30 3 * * *', 'migration 0082');
