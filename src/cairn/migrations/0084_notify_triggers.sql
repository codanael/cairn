-- Phase 7, step 6: triggers with a scope and a condition (roadmap 7.2, part 3; section 2.5 of the phase 7 design;
-- ADR 0072).
--
-- A trigger says "when events of these types, from these origins, of items of this class, in this organization, and
-- whose item fits this condition happen, call this webhook". Step 5 (migration 0083) made the table with the event
-- types and the organization; this step adds:
--
-- - `origins text[]`: the origins of the change (ui, api, csv, sync, job). Default: every origin but `sync`, so that a
--   first sync of 100,000 items never floods a receiver by mistake.
-- - `class_code text`: the class of the item, with its subclasses (null: every class). No foreign key: the class lives
--   in the module cmdb (ADR 0003); a class that is gone makes the trigger "Needs a fix".
-- - `condition jsonb`: a `where` of the filter engine (ADR 0052), as the search screen builds it. Kept as JSON, checked
--   by `cmdb.filter_check` on save and turned into SQL by `cmdb.filter_sql(query, 'ids')` in the pass, as the data
--   quality rules do (migration 0061): every value of the condition stays in the parameter `$1`.
-- - `state` and `problem`: `needs_fix` with a plain message when the condition (or the class) no longer fits the model
--   (an attribute removed, a list value removed, a class removed). Such a trigger is skipped by the pass, never failed:
--   the other triggers go on. The pass writes this bookkeeping as the owner, without a change set and without a
--   version; a pass that finds the trigger right again sets it back to `ok`. A save of the class or the condition
--   checks them again (CMD01 when they do not fit).
-- - The action stays `webhook` only. Step 7 adds the action `notify` by widening the checks `trigger_action_check` and
--   `trigger_action` and adding a column for the recipients: no rewrite of the table.
--
-- Replaced functions (each from its latest definition):
-- - `notify.collect_rule` of migration 0082: the origins and the types that at least one enabled trigger listens to
--   (the volume guard of ADR 0070). The setting `collect_origins` goes.
-- - `notify.collect` of migration 0083: an event is kept only when one enabled trigger listens to its type from its
--   origin (the pair, not each one apart).
-- - `notify.match` of migration 0083: origins, class subtree and condition, in two steps (below).
-- - `notify.trg_trigger_rules`, `notify.trg_trigger_history`, `notify.trigger_json`, `notify.add_trigger`,
--   `notify.update_trigger` of migration 0083: the new columns.
--
-- Matching (in the pass, as the owner, in the transaction that inserts the events):
-- 1. One statement joins the new events with the enabled triggers of webhooks that are on: type, origin, organization
--    subtree (party.organization_subtree) and class subtree (the paths of cmdb.ci_class). It gives, per trigger, the
--    ids of its events.
-- 2. For a trigger with a condition, one more statement keeps the events whose item is in the result of the filter
--    engine (mode `ids`, with `include_obsolete`), read for the items of those events only (`c.id = any ($3)`, the
--    primary key). The item is read as it is at the pass, not as it was at the event. A deleted item has no live row:
--    a `ci.deleted` event is tested on its type, origin, organization and class only.
-- 3. Its deliveries: at most 100 events each, of one trigger and one organization, in the order of the events.
--
-- Tenancy (unchanged rule of ADR 0071): an event reaches a trigger only when its organization is in the subtree of the
-- organization of the trigger; null means every organization (administrators only make triggers). An organization
-- marked `shared_read` is read by every unit, but its events go only to triggers whose subtree holds it: shared does not
-- mean sent to all.
--
-- No SECURITY DEFINER function. Every table keeps its policies (administrators only, notify.may_manage).
--
-- Undo: create again the functions named above from migrations 0082 and 0083 and the setting `collect_origins` with
-- its check; `alter table notify.trigger drop column origins, drop column class_code, drop column condition, drop
-- column state, drop column problem;` drop the functions notify.trigger_origins_ok, notify.trigger_query and
-- notify.trigger_problem. The triggers keep their types, organization and webhook.

set local search_path = notify, public;

-- 1. Rules on values -------------------------------------------------------------------------------------------------

-- The origins a trigger may listen to: those of cmdb.change_set (migration 0010), at least one.
create function notify.trigger_origins_ok(p_origins text[]) returns boolean
language sql immutable as $$
    select p_origins is not null and cardinality(p_origins) between 1 and 5 and array_position(p_origins, null) is null
           and p_origins <@ array['ui', 'api', 'csv', 'sync', 'job']
$$;

-- The query of the filter engine for a trigger: its class (with subclasses) and its condition, retired and disposed
-- items included (an item that was just retired still has its events).
create function notify.trigger_query(p_class text, p_condition jsonb) returns jsonb
language sql immutable as $$
    select jsonb_build_object('v', 1, 'include_obsolete', true)
           || case when p_class is null then '{}'::jsonb else jsonb_build_object('class', p_class) end
           || case when p_condition is null then '{}'::jsonb else jsonb_build_object('where', p_condition) end
$$;

-- What is wrong with the class and the condition of a trigger, in words; null when they fit the model. The message
-- of the engine names a place in the condition (`where.and[0]`) and never a value. Raises only an error that is not
-- the fault of the condition (SQLSTATE class 40, 53, 57, 58 or XX, as notify.match).
create function notify.trigger_problem(p_class text, p_condition jsonb) returns text
language plpgsql stable set search_path = notify, public as $$
declare
    v_problem text;
begin
    if p_class is null and p_condition is null then
        return null;
    end if;
    if p_class is not null and not exists (select 1 from cmdb.ci_class k where k.code = p_class) then
        return 'the class no longer exists: choose another class';
    end if;
    if p_condition is null then
        return null;
    end if;
    v_problem := cmdb.filter_check(notify.trigger_query(p_class, p_condition)) ->> 0;
    return case when v_problem is null then null else 'the condition: ' || v_problem end;
exception when others then
    get stacked diagnostics v_problem = returned_sqlstate;
    if left(v_problem, 2) in ('40', '53', '57', '58', 'XX') then
        raise;  -- not the fault of the condition (see notify.match)
    end if;
    return 'the condition cannot be read';
end $$;

-- 2. The new columns -------------------------------------------------------------------------------------------------

alter table trigger
    add column origins text[] not null default array['ui', 'api', 'csv', 'job']
        check (notify.trigger_origins_ok(origins)),
    add column class_code text check (class_code is null or class_code ~ '^[a-z][a-z0-9_]{0,62}$'),
    add column condition jsonb
        check (condition is null or (jsonb_typeof(condition) = 'object' and octet_length(condition::text) <= 32768)),
    add column state text not null default 'ok' check (state in ('ok', 'needs_fix')),
    add column problem text check (problem is null or length(problem) <= 1000),
    add constraint trigger_problem check ((state = 'needs_fix') = (problem is not null));
comment on column trigger.origins is 'The origins of the change it listens to (ui, api, csv, sync, job); not sync by '
    'default';
comment on column trigger.class_code is 'Only items of this class and its subclasses (a cmdb.ci_class code); null: all';
comment on column trigger.condition is
    'A `where` of the filter engine (ADR 0052): only events whose item fits it now; ci.deleted is not tested on it';
comment on column trigger.state is
    'needs_fix when its class or condition no longer fits the model (problem says why): the pass skips it';

-- 3. The volume guard ------------------------------------------------------------------------------------------------

-- The setting of step 4 is replaced by the triggers themselves.
delete from setting where key = 'collect_origins';
alter table setting drop constraint setting_value;
alter table setting add constraint setting_value check (case key
    when 'event_days' then jsonb_typeof(value) = 'number' and (value::text) ~ '^[0-9]+$'
        and (value::text)::numeric between 1 and 3650
    when 'delivery_days' then jsonb_typeof(value) = 'number' and (value::text) ~ '^[0-9]+$'
        and (value::text)::numeric between 1 and 3650
    else true end);

-- Replaces notify.collect_rule of migration 0082: the origins and the types that at least one enabled trigger
-- listens to (empty when no trigger is on: a pass keeps no change set and makes no event). Same columns.
create or replace function notify.collect_rule(out origins text[], out types text[])
language sql stable set search_path = notify, public as $$
    select coalesce((select array_agg(distinct o order by o) from trigger t cross join unnest(t.origins) o
                     where t.enabled), '{}'::text[]),
           coalesce((select array_agg(distinct y order by y) from trigger t cross join unnest(t.event_types) y
                     where t.enabled), '{}'::text[])
$$;

-- Replaces notify.collect of migration 0083: the change sets of an origin that no enabled trigger listens to are not
-- read (notify.collect_rule), and an event is kept only when one enabled trigger listens to its type from its origin.
-- Then the events are matched (notify.match) in the same transaction. The answer is unchanged.
create or replace function notify.collect(p_limit int) returns jsonb
language plpgsql set search_path = notify, public as $$
declare
    v_rule record := notify.collect_rule();
    v_taken bigint[];
    v_kept bigint[];
    v_by_type jsonb;
    v_ids bigint[];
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
        where b.org_id is not null and b.type = any (v_rule.types)
          and exists (select 1 from trigger t
                      where t.enabled and b.type = any (t.event_types) and c.origin = any (t.origins))
        order by b.change_set_id, b.at, b.type
        returning event.id, event.type)
    select (select coalesce(jsonb_object_agg(a.type, a.n), '{}'::jsonb)
            from (select x.type, count(*) as n from added x group by x.type) a),
           array(select x.id from added x order by x.id)
    into v_by_type, v_ids;
    if cardinality(v_ids) > 0 then
        perform notify.match(v_ids);
    end if;
    return jsonb_build_object(
        'changes', cardinality(v_taken), 'kept', cardinality(v_kept),
        'events', (select coalesce(sum(value::int), 0) from jsonb_each_text(v_by_type)), 'by_type', v_by_type);
end $$;

-- 4. Matching --------------------------------------------------------------------------------------------------------

-- Replaces notify.match of migration 0083. The deliveries of the events p_events (see the head of this file): one
-- statement for the candidates of every live trigger (type, origin, organization subtree, class subtree); for a trigger
-- with a condition, one statement that keeps the events whose item fits it (ci.deleted is kept without it); then its
-- deliveries of at most 100 events of one organization. A trigger whose class or condition no longer fits the model
-- is set to `needs_fix` (with the message) and skipped; one that fits again is set back to `ok`. An error that is not
-- the fault of the condition (SQLSTATE class 40, 53, 57, 58 or XX: a deadlock, a serialization failure, no resources,
-- a cancel, a system or internal error) is raised again: the whole pass rolls back, its change sets stay pending and
-- the next pass tries again. The state is written only when the trigger has the row_version the pass read, so a fix
-- that an administrator saves during the pass is never overwritten. Returns the number of deliveries made. JIT off: a
-- pass is many short statements.
create or replace function notify.match(p_events bigint[]) returns int
language plpgsql set search_path = notify, public set jit = off as $$
declare
    t record;
    v_ids bigint[];
    v_items uuid[];
    v_query jsonb;
    v_problem text;
    v_state text;
    v_made int := 0;
    v_n int;
begin
    for t in
        with ev as (
            select e.id, e.type, e.origin, e.org_id, e.class_code from event e where e.id = any (p_events)),
        live as (
            select x.id, x.webhook_id, x.event_types, x.origins, x.org_id, x.class_code, x.condition, x.state,
                   x.problem, x.row_version,
                   case when x.class_code is null then null
                        else array(select k.code from cmdb.ci_class k join cmdb.ci_class r on k.path <@ r.path
                                   where r.code = x.class_code) end as classes
            from trigger x join webhook w on w.id = x.webhook_id
            where x.enabled and x.action = 'webhook' and w.enabled),
        scope as (
            select l.id as trigger_id, s.org_id
            from live l cross join lateral party.organization_subtree(l.org_id) s(org_id)
            where l.org_id is not null),
        hit as (
            select l.id as trigger_id, ev.id as event_id
            from ev join live l on ev.type = any (l.event_types) and ev.origin = any (l.origins)
            where (l.org_id is null
                   or exists (select 1 from scope s where s.trigger_id = l.id and s.org_id = ev.org_id))
              and (l.classes is null or ev.class_code = any (l.classes)))
        select l.id, l.webhook_id, l.class_code, l.condition, l.state, l.problem, l.row_version,
               array(select h.event_id from hit h where h.trigger_id = l.id order by h.event_id) as events
        from live l
        where exists (select 1 from hit h where h.trigger_id = l.id)
           or (l.class_code is not null and cardinality(l.classes) = 0)
        order by l.id
    loop
        v_problem := notify.trigger_problem(t.class_code, t.condition);
        v_ids := t.events;
        if v_problem is null and t.condition is not null and cardinality(v_ids) > 0 then
            v_query := notify.trigger_query(t.class_code, t.condition);
            v_items := array(select distinct e.ci_id from event e
                             where e.id = any (v_ids) and e.type <> 'ci.deleted' and e.ci_id is not null);
            begin
                execute format($sql$
select array(
    select e.id from notify.event e
    where e.id = any ($2)
      and (e.type = 'ci.deleted'
           or e.ci_id in (select x.id from (%s
                          ) x where x.id = any ($3)))
    order by e.id)$sql$, cmdb.filter_sql(v_query, 'ids'))
                into v_ids using v_query, v_ids, v_items;
            exception when others then
                get stacked diagnostics v_state = returned_sqlstate, v_problem = message_text;
                if left(v_state, 2) in ('40', '53', '57', '58', 'XX') then
                    raise;  -- not the fault of the condition: the whole pass rolls back and the next one tries again
                end if;
                v_problem := case when v_state = 'CMD01' then 'the condition: ' || left(v_problem, 900)
                                  else 'the condition could not run (error ' || v_state || ')' end;
            end;
        end if;
        if v_problem is not null then
            update trigger x set state = 'needs_fix', problem = v_problem
            where x.id = t.id and x.row_version = t.row_version
              and (x.state, x.problem) is distinct from ('needs_fix', v_problem);
            continue;
        end if;
        if t.state <> 'ok' then
            update trigger x set state = 'ok', problem = null where x.id = t.id and x.row_version = t.row_version;
        end if;
        if cardinality(v_ids) = 0 then
            continue;
        end if;
        with parted as (
            select e.id, e.org_id, (row_number() over (partition by e.org_id order by e.id) - 1) / 100 as part
            from event e where e.id = any (v_ids)),
        added as (
            insert into delivery (webhook_id, trigger_id, org_id, event_ids, created_by)
            select t.webhook_id, t.id, p.org_id, array_agg(p.id order by p.id), 'notify.pump'
            from parted p
            group by p.org_id, p.part
            order by min(p.id)
            returning 1)
        select count(*)::int into v_n from added;
        v_made := v_made + v_n;
    end loop;
    return v_made;
end $$;

-- 5. Rules and versions of a trigger ---------------------------------------------------------------------------------

-- Replaces notify.trg_trigger_rules of migration 0083: the origins, the class and the condition are checked (CMD01
-- with the message of the engine), and a trigger whose class or condition changed is `ok` again. The pass of the
-- worker (the owner with no caller and no change set) may write only `state` and `problem`, without a version.
create or replace function notify.trg_trigger_rules() returns trigger
language plpgsql as $$
declare
    v_cs bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
    v_actor text := (select i.actor from cmdb.change_set_info i where i.id = v_cs);
    v_problem text;
begin
    if v_cs is null then
        if tg_op = 'UPDATE' and rights.current_roles() is null and rights.caller_subject() is null
           and to_jsonb(new) - array['state', 'problem'] = to_jsonb(old) - array['state', 'problem'] then
            return new;  -- the bookkeeping of the pass
        end if;
        raise exception 'no change set: call cmdb.begin_change() first' using errcode = 'CMD01';
    end if;
    if not notify.may_manage() then
        raise exception 'only an administrator changes the triggers' using errcode = 'CMD03';
    end if;
    if tg_op = 'DELETE' then
        return old;
    end if;
    if new.code is null or new.code !~ '^[a-z][a-z0-9-]{0,39}$' then
        raise exception 'the code holds 1 to 40 small letters, digits or -, and starts with a letter'
            using errcode = 'CMD01';
    end if;
    if not notify.label_ok(new.name) then
        raise exception 'the name holds 1 to 200 characters, on one line, and no invisible character'
            using errcode = 'CMD01';
    end if;
    if not notify.trigger_types_ok(new.event_types) then
        raise exception 'choose 1 to 20 event types among those of the events' using errcode = 'CMD01';
    end if;
    if not notify.trigger_origins_ok(new.origins) then
        raise exception 'choose at least one origin among ui, api, csv, sync and job' using errcode = 'CMD01';
    end if;
    if new.org_id is not null and not exists (select 1 from party.organization_info o where o.id = new.org_id) then
        raise exception 'unknown organization' using errcode = 'CMD01';
    end if;
    if new.action = 'webhook' and not exists (select 1 from notify.webhook w where w.id = new.webhook_id) then
        raise exception 'unknown webhook' using errcode = 'CMD01';
    end if;
    if new.condition = 'null'::jsonb then
        new.condition := null;
    end if;
    if tg_op = 'INSERT' or (new.class_code, new.condition) is distinct from (old.class_code, old.condition) then
        if new.class_code is not null and not exists (select 1 from cmdb.ci_class k where k.code = new.class_code) then
            raise exception 'unknown class' using errcode = 'CMD01';
        end if;
        v_problem := notify.trigger_problem(new.class_code, new.condition);
        if v_problem is not null then
            raise exception '%', v_problem using errcode = 'CMD01';
        end if;
        new.state := 'ok';
        new.problem := null;
    elsif (new.state, new.problem) is distinct from (old.state, old.problem) then
        raise exception 'only the pass of the worker sets the state of a trigger' using errcode = 'CMD03';
    end if;
    new.event_types := array(select distinct x from unnest(new.event_types) x order by x);
    new.origins := array(select distinct x from unnest(new.origins) x order by x);
    if tg_op = 'INSERT' then
        new.created_by := v_actor;
        new.created_at := now();
        new.row_version := 1;
    else
        if (new.id, new.code, new.created_by, new.created_at) is distinct from
           (old.id, old.code, old.created_by, old.created_at) then
            raise exception 'the code of a trigger never changes' using errcode = 'CMD01';
        end if;
        new.row_version := old.row_version + 1;
    end if;
    new.updated_by := v_actor;
    new.updated_at := now();
    new.change_set_id := v_cs;
    return new;
end $$;

-- Replaces notify.trg_trigger_history of migration 0083: the version holds the origins, the class and the condition;
-- the bookkeeping of the pass (state and problem, same row_version) is not a version.
create or replace function notify.trg_trigger_history() returns trigger
language plpgsql as $$
declare
    r notify.trigger;
begin
    if tg_op = 'DELETE' then
        r := old;
    elsif tg_op = 'UPDATE' and new.row_version = old.row_version then
        return null;
    else
        r := new;
    end if;
    insert into notify.history (kind, code, op, snapshot, actor, change_set_id)
    select 'trigger', r.code, lower(tg_op),
           jsonb_build_object('name', r.name, 'description', r.description, 'event_types', to_jsonb(r.event_types),
                              'origins', to_jsonb(r.origins), 'org_id', r.org_id, 'class_code', r.class_code,
                              'condition', r.condition, 'action', r.action, 'webhook', wh.code,
                              'enabled', r.enabled, 'row_version', r.row_version),
           w.actor, w.change_set_id
    from notify.change_actor() w left join notify.webhook wh on wh.id = r.webhook_id;
    return null;
end $$;

-- 6. What the API calls ----------------------------------------------------------------------------------------------

-- Replaces notify.trigger_json of migration 0083: with the origins, the class (code and label), the condition, the
-- state and its problem.
create or replace function notify.trigger_json(t notify.trigger) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'code', t.code, 'name', t.name, 'description', t.description, 'event_types', to_jsonb(t.event_types),
        'origins', to_jsonb(t.origins),
        'organization', case when t.org_id is not null then jsonb_build_object(
            'id', t.org_id, 'name', (select o.name from party.organization_info o where o.id = t.org_id)) end,
        'class_code', t.class_code,
        'class_label', (select k.label from cmdb.ci_class k where k.code = t.class_code),
        'condition', t.condition, 'state', t.state, 'problem', t.problem,
        'action', t.action, 'webhook', (select w.code from notify.webhook w where w.id = t.webhook_id),
        'enabled', t.enabled, 'created_by', t.created_by, 'created_at', t.created_at, 'updated_by', t.updated_by,
        'updated_at', t.updated_at, 'row_version', t.row_version)
$$;

-- Replaces notify.add_trigger of migration 0083. p holds code, name, description, event_types, origins (default:
-- every origin but sync), organization_id, class_code, condition, webhook (a code), enabled. CMD01 for an unknown
-- webhook, class or organization, and for a condition that does not fit the model.
create or replace function notify.add_trigger(p jsonb) returns jsonb
language plpgsql as $$
declare
    v_hook uuid := (select w.id from notify.webhook w where w.code = p ->> 'webhook');
    t notify.trigger;
begin
    if v_hook is null then
        raise exception 'unknown webhook' using errcode = 'CMD01';
    end if;
    insert into notify.trigger (code, name, description, event_types, origins, org_id, class_code, condition, action,
                                webhook_id, enabled, created_by, updated_by, change_set_id)
    values (p ->> 'code', p ->> 'name', p ->> 'description', array(select jsonb_array_elements_text(p -> 'event_types')),
            case when jsonb_typeof(p -> 'origins') = 'array' then array(select jsonb_array_elements_text(p -> 'origins'))
                 else array['ui', 'api', 'csv', 'job'] end,
            (p ->> 'organization_id')::uuid, p ->> 'class_code', nullif(p -> 'condition', 'null'::jsonb), 'webhook',
            v_hook, coalesce((p ->> 'enabled')::boolean, true), '', '', 0)
    returning * into t;
    return notify.trigger_json(t);
end $$;

-- Replaces notify.update_trigger of migration 0083. p_changes holds the keys to change (name, description,
-- event_types, origins, organization_id, class_code, condition, webhook, enabled; a null organization_id means every
-- organization, a null class_code every class, a null condition none). Null when there is no such trigger;
-- `{"stale": true}` when p_row_version is given and the trigger changed since.
create or replace function notify.update_trigger(p_code text, p_changes jsonb, p_row_version int) returns jsonb
language plpgsql as $$
declare
    t notify.trigger;
    v_hook uuid;
begin
    select * into t from notify.trigger where code = p_code for update;
    if t.id is null then
        return null;
    end if;
    if p_row_version is not null and p_row_version <> t.row_version then
        return jsonb_build_object('stale', true);
    end if;
    if p_changes ? 'webhook' then
        v_hook := (select w.id from notify.webhook w where w.code = p_changes ->> 'webhook');
        if v_hook is null then
            raise exception 'unknown webhook' using errcode = 'CMD01';
        end if;
    end if;
    update notify.trigger x
    set name = case when p_changes ? 'name' then p_changes ->> 'name' else x.name end,
        description = case when p_changes ? 'description' then p_changes ->> 'description' else x.description end,
        event_types = case when p_changes ? 'event_types'
                           then array(select jsonb_array_elements_text(p_changes -> 'event_types'))
                           else x.event_types end,
        origins = case when p_changes ? 'origins'
                       then array(select jsonb_array_elements_text(p_changes -> 'origins'))
                       else x.origins end,
        org_id = case when p_changes ? 'organization_id' then (p_changes ->> 'organization_id')::uuid
                      else x.org_id end,
        class_code = case when p_changes ? 'class_code' then p_changes ->> 'class_code' else x.class_code end,
        condition = case when p_changes ? 'condition' then nullif(p_changes -> 'condition', 'null'::jsonb)
                         else x.condition end,
        webhook_id = coalesce(v_hook, x.webhook_id),
        enabled = case when p_changes ? 'enabled' then (p_changes ->> 'enabled')::boolean else x.enabled end
    where x.id = t.id
    returning * into t;
    return notify.trigger_json(t);
end $$;
