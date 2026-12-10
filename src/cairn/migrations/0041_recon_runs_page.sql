-- Reconciliation, step 13: the Sync runs page (roadmap 4.8), and follow-ups of the earlier steps, in the schema `recon`.
--
-- 1. The page of one run lists the change sets the run wrote, with the items each one changed (links to their page and
--    history): `recon.run_change_sets_json`. It lists the records with an error alone: `recon.run_items_json` takes a
--    filter `p_errors` (the plan refused the record, or the apply step did, or it has a message).
-- 2. The review queue gives the raw payload of a record only to a caller who may read the records of its source
--    (`recon.may_read_payload`, as the explain panel of migration 0036); else the payload is null.
-- 3. A file sent to the import by hand and not imported within 24 hours (its run still open, loaded or planned) is
--    cancelled by the daily job `recon.expire_uploads`: its staged rows go, and its records are closed (the trigger
--    run_9_closed of migration 0038), so they no longer count as a source that still sees an item.
-- 4. The rule that lets the person who sent a file read its records, work rows and heartbeat items also checks the
--    source of the row: `(source_id, run_id) in (select r.source_id, r.id from run r ...)`. The subquery does not
--    depend on the row, so PostgreSQL still computes it once per query (a hashed subplan), as before.
-- 5. A scoped caller (reading by organization on) who adds or changes a source gets 403 "only an administrator ..."
--    (CMD03) instead of an error of privileges: `create_source` and `update_source` check the caller first.
-- 6. The job `recon.collect` writes the default mapping of a connector only when the source still has no mapping:
--    `recon.set_default_mapping` takes the lock of the source first, then looks again, so a mapping an administrator
--    saved in between is never overwritten.
--
-- Replaces (each from its latest definition): recon.review_json and recon.run_items_json(bigint, text, int, int) of
-- migrations 0033 and 0035 (the second is dropped: it gets the filter p_errors); recon.create_source and
-- recon.update_source of migration 0032; the policies source_record_scoped, run_record_scoped, run_item_scoped and
-- run_seen_scoped of migration 0038.
--
-- No function here is SECURITY DEFINER: everything runs as the caller.
--
-- Undo: drop the functions run_change_sets_json, expire_uploads, set_default_mapping and
-- run_items_json(bigint, text, boolean, int, int); delete the row `recon_expire_uploads` of jobs.job_schedule; create
-- the replaced functions and policies again from the migrations named above. Runs cancelled by the job stay cancelled.

set local search_path = recon, public;

-- 1. The page of one run ----------------------------------------------------------------------------------------------

-- Replaces recon.run_items_json of migration 0035 (dropped below): with p_errors, only the records with an error (the
-- plan refused them, or the apply step did, or they hold a message). Otherwise the same.
-- A page of the items of run p_run, as the caller sees them: an item or an organization the caller may not read is
-- left out (null), and so are the changes of such an item. Null when the caller may not read the run.
create function run_items_json(p_run bigint, p_action text, p_errors boolean, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = recon, public as $$
    with page as (
        select i.*
        from run_item i
        where i.run_id = p_run and (p_action is null or i.action = p_action)
          and (not coalesce(p_errors, false)
               or i.action = 'error' or i.result = 'error' or cardinality(i.messages) > 0)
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

drop function run_items_json(bigint, text, int, int);

-- The change sets run p_run wrote (one per batch), oldest first, as the caller sees them: who, when, from where, the
-- kind of the batch, and the items the batch created, updated, retired or deleted that the caller may read (how many,
-- and the first 20 by record). Null when the caller may not read the run. The items of a run whose work rows were
-- deleted (recon.cleanup_run_items) are not known any more: 0.
create function run_change_sets_json(p_run bigint)
returns jsonb language sql stable set search_path = recon, public as $$
    with sets as (
        select c.change_set_id, c.batch from run_change_set c where c.run_id = p_run),
    touched as (
        select i.batch, i.ci_id,
               row_number() over (partition by i.batch order by i.record_id) as n,
               count(*) over (partition by i.batch) as total
        from run_item i
        join cmdb.ci c on c.id = i.ci_id
        where i.run_id = p_run and i.batch in (select s.batch from sets s)
          and i.result in ('created', 'updated', 'retired', 'deleted'))
    select jsonb_build_object(
        'run_id', r.id,
        'change_sets', coalesce((
            select jsonb_agg(jsonb_build_object(
                'id', s.change_set_id, 'batch', s.batch, 'kind', batch_kind(r.batches, s.batch),
                'at', k.at, 'actor', k.actor, 'origin', k.origin, 'reason', k.reason, 'ticket', k.ticket_ref,
                'items', coalesce((select max(t.total) from touched t where t.batch = s.batch), 0),
                'first_items', coalesce((select jsonb_agg(item_ref(t.ci_id) order by t.n)
                                         from touched t where t.batch = s.batch and t.n <= 20), '[]'))
                order by s.batch, s.change_set_id)
            from sets s
            join cmdb.change_set_info k on k.id = s.change_set_id), '[]'))
    from run r
    where r.id = p_run
$$;

-- 2. The review queue -------------------------------------------------------------------------------------------------

-- Replaces recon.review_json of migration 0033: the payload only when the caller may read the records of the source
-- (may_read_payload, as the explain panel), else null. Otherwise the same.
-- A record of the review queue as the caller sees it (its candidates only when the caller may read them).
create or replace function review_json(p_record bigint)
returns jsonb language sql stable set search_path = recon, public as $$
    select jsonb_build_object(
        'id', x.id, 'source', s.code, 'source_label', s.label, 'record_type', x.record_type, 'key', x.external_key,
        'status', x.status, 'class_code', x.class_code, 'name', x.name, 'message', x.message,
        'payload', case when may_read_payload(s.org_id) then x.payload end,
        'item', item_ref(x.ci_id),
        'candidates', (select coalesce(jsonb_agg(item_ref(c) order by c), '[]')
                       from unnest(x.candidates) c where item_ref(c) is not null),
        'decision', x.decision, 'decided_by', x.decided_by, 'decided_at', x.decided_at,
        'last_seen_at', x.last_seen_at, 'processed_run', x.processed_run)
    from source_record x
    join source s on s.id = x.source_id
    where x.id = p_record
$$;

-- 3. Files left in the import by hand ---------------------------------------------------------------------------------

-- The daily job `recon.expire_uploads` (run by the worker, no roles): a run of the import by hand (a file sent by a
-- person) still open, loaded or planned p_hours after it started is cancelled. Its staged rows are deleted, and its
-- records are closed by the trigger run_9_closed (migration 0038): they no longer count as a source that still sees an
-- item, and they leave the review queue. Nothing is written to items. Returns the counts.
create function expire_uploads(p_hours int)
returns jsonb language sql set search_path = recon, public as $$
    with expired as (
        update run r set
            state = 'cancelled', ended_at = now(), stop_reason = null,
            message = format('cancelled: the file was not imported within %s hours', p_hours)
        where r.own_records and r.state in ('open', 'loaded', 'planned', 'held')
          and r.started_at < now() - make_interval(hours => p_hours)
        returning r.id),
    staged as (
        delete from run_record x
        where x.run_id in (select e.id from expired e)
        returning 1)
    select jsonb_build_object('expired', (select count(*) from expired), 'rows', (select count(*) from staged))
$$;

insert into jobs.job_schedule (name, kind, description, payload, cron)
values ('recon_expire_uploads', 'recon.expire_uploads',
        'Cancel the files sent to the import by hand and not imported within 24 hours', '{}', '15 3 * * *');

-- 4. The rule of the person who sent a file also checks the source of the row ----------------------------------------

-- Replace the policies of migration 0038: the same, but the run of the import by hand must be a run of the row's own
-- source. The subquery gives pairs (source, run) and does not depend on the row: PostgreSQL computes it once per query
-- and looks each row up in it (a hashed subplan), as before.
drop policy source_record_scoped on source_record;
create policy source_record_scoped on source_record to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = source_record.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
           or (source_record.source_id, source_record.last_seen_run) in (
                  select r.source_id, r.id from run r
                  where r.own_records and r.run_as_subject = (select rights.caller_subject())))
    with check (exists (select 1 from source s
                        where s.id = source_record.source_id
                          and s.org_id = any ((select rights.write_orgs())::uuid[]))
                or (source_record.source_id, source_record.last_seen_run) in (
                       select r.source_id, r.id from run r
                       where r.own_records and r.run_as_subject = (select rights.caller_subject())));

drop policy run_record_scoped on run_record;
create policy run_record_scoped on run_record to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = run_record.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
           or (run_record.source_id, run_record.run_id) in (
                  select r.source_id, r.id from run r
                  where r.own_records and r.run_as_subject = (select rights.caller_subject())))
    with check (exists (select 1 from source s
                        where s.id = run_record.source_id
                          and s.org_id = any ((select rights.write_orgs())::uuid[]))
                or (run_record.source_id, run_record.run_id) in (
                       select r.source_id, r.id from run r
                       where r.own_records and r.run_as_subject = (select rights.caller_subject())));

drop policy run_item_scoped on run_item;
create policy run_item_scoped on run_item to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = run_item.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
           or (run_item.source_id, run_item.run_id) in (
                  select r.source_id, r.id from run r
                  where r.own_records and r.run_as_subject = (select rights.caller_subject())))
    with check (exists (select 1 from source s
                        where s.id = run_item.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
                or (run_item.source_id, run_item.run_id) in (
                       select r.source_id, r.id from run r
                       where r.own_records and r.run_as_subject = (select rights.caller_subject())));

drop policy run_seen_scoped on run_seen;
create policy run_seen_scoped on run_seen to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = run_seen.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
           or (run_seen.source_id, run_seen.run_id) in (
                  select r.source_id, r.id from run r
                  where r.own_records and r.run_as_subject = (select rights.caller_subject())))
    with check (exists (select 1 from source s
                        where s.id = run_seen.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
                or (run_seen.source_id, run_seen.run_id) in (
                       select r.source_id, r.id from run r
                       where r.own_records and r.run_as_subject = (select rights.caller_subject())));

-- 5. Adding and changing sources: the caller first ---------------------------------------------------------------------

-- Replaces recon.create_source of migration 0032: the caller is checked first (check_admin, CMD03), so that a scoped
-- caller, who may not insert into the table, gets "only an administrator" instead of an error of privileges. Otherwise
-- the same.
-- Add a source (administrators only), with its settings when given. `p` holds every field of the API's SourceIn.
-- Returns the source as JSON.
create or replace function create_source(p jsonb)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    new_id smallint;
begin
    perform check_admin();
    insert into source (code, label, kind, connector, priority, org_id, subject, roles, enabled, on_missing,
                        missing_grace_runs, stale_after_hours, stop_missing_pct, stop_update_pct, stop_create_pct,
                        stop_min_records_pct)
    values (p ->> 'code', p ->> 'label', p ->> 'kind', p ->> 'connector', (p ->> 'priority')::int,
            (p ->> 'organization_id')::uuid, p ->> 'subject', array(select jsonb_array_elements_text(p -> 'roles')),
            (p ->> 'enabled')::boolean, p ->> 'on_missing', (p ->> 'missing_grace_runs')::int,
            (p ->> 'stale_after_hours')::int, (p ->> 'stop_missing_pct')::smallint,
            (p ->> 'stop_update_pct')::smallint, (p ->> 'stop_create_pct')::smallint,
            (p ->> 'stop_min_records_pct')::smallint)
    returning id into new_id;
    if jsonb_typeof(p -> 'config') = 'object' then
        insert into source_config (source_id, settings, secret_name)
        values (new_id, coalesce(p -> 'config' -> 'settings', '{}'), p -> 'config' ->> 'secret_name');
    end if;
    return source_json(new_id);
end $$;

-- Replaces recon.update_source of migration 0032: the caller is checked first (check_admin, CMD03), before the row is
-- locked: a scoped caller may not lock it, and got an error of privileges (500). Otherwise the same.
-- Change a source: only the fields in `p` change (a field set to null is cleared); `config`, when given, replaces its
-- settings. With p_row_version, only if the source is still at that version. Null for an unknown source;
-- `{"conflict": true}` when its version moved on.
create or replace function update_source(p_code text, p jsonb, p_row_version int)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    s source;
    config_changed int := 0;
begin
    perform check_admin();
    select * into s from source where code = p_code for update;
    if not found then
        return null;
    end if;
    if p_row_version is not null and s.row_version <> p_row_version then
        return jsonb_build_object('conflict', true);
    end if;
    update source set
        label = case when p ? 'label' then p ->> 'label' else label end,
        connector = case when p ? 'connector' then p ->> 'connector' else connector end,
        priority = case when p ? 'priority' then (p ->> 'priority')::int else priority end,
        org_id = case when p ? 'organization_id' then (p ->> 'organization_id')::uuid else org_id end,
        subject = case when p ? 'subject' then p ->> 'subject' else subject end,
        roles = case when p ? 'roles' then array(select jsonb_array_elements_text(p -> 'roles')) else roles end,
        enabled = case when p ? 'enabled' then (p ->> 'enabled')::boolean else enabled end,
        on_missing = case when p ? 'on_missing' then p ->> 'on_missing' else on_missing end,
        missing_grace_runs = case when p ? 'missing_grace_runs' then (p ->> 'missing_grace_runs')::int
                                  else missing_grace_runs end,
        stale_after_hours = case when p ? 'stale_after_hours' then (p ->> 'stale_after_hours')::int
                                 else stale_after_hours end,
        stop_missing_pct = case when p ? 'stop_missing_pct' then (p ->> 'stop_missing_pct')::smallint
                                else stop_missing_pct end,
        stop_update_pct = case when p ? 'stop_update_pct' then (p ->> 'stop_update_pct')::smallint
                               else stop_update_pct end,
        stop_create_pct = case when p ? 'stop_create_pct' then (p ->> 'stop_create_pct')::smallint
                               else stop_create_pct end,
        stop_min_records_pct = case when p ? 'stop_min_records_pct' then (p ->> 'stop_min_records_pct')::smallint
                                    else stop_min_records_pct end
    where id = s.id;
    if jsonb_typeof(p -> 'config') = 'object' then
        insert into source_config (source_id, settings, secret_name)
        values (s.id, coalesce(p -> 'config' -> 'settings', '{}'), p -> 'config' ->> 'secret_name')
        on conflict (source_id) do update set settings = excluded.settings, secret_name = excluded.secret_name
        where source_config.settings is distinct from excluded.settings
           or source_config.secret_name is distinct from excluded.secret_name;
        get diagnostics config_changed = row_count;
    end if;
    -- A change of the settings alone is a change of the source too: the next row_version, so that two administrators
    -- who change it at the same time do not overwrite each other (409). Not twice when the source changed as well.
    if config_changed > 0 then
        update source set row_version = s.row_version + 1, updated_at = now()
        where id = s.id and row_version = s.row_version;
    end if;
    return source_json(s.id);
end $$;

-- 6. The default mapping of a connector -------------------------------------------------------------------------------

-- Run by the worker (job `recon.collect`, a change set of origin `job`): the default mapping p_rows of a connector,
-- only for a source that still has no mapping. The source row is locked first, as set_mapping does: an administrator
-- who saves a mapping at the same time either waits for this call, or this call waits for them and then sees their
-- mapping (each statement of this function reads the data committed when it starts) and keeps it. Returns the mapping
-- written; null when the source has a mapping, or is unknown.
create function set_default_mapping(p_code text, p_rows jsonb)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    written jsonb;
begin
    perform 1 from source where code = p_code for update;
    select set_mapping(p_code, p_rows, null) into written
    where not exists (select 1 from source_mapping m join source s on s.id = m.source_id where s.code = p_code);
    return written;
end $$;
