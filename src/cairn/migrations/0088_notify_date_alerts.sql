-- Phase 7, step 10: alerts before a date (roadmap 7.3, part 4; sections 2.4, 2.6 and 2.7 of the phase 7 design;
-- ADR 0076).
--
-- An alert says "tell these people N days before this date of these items": the end of support of an item, or an
-- attribute of type date (for example the end of a licence). Administrators only, as triggers.
--
-- - `notify.date_alert`: `code`, `name`, `description`, `scope` (a query of the filter engine, ADR 0052: `v`, `class`
--   and `where`), `date_field` (`end_of_support`, or `attr:<code>` of an attribute of type date), `days_before` (1 to
--   10 thresholds of 0 to 3,650 days, kept from the largest to the smallest, for example {90, 30, 7}), `recipients`
--   (people, teams, contact roles of the item, as a trigger with the action notify: migration 0085), `org_id` (the
--   organization and its subtree; null: every organization), `enabled`, and `state` / `problem` ("Needs a fix" when
--   the scope or the date field no longer fits the model, as triggers: the nightly job skips it, the other alerts go
--   on). Versions in notify.history (kind `date_alert`).
-- - `notify.date_alert_sent`: `(alert_id, ci_id, date_value, days)`, unique: an alert fires once per item, date and
--   threshold. When the date of an item changes, the row of the old date does not match, so the alert can fire
--   again. A row whose date has passed is deleted by the next run of its alert.
-- - Which threshold fires: on night D, an item whose date is E (E >= D) has E - D days left. The thresholds reached are
--   those with days >= E - D; only the smallest of them fires, and only when no row of this item and date has a
--   threshold that small or smaller. So "at most N days left", not "exactly N": a night that was missed is caught up
--   the next night, and an item first seen with 25 days left and {90, 30, 7} gives one alert (30), not two; 90 never
--   fires later for that date, because the days left only go down. A past date never fires.
-- - `notify.date_alert_run(alert, day)`: one alert on night `day` (given by the job, so the tests give the clock), in
--   one set-based statement: the items of the scope (cmdb.filter_sql, mode `hit`, with the expression of the date read
--   from cmdb.filter_field), in the organization subtree, whose date is within a threshold and not sent yet; it
--   records them in date_alert_sent, inserts one event `date.approaching` per item (as `cairn.notify.api.emit` does:
--   `pending`, origin job, no change set) and deletes the rows of past dates of this alert. Nothing per item.
-- - `notify.event.pending`: an event made outside a change set waits for the next pass of the pump. `notify.emit(p)`
--   (for `cairn.notify.api.emit`, for modules without a change set: question 15 of the design) inserts such events.
--   The type `date.approaching` is added to the events and to the types a trigger may listen to.
-- - The pass (`notify.collect`) takes the pending events (`skip locked`, at most 10,000 a pass), matches them with the
--   triggers as the others, and `notify.tell_date_alerts` writes the lines of kind `date_alert`: the recipients of the
--   alert who may read the organization of the item (notify.person_reads). One line per person, alert, night and
--   organization, with item_count (unique index): 300 items of one night give one line, not 300. The mail follows
--   `email_alerts` (notify.email_wanted, migration 0086, unchanged).
-- - `notify.date_alert_preview(p, day)`: how many items would fire on night `day` (as the caller: the items they read),
--   with no write.
-- - The job `notify.date_alerts` (schedule `date_alerts`, every night at 02:15 UTC) runs each alert that is on, in its
--   own transaction with a time limit.
-- - Two seeded alerts, off: "End of support in 90, 30 and 7 days, to the owner" and "Licence end date" (the attribute
--   licence_end of the class software_licence, migration 0052).
--
-- Replaced functions (each from its latest definition):
-- - `notify.collect(int, boolean)` of migration 0087: the pending events, their match and their lines; the answer of a
--   pass that took some also says `emitted` and `date_alerts`.
-- - `notify.trigger_types_ok(text[])` of migration 0083: `date.approaching` too.
-- - `notify.delivery_body(notify.delivery, text)` of migration 0083: an event `date.approaching` also has `date_alert`
--   (the name of the alert, the field and its label, the date, the days and the days left; no id).
--
-- No SECURITY DEFINER function. The worker runs the alerts and writes the lines as the owner of the tables; the
-- preview runs as the caller.
--
-- Undo: `delete from jobs.job_schedule where name = 'date_alerts';` drop the tables notify.date_alert_sent and
-- notify.date_alert and the functions of this file; `drop index notify.notification_date_alert_once, notify.event_pending;`
-- `delete from notify.history where kind = 'date_alert'; delete from notify.notification where kind = 'date_alert';
-- delete from notify.event where type = 'date.approaching';`
-- `alter table notify.event drop column pending;` put back the checks event_type_check (migration 0082) and
-- history_kind_check (migration 0083); remove date.approaching from the event types of the triggers that have it and
-- create notify.trigger_types_ok and notify.delivery_body of migration 0083 and notify.collect of migration 0087 again.

set local search_path = notify, public;

-- 1. Events made outside a change set --------------------------------------------------------------------------------

alter table event drop constraint event_type_check;
alter table event add constraint event_type_check
    check (type in ('ci.created', 'ci.updated', 'ci.deleted', 'ci.restored', 'ci.lifecycle_changed', 'ci.moved',
                    'ci.moved_out', 'rel.created', 'rel.deleted', 'note.added', 'attachment.added', 'link.added',
                    'ticket.linked', 'date.approaching'));
-- A constant default: the table is not written again. The old events were read already.
alter table event add column pending boolean not null default false;
comment on column event.pending is
    'An event made outside a change set (cairn.notify.api.emit, the alerts before a date) that waits for the pump';
create index event_pending on event (id) where pending;

-- Replaces notify.trigger_types_ok of migration 0083: a trigger may listen to date.approaching too.
create or replace function notify.trigger_types_ok(p_types text[]) returns boolean
language sql immutable as $$
    select p_types is not null and cardinality(p_types) between 1 and 20 and array_position(p_types, null) is null
           and p_types <@ array['ci.created', 'ci.updated', 'ci.deleted', 'ci.restored', 'ci.lifecycle_changed',
                                'ci.moved', 'ci.moved_out', 'rel.created', 'rel.deleted', 'note.added',
                                'attachment.added', 'link.added', 'ticket.linked', 'date.approaching']
$$;

-- Events of a module that works without a change set (cairn.notify.api.emit, question 15 of the design), for the job
-- worker (as the owner of the tables). p is an array of objects: type, org_id (required), ci_id, class_code,
-- subject_name, actor (required) and data (an object). Origin job, no change set; each waits for the next pass of the
-- pump (`pending`). Returns how many were inserted. An unknown type or a missing organization is refused (CMD01).
create function notify.emit(p jsonb) returns int
language plpgsql set search_path = notify, public as $$
declare
    v_n int;
begin
    if p is null or jsonb_typeof(p) <> 'array' then
        raise exception 'the events are a JSON array' using errcode = 'CMD01';
    end if;
    if exists (select 1 from jsonb_array_elements(p) x
               where jsonb_typeof(x) <> 'object' or x ->> 'org_id' is null or coalesce(x ->> 'actor', '') = ''
                  or x ->> 'type' is null
                  or (x ? 'data' and jsonb_typeof(x -> 'data') <> 'object')) then
        raise exception 'each event needs a type, an organization and an actor' using errcode = 'CMD01';
    end if;
    insert into event (type, at, org_id, ci_id, class_code, subject_name, origin, actor, data, pending)
    select x ->> 'type', now(), (x ->> 'org_id')::uuid, (x ->> 'ci_id')::uuid, x ->> 'class_code', x ->> 'subject_name',
           'job', x ->> 'actor', coalesce(x -> 'data', '{}'::jsonb), true
    from jsonb_array_elements(p) with ordinality as e(x, n)
    order by e.n;
    get diagnostics v_n = row_count;
    return v_n;
exception when check_violation then
    raise exception 'unknown type of event' using errcode = 'CMD01';
end $$;
revoke execute on function notify.emit(jsonb) from public;

-- 2. Alerts ----------------------------------------------------------------------------------------------------------

-- The thresholds of an alert: 1 to 10 whole numbers of days, 0 to 3,650 each, no null.
create function notify.days_before_ok(p_days int[]) returns boolean
language sql immutable as $$
    select p_days is not null and cardinality(p_days) between 1 and 10 and array_position(p_days, null) is null
           and not exists (select 1 from unnest(p_days) d where d < 0 or d > 3650)
$$;

-- The query of the engine of an alert: its scope, without columns, sort or date (the items as they are now).
create function notify.date_alert_query(p_scope jsonb) returns jsonb
language sql immutable as $$
    select (coalesce(p_scope, '{}'::jsonb) - array['columns', 'sort', 'at']) || jsonb_build_object('v', 1)
$$;

-- What is wrong with the scope and the date field of an alert, in words; null when they fit the model. The message of
-- the engine names a place in the scope and never a value. Raises only an error that is not the fault of the alert
-- (SQLSTATE class 40, 53, 57, 58 or XX, as notify.trigger_problem).
create function notify.date_alert_problem(p_scope jsonb, p_field text) returns text
language plpgsql stable set search_path = notify, public as $$
declare
    v_query jsonb := notify.date_alert_query(p_scope);
    v_problem text;
    v_kind text;
begin
    if p_scope is null or jsonb_typeof(p_scope) <> 'object' then
        return 'the scope is not a query';
    end if;
    if p_scope ? 'at' and p_scope -> 'at' <> 'null'::jsonb then
        return 'the scope: an alert reads the items as they are now, remove the date';
    end if;
    v_problem := cmdb.filter_check(v_query) ->> 0;
    if v_problem is not null then
        return 'the scope: ' || v_problem;
    end if;
    begin
        select f.f_kind into v_kind
        from cmdb.filter_field(p_field, cmdb.filter_classes(v_query), '{}'::text[]) f;
    exception when sqlstate 'CMD01' then
        get stacked diagnostics v_problem = message_text;
        return 'the date field: ' || v_problem;
    end;
    if v_kind is distinct from 'date' then
        return 'the date field is not a date: choose end_of_support or an attribute of type date';
    end if;
    return null;
exception when others then
    get stacked diagnostics v_problem = returned_sqlstate;
    if left(v_problem, 2) in ('40', '53', '57', '58', 'XX') then
        raise;
    end if;
    return 'the scope cannot be read';
end $$;

-- The label of the date field of an alert: "End of support", or the label of the attribute (its first definition).
create function notify.date_field_label(p_field text) returns text
language sql stable set search_path = notify, public as $$
    select case when p_field = 'end_of_support' then 'End of support'
                else (select a.label from cmdb.attr_def a where a.code = substr(p_field, 6)
                      order by a.class_id limit 1) end
$$;


create table date_alert (
    id            uuid primary key default uuidv7(),
    code          text not null unique check (code ~ '^[a-z][a-z0-9-]{0,39}$'),
    name          text not null check (notify.label_ok(name)),
    description   text check (description is null or length(description) <= 2000),
    scope         jsonb not null check (jsonb_typeof(scope) = 'object' and octet_length(scope::text) <= 32768),
    date_field    text not null check (date_field = 'end_of_support' or date_field ~ '^attr:[a-z][a-z0-9_]{0,62}$'),
    days_before   int[] not null check (notify.days_before_ok(days_before)),
    recipients    jsonb not null check (notify.recipients_ok(recipients)),
    org_id        uuid,  -- the organization and its subtree; null: every organization; a party.organization_info
    enabled       boolean not null default true,
    state         text not null default 'ok' check (state in ('ok', 'needs_fix')),
    problem       text check (problem is null or length(problem) <= 1000),
    created_by    text not null,
    created_at    timestamptz not null default now(),
    updated_by    text not null,
    updated_at    timestamptz not null default now(),
    change_set_id bigint not null,  -- of the last change; a cmdb.change_set_info
    row_version   int not null default 1,
    constraint date_alert_problem check ((state = 'needs_fix') = (problem is not null))
);
comment on table date_alert is
    'Alerts before a date (ADR 0076): tell these people N days before this date of the items of the scope. '
    'Administrators only';
comment on column date_alert.scope is 'A query of the filter engine (ADR 0052): v, class and where';
comment on column date_alert.date_field is 'end_of_support, or attr:<code> of an attribute of type date';
comment on column date_alert.days_before is 'The thresholds in days, largest first; only the smallest reached fires';
comment on column date_alert.state is
    'needs_fix when its scope or date field no longer fits the model (problem says why): the nightly job skips it';

create table date_alert_sent (
    alert_id   uuid not null references date_alert (id) on delete cascade,
    ci_id      uuid not null,  -- a cmdb.ci_info
    date_value date not null,
    days       int not null,
    sent_at    timestamptz not null default now(),
    primary key (alert_id, ci_id, date_value, days)
);
comment on table date_alert_sent is
    'The thresholds an alert fired for an item and a date (ADR 0076): each fires once per item, date and threshold';

-- Replaces notify.delivery_body of migration 0083 (same arguments): an event `date.approaching` also has `date_alert`
-- (the name of the alert, the field and its label, the date, the days of the threshold and the days left). No id of
-- the alert: the receiver of a webhook is outside of Cairn.
create or replace function notify.delivery_body(d notify.delivery, p_public text) returns jsonb
language sql stable set search_path = notify, public as $$
    select case when d.test then
        jsonb_build_object('events', jsonb_build_array(jsonb_build_object(
            'id', null, 'type', 'test.ping', 'time', d.created_at,
            'webhook', (select w.code from webhook w where w.id = d.webhook_id))))
    else jsonb_build_object('events', coalesce((
        select jsonb_agg(jsonb_build_object(
            'id', e.id, 'type', e.type, 'time', e.at,
            'organization', jsonb_build_object('id', e.org_id, 'name', o.name),
            'item', case when e.ci_id is not null then jsonb_build_object(
                         'id', e.ci_id, 'name', e.subject_name, 'class', e.class_code) end,
            'changed', to_jsonb(e.changed), 'actor', e.actor, 'origin', e.origin,
            'reason', c.reason, 'ticket', c.ticket_ref,
            'links', case when e.ci_id is not null and p_public is not null then jsonb_build_object(
                          'api', p_public || '/cis/' || e.ci_id, 'ui', p_public || '/ui/cis/' || e.ci_id) end)
            || case when e.type = 'date.approaching' then jsonb_build_object('date_alert', jsonb_build_object(
                   'name', a.name, 'field', e.data -> 'field',
                   'field_label', notify.date_field_label(e.data ->> 'field'),
                   'date', e.data -> 'date', 'days', e.data -> 'days', 'days_left', e.data -> 'days_left'))
               else '{}'::jsonb end
            order by e.id)
        from event e
        left join party.organization_info o on o.id = e.org_id
        left join cmdb.change_set_info c on c.id = e.change_set_id
        left join notify.date_alert a on e.type = 'date.approaching' and a.id = (e.data ->> 'alert_id')::uuid
        where e.id = any (d.event_ids)), '[]'::jsonb)) end
$$;
revoke execute on function notify.delivery_body(notify.delivery, text) from public;

-- Versions of alerts in notify.history.
alter table history drop constraint history_kind_check;
alter table history add constraint history_kind_check check (kind in ('webhook', 'trigger', 'date_alert'));

-- What is wrong with new recipients, in words; null when every person and team is known and active and every contact
-- role is known and in use. The form is checked by notify.recipients_ok.
create function notify.recipients_problem(p jsonb) returns text
language sql stable set search_path = notify, public as $$
    select case
        when exists (select 1 from jsonb_array_elements_text(coalesce(p -> 'people', '[]'::jsonb)) x
                     where not exists (select 1 from party.grantee_info g
                                       where g.id = x::uuid and g.kind = 'person' and g.active))
            then 'a person of the recipients is unknown or no longer active'
        when exists (select 1 from jsonb_array_elements_text(coalesce(p -> 'teams', '[]'::jsonb)) x
                     where not exists (select 1 from party.grantee_info g
                                       where g.id = x::uuid and g.kind = 'team' and g.active))
            then 'a team of the recipients is unknown or no longer active'
        when exists (select 1 from jsonb_array_elements_text(coalesce(p -> 'contact_roles', '[]'::jsonb)) x
                     where not exists (select 1 from party.contact_role r where r.code = x and r.active))
            then 'a contact role of the recipients is unknown or no longer used'
    end
$$;

-- An alert: only who manages them (CMD03), in a change set. The worker (no change set, no roles) may only write the
-- state and the problem (the bookkeeping of the run: no version). The code never changes. A new or changed scope or
-- date field must fit the model, new or changed recipients must exist and be active (CMD01); the thresholds are kept
-- largest first, each once; the recipients in order, each once.
create function notify.trg_date_alert_rules() returns trigger
language plpgsql as $$
declare
    v_cs bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
    v_actor text := (select i.actor from cmdb.change_set_info i where i.id = v_cs);
    v_problem text;
begin
    if v_cs is null then
        if tg_op = 'UPDATE' and rights.current_roles() is null and rights.caller_subject() is null
           and to_jsonb(new) - array['state', 'problem'] = to_jsonb(old) - array['state', 'problem'] then
            return new;  -- the bookkeeping of the run
        end if;
        raise exception 'no change set: call cmdb.begin_change() first' using errcode = 'CMD01';
    end if;
    if not notify.may_manage() then
        raise exception 'only an administrator changes the alerts before a date' using errcode = 'CMD03';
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
    if not notify.days_before_ok(new.days_before) then
        raise exception 'give 1 to 10 numbers of days before the date, each from 0 to 3650' using errcode = 'CMD01';
    end if;
    if new.org_id is not null and not exists (select 1 from party.organization_info o where o.id = new.org_id) then
        raise exception 'unknown organization' using errcode = 'CMD01';
    end if;
    if not notify.recipients_ok(new.recipients) then
        raise exception 'choose at least one person, team or contact role (at most 50 of each)' using errcode = 'CMD01';
    end if;
    if tg_op = 'INSERT' or new.recipients is distinct from old.recipients then
        v_problem := notify.recipients_problem(new.recipients);
        if v_problem is not null then
            raise exception '%', v_problem using errcode = 'CMD01';
        end if;
    end if;
    new.recipients := jsonb_build_object(
        'people', to_jsonb(array(select distinct lower(x)
                                 from jsonb_array_elements_text(coalesce(new.recipients -> 'people', '[]'::jsonb)) x
                                 order by 1)),
        'teams', to_jsonb(array(select distinct lower(x)
                                from jsonb_array_elements_text(coalesce(new.recipients -> 'teams', '[]'::jsonb)) x
                                order by 1)),
        'contact_roles', to_jsonb(array(select distinct x
                                        from jsonb_array_elements_text(
                                            coalesce(new.recipients -> 'contact_roles', '[]'::jsonb)) x
                                        order by 1)));
    if tg_op = 'INSERT' or (new.scope, new.date_field) is distinct from (old.scope, old.date_field) then
        new.scope := notify.date_alert_query(new.scope);
        v_problem := notify.date_alert_problem(new.scope, new.date_field);
        if v_problem is not null then
            raise exception '%', v_problem using errcode = 'CMD01';
        end if;
        new.state := 'ok';
        new.problem := null;
    elsif (new.state, new.problem) is distinct from (old.state, old.problem) then
        raise exception 'only the nightly job sets the state of an alert' using errcode = 'CMD03';
    end if;
    new.days_before := array(select distinct d from unnest(new.days_before) d order by d desc);
    if tg_op = 'INSERT' then
        new.created_by := v_actor;
        new.created_at := now();
        new.row_version := 1;
    else
        if (new.id, new.code, new.created_by, new.created_at) is distinct from
           (old.id, old.code, old.created_by, old.created_at) then
            raise exception 'the code of an alert never changes' using errcode = 'CMD01';
        end if;
        new.row_version := old.row_version + 1;
    end if;
    new.updated_by := v_actor;
    new.updated_at := now();
    new.change_set_id := v_cs;
    return new;
end $$;

create trigger date_alert_0_rules before insert or update or delete on date_alert
    for each row execute function notify.trg_date_alert_rules();

-- A version of an alert for each write (not for the bookkeeping of the run), in notify.history.
create function notify.trg_date_alert_history() returns trigger
language plpgsql as $$
declare
    r notify.date_alert;
begin
    if tg_op = 'DELETE' then
        r := old;
    elsif tg_op = 'UPDATE' and new.row_version = old.row_version then
        return null;
    else
        r := new;
    end if;
    insert into notify.history (kind, code, op, snapshot, actor, change_set_id)
    select 'date_alert', r.code, lower(tg_op),
           jsonb_build_object('name', r.name, 'description', r.description, 'scope', r.scope,
                              'date_field', r.date_field, 'days_before', to_jsonb(r.days_before),
                              'recipients', r.recipients, 'org_id', r.org_id, 'enabled', r.enabled,
                              'row_version', r.row_version),
           w.actor, w.change_set_id
    from notify.change_actor() w;
    return null;
end $$;

create trigger date_alert_history after insert or update or delete on date_alert
    for each row execute function notify.trg_date_alert_history();

-- Administrators only (notify.may_manage), as the triggers. Only the worker writes the sent thresholds.
alter table date_alert enable row level security;
create policy date_alert_admin on date_alert to cairn_scoped
    using (notify.may_manage()) with check (notify.may_manage());
alter table date_alert_sent enable row level security;
create policy date_alert_sent_admin on date_alert_sent for select to cairn_scoped using (notify.may_manage());
grant select, insert, update, delete on date_alert to cairn_scoped;
grant select on date_alert_sent to cairn_scoped;

-- 3. The statement of an alert ---------------------------------------------------------------------------------------

-- The statement of the alerts before a date, for query p_query and date field p_field (an expression read from the
-- engine, cmdb.filter_field, for the alias `c`: no value of the alert is in the text). Parameters: $1 the query
-- (jsonb), $2 the night (date), $3 the thresholds (int[]), $4 the organizations (uuid[]; null: every one), $5 the
-- alert (uuid; null for an alert not saved yet), $6 its code, $7 its date field. The items `fresh` are those whose date
-- is today or later and at most the largest threshold away, with the smallest threshold reached (`days`), for which no
-- row of date_alert_sent of this alert, item and date has a threshold that small or smaller.
-- - p_run false: `{items, thresholds: [{days, items}]}`, the count of those items (the preview: no write).
-- - p_run true: records them, inserts one pending event `date.approaching` per item and deletes the rows of this alert
--   whose date has passed; `{items, cleared}`. Each data-modifying part runs to its end.
create function notify.date_alert_sql(p_query jsonb, p_field text, p_run boolean) returns text
language plpgsql stable set search_path = notify, public as $$
declare
    v_expr text;
    v_kind text;
begin
    select f.f_expr, f.f_kind into v_expr, v_kind
    from cmdb.filter_field(p_field, cmdb.filter_classes(p_query), '{}'::text[]) f;
    if v_kind is distinct from 'date' then
        raise exception 'the date field is not a date: choose end_of_support or an attribute of type date'
            using errcode = 'CMD01';
    end if;
    return format($sql$
with hit as (
    select c.id, c.org_id, c.name, c.class_id, %2$s as due
    from (%1$s
    ) c
    where $4::uuid[] is null or c.org_id = any ($4::uuid[])),
due as (
    select h.id, h.org_id, h.name, h.class_id, h.due,
           (select min(d.d) from unnest($3::int[]) d (d) where d.d >= h.due - $2::date) as days
    from hit h
    where h.due >= $2::date and h.due - $2::date <= (select max(d.d) from unnest($3::int[]) d (d))),
fresh as materialized (
    select d.* from due d
    where not exists (select 1 from notify.date_alert_sent s
                      where s.alert_id = $5::uuid and s.ci_id = d.id and s.date_value = d.due and s.days <= d.days))
%3$s$sql$,
        cmdb.filter_sql(p_query, 'hit'), v_expr,
        case when not p_run then $sql$
select jsonb_build_object(
    'items', (select count(*) from fresh),
    'thresholds', coalesce((select jsonb_agg(jsonb_build_object('days', x.days, 'items', x.n) order by x.days desc)
                            from (select f.days, count(*) as n from fresh f group by f.days) x), '[]'::jsonb))$sql$
        else $sql$,
recorded as (
    insert into notify.date_alert_sent (alert_id, ci_id, date_value, days)
    select $5::uuid, f.id, f.due, f.days from fresh f
    on conflict do nothing
    returning ci_id),
emitted as (
    insert into notify.event (type, at, org_id, ci_id, class_code, subject_name, origin, actor, data, pending)
    select 'date.approaching', now(), f.org_id, f.id, k.code, f.name, 'job', 'notify.date_alerts',
           jsonb_build_object('alert_id', $5::uuid, 'alert', $6::text, 'field', $7::text, 'date', f.due,
                              'days', f.days, 'days_left', f.due - $2::date, 'night', $2::date),
           true
    from fresh f
    join recorded r on r.ci_id = f.id
    left join cmdb.ci_class k on k.id = f.class_id
    order by f.id
    returning 1),
gone as (
    delete from notify.date_alert_sent s where s.alert_id = $5::uuid and s.date_value < $2::date
    returning 1)
select jsonb_build_object('items', (select count(*) from emitted), 'cleared', (select count(*) from gone))$sql$
        end);
end $$;

-- Run alert p_alert for night p_day (the job notify.date_alerts, as the owner of the tables): one set-based statement
-- (notify.date_alert_sql). An alert whose scope or date field no longer fits the model is marked needs_fix with a plain
-- message and skipped; one that fits again is ok again. Two runs of one alert never overlap: a run that finds the
-- advisory lock taken answers `{skipped: true}` and does nothing (the holder, or the next night, tells what is due:
-- only what is recorded in date_alert_sent is told). Null when the alert is gone or off. The caller sets the time limit (statement_timeout).
create function notify.date_alert_run(p_alert uuid, p_day date) returns jsonb
language plpgsql set search_path = notify, public set jit = off as $$
declare
    a notify.date_alert;
    v_query jsonb;
    v_orgs uuid[];
    v_problem text;
    v_state text;
    v_answer jsonb;
begin
    if not pg_try_advisory_xact_lock(hashtextextended('notify.date_alert:' || p_alert::text, 0)) then
        return jsonb_build_object('skipped', true);
    end if;
    select * into a from date_alert where id = p_alert and enabled;
    if not found then
        return null;
    end if;
    v_problem := notify.date_alert_problem(a.scope, a.date_field);
    if v_problem is null then
        v_query := notify.date_alert_query(a.scope);
        if a.org_id is not null then
            v_orgs := array(select s.id from party.organization_subtree(a.org_id) s (id));
        end if;
        begin
            execute notify.date_alert_sql(v_query, a.date_field, true)
                into v_answer using v_query, p_day, a.days_before, v_orgs, a.id, a.code, a.date_field;
        exception when others then
            get stacked diagnostics v_state = returned_sqlstate, v_problem = message_text;
            if left(v_state, 2) in ('40', '53', '57', '58', 'XX') then
                raise;  -- not the fault of the alert (a time limit included: the job notes it)
            end if;
            v_problem := case when v_state = 'CMD01' then 'the scope: ' || left(v_problem, 900)
                              else 'the alert could not run (error ' || v_state || ')' end;
        end;
    end if;
    if v_problem is not null then
        update date_alert x set state = 'needs_fix', problem = v_problem
        where x.id = a.id and x.row_version = a.row_version
          and (x.state, x.problem) is distinct from ('needs_fix', v_problem);
        return jsonb_build_object('alert', a.code, 'needs_fix', true, 'items', 0);
    end if;
    if a.state <> 'ok' then
        update date_alert x set state = 'ok', problem = null where x.id = a.id and x.row_version = a.row_version;
    end if;
    return jsonb_build_object('alert', a.code, 'needs_fix', false) || v_answer;
end $$;
revoke execute on function notify.date_alert_run(uuid, date) from public;

-- An alert that the time limit stopped: needs a fix, with a plain message. Its sent thresholds stay.
create function notify.date_alert_failed(p_alert uuid, p_message text) returns void
language sql set search_path = notify, public as $$
    update date_alert set state = 'needs_fix', problem = left(p_message, 900)
    where id = p_alert and (state, problem) is distinct from ('needs_fix', left(p_message, 900))
$$;
revoke execute on function notify.date_alert_failed(uuid, text) from public;

-- The alerts that are on, in order: the job runs each in its own transaction.
create function notify.date_alerts_on() returns jsonb
language sql stable set search_path = notify, public as $$
    select coalesce(jsonb_agg(a.id order by a.code), '[]'::jsonb) from date_alert a where a.enabled
$$;
revoke execute on function notify.date_alerts_on() from public;

-- 4. The lines of the alerts -----------------------------------------------------------------------------------------

-- One line per person, alert, night and organization, also when a pass takes the events of one night in parts.
create unique index notification_date_alert_once
    on notification (person_id, (params ->> 'alert'), (params ->> 'night'), org_id) where kind = 'date_alert';

-- The lines of the events `date.approaching` of the alerts among p_events, in the pass, as the owner. The recipients
-- of the alert of each event: its people, the members of its teams, and the contacts of the item with its roles. A
-- person gets a line only for an organization they may read (notify.person_reads). One line per person, alert, night
-- and organization with the count of its items (a pass that meets the same night again adds to the count); `ci_id`,
-- the item and its date when the line is about one item. Events of an alert that is gone are dropped. Returns the
-- number of lines made or grown.
create function notify.tell_date_alerts(p_events bigint[]) returns int
language sql set search_path = notify, public as $$
    with ev as materialized (
        select e.id, e.org_id, e.ci_id, e.class_code, e.subject_name, e.data, (e.data ->> 'alert_id')::uuid as alert_id
        from event e
        where e.id = any (p_events) and e.type = 'date.approaching' and e.change_set_id is null
          and e.data ? 'alert_id' and e.ci_id is not null),
    alerts as (
        select a.id, a.code, a.name, a.date_field, a.recipients,
               array(select x::uuid from jsonb_array_elements_text(a.recipients -> 'people') x)
               || array(select x::uuid from jsonb_array_elements_text(a.recipients -> 'teams') x) as parties,
               array(select jsonb_array_elements_text(a.recipients -> 'contact_roles')) as roles
        from date_alert a
        where a.id in (select ev.alert_id from ev)),
    fixed as (
        select distinct a.id as alert_id, p.person_id
        from alerts a cross join lateral party.people_of(a.parties) p),
    contact as (
        select distinct ev.id as event_id, p.person_id
        from ev
        join alerts a on a.id = ev.alert_id
        join party.ci_contact_info k on k.ci_id = ev.ci_id and k.role = any (a.roles)
        cross join lateral party.people_of(array[k.party_id]) p),
    pairs as (
        select f.person_id, ev.id as event_id from ev join fixed f on f.alert_id = ev.alert_id
        union
        select c.person_id, c.event_id from contact c),
    readers as (
        select r.person_id, r.org_id
        from (select distinct p.person_id, ev.org_id from pairs p join ev on ev.id = p.event_id) r
        where notify.person_reads(r.person_id, r.org_id)),
    grouped as (
        select p.person_id, ev.alert_id, ev.org_id, ev.data ->> 'night' as night,
               count(distinct ev.ci_id)::int as items,
               array_agg(distinct (ev.data ->> 'days')::int order by (ev.data ->> 'days')::int desc) as days,
               (array_agg(ev.id order by ev.id desc))[1] as last_id
        from pairs p
        join ev on ev.id = p.event_id
        join readers r on r.person_id = p.person_id and r.org_id = ev.org_id
        group by p.person_id, ev.alert_id, ev.org_id, ev.data ->> 'night'),
    added as (
        insert into notification (person_id, kind, org_id, ci_id, item_count, params)
        select g.person_id, 'date_alert', g.org_id, case when g.items = 1 then l.ci_id end, g.items,
               jsonb_strip_nulls(jsonb_build_object(
                   'alert', a.code, 'alert_name', a.name, 'night', g.night, 'days', to_jsonb(g.days),
                   'field', a.date_field, 'field_label', notify.date_field_label(a.date_field),
                   'date', case when g.items = 1 then l.data -> 'date' end,
                   'days_left', case when g.items = 1 then l.data -> 'days_left' end,
                   'item', case when g.items = 1 then jsonb_build_object('name', l.subject_name,
                                                                          'class', l.class_code) end))
        from grouped g
        join alerts a on a.id = g.alert_id
        join ev l on l.id = g.last_id
        order by g.alert_id, g.person_id, g.org_id
        on conflict (person_id, (params ->> 'alert'), (params ->> 'night'), org_id) where kind = 'date_alert'
        do update set
            item_count = notification.item_count + excluded.item_count,
            ci_id = null,
            read_at = null,        -- a line that grew tells something new: unread again, and mailed again if the
            mail_pending = true,   -- person wants it (notify.queue_emails asks notify.email_wanted)
            params = (notification.params - array['item', 'date', 'days_left'])
                     || jsonb_build_object('days', (
                         select jsonb_agg(d order by d desc)
                         from (select distinct x::int as d
                               from jsonb_array_elements_text(coalesce(notification.params -> 'days', '[]'::jsonb)
                                                              || coalesce(excluded.params -> 'days', '[]'::jsonb)) x) s))
        returning 1)
    select count(*)::int from added
$$;
revoke execute on function notify.tell_date_alerts(bigint[]) from public;

-- 5. The pass ------------------------------------------------------------------------------------------------------

-- Replaces notify.collect of migration 0087 (same arguments). Also takes up to 10,000 pending events (made outside a
-- change set: cairn.notify.api.emit, the alerts before a date), oldest first, `skip locked`, and clears their flag.
-- They are matched with the triggers with the events of the change sets, and the events of the alerts get their lines
-- (notify.tell_date_alerts), before the emails. The answer of a pass that took pending events also says `emitted` and
-- `date_alerts` (the lines of kind date_alert); a pass that read no change set, made no event and took none gives the
-- short answer, as before. Otherwise the same.
create or replace function notify.collect(p_limit int, p_email boolean default false) returns jsonb
language plpgsql set search_path = notify, public as $$
declare
    v_rule record := notify.collect_rule();
    v_taken bigint[];
    v_kept bigint[];
    v_other bigint[];
    v_by_type jsonb;
    v_ids bigint[];
    v_emitted bigint[];
    v_made record;
    v_mentions int;
    v_alerts int := 0;
    v_emails int;
    v_answer jsonb;
begin
    v_taken := array(select t from cmdb.take_pending_changes(p_limit) t);
    v_kept := array(select c.id from cmdb.change_set_info c
                    where c.id = any (v_taken) and c.origin = any (v_rule.origins) order by c.id);
    v_other := array(select t from unnest(v_taken) t where t <> all (v_kept) order by t);
    with waiting as (
        select e.id from event e where e.pending order by e.id limit 10000 for update skip locked),
    cleared as (
        update event e set pending = false from waiting w where e.id = w.id returning e.id)
    select coalesce(array_agg(c.id order by c.id), '{}'::bigint[]) into v_emitted from cleared c;
    with built as (
        select e.*, true as heard from cmdb.events_of(v_kept) e
        union all
        select e.*, true from collab.events_of(v_kept) e
        union all
        select e.*, false from collab.events_of(v_other) e
        where cardinality(v_other) > 0 and e.type = 'note.added' and e.data ? 'mentions'),
    added as (
        insert into event (type, at, org_id, ci_id, class_code, subject_name, changed, origin, actor, change_set_id,
                           data)
        select b.type, b.at, b.org_id, b.ci_id, b.class_code, b.subject_name, b.changed, c.origin, c.actor,
               b.change_set_id, b.data
        from built b
        join cmdb.change_set_info c on c.id = b.change_set_id
        where b.org_id is not null
          and ((b.heard and b.type = any (v_rule.types)
                and exists (select 1 from trigger t
                            where t.enabled and b.type = any (t.event_types) and c.origin = any (t.origins)))
               or (b.type = 'note.added' and b.data ? 'mentions'))
        order by b.change_set_id, b.at, b.type
        returning event.id, event.type)
    select (select coalesce(jsonb_object_agg(a.type, a.n), '{}'::jsonb)
            from (select x.type, count(*) as n from added x group by x.type) a),
           array(select x.id from added x order by x.id)
    into v_by_type, v_ids;
    if cardinality(v_kept) = 0 and cardinality(v_ids) = 0 and cardinality(v_emitted) = 0 then
        return jsonb_build_object('changes', cardinality(v_taken), 'kept', 0, 'events', 0, 'by_type', '{}'::jsonb);
    end if;
    if cardinality(v_ids) + cardinality(v_emitted) > 0 then
        select * into v_made from notify.match(v_ids || v_emitted);
        v_mentions := case when cardinality(v_ids) > 0 then notify.tell_mentions(v_ids) else 0 end;
        if cardinality(v_emitted) > 0 then
            v_alerts := notify.tell_date_alerts(v_emitted);
        end if;
    else
        select 0 as deliveries, 0 as notifications into v_made;
        v_mentions := 0;
    end if;
    v_emails := notify.queue_emails(coalesce(p_email, false));
    v_answer := jsonb_build_object(
        'changes', cardinality(v_taken), 'kept', cardinality(v_kept),
        'events', (select coalesce(sum(value::int), 0) from jsonb_each_text(v_by_type)), 'by_type', v_by_type,
        'deliveries', v_made.deliveries, 'notifications', v_made.notifications, 'mentions', v_mentions,
        'emails', v_emails);
    if cardinality(v_emitted) > 0 then
        v_answer := v_answer || jsonb_build_object('emitted', cardinality(v_emitted), 'date_alerts', v_alerts);
    end if;
    return v_answer;
end $$;
revoke execute on function notify.collect(int, boolean) from public;

-- 6. What the API calls (as the caller: administrators only, through the policy of notify.date_alert) --------------

-- An alert as the API gives it: the class and the condition of its scope, the label of the date field, the
-- recipients named, the organization named, and how many items it fired for (rows of date_alert_sent).
create function notify.date_alert_json(a notify.date_alert) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'code', a.code, 'name', a.name, 'description', a.description,
        'class_code', a.scope ->> 'class',
        'class_label', (select k.label from cmdb.ci_class k where k.code = a.scope ->> 'class'),
        'condition', nullif(a.scope -> 'where', 'null'::jsonb),
        'date_field', a.date_field, 'date_field_label', notify.date_field_label(a.date_field),
        'days_before', to_jsonb(a.days_before),
        'organization', case when a.org_id is not null then jsonb_build_object(
            'id', a.org_id, 'name', (select o.name from party.organization_info o where o.id = a.org_id)) end,
        'recipients', notify.recipients_json(a.recipients),
        'enabled', a.enabled, 'state', a.state, 'problem', a.problem,
        'sent', (select count(*) from notify.date_alert_sent s where s.alert_id = a.id),
        'created_by', a.created_by, 'created_at', a.created_at, 'updated_by', a.updated_by,
        'updated_at', a.updated_at, 'row_version', a.row_version)
$$;

-- Every alert, by name.
create function notify.date_alerts_json() returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'items', coalesce((select jsonb_agg(notify.date_alert_json(a) order by lower(a.name), a.code)
                           from notify.date_alert a), '[]'::jsonb))
$$;

-- One alert by code; null when there is none.
create function notify.date_alert_by_code_json(p_code text) returns jsonb
language sql stable as $$
    select notify.date_alert_json(a) from notify.date_alert a where a.code = p_code
$$;

-- The scope of an alert from the class and the condition the API gives.
create function notify.date_alert_scope(p_class text, p_condition jsonb) returns jsonb
language sql immutable as $$
    select jsonb_build_object('v', 1)
           || case when p_class is null then '{}'::jsonb else jsonb_build_object('class', p_class) end
           || case when p_condition is null or p_condition = 'null'::jsonb then '{}'::jsonb
                   else jsonb_build_object('where', p_condition) end
$$;

-- Add an alert. p holds code, name, description, class_code, condition, date_field, days_before, recipients,
-- organization_id, enabled. CMD01 for a scope or a date field that does not fit the model, an unknown organization,
-- person, team or role.
create function notify.add_date_alert(p jsonb) returns jsonb
language plpgsql as $$
declare
    a notify.date_alert;
begin
    insert into notify.date_alert (code, name, description, scope, date_field, days_before, recipients, org_id,
                                   enabled, created_by, updated_by, change_set_id)
    values (p ->> 'code', p ->> 'name', p ->> 'description',
            notify.date_alert_scope(p ->> 'class_code', p -> 'condition'), p ->> 'date_field',
            array(select x::int from jsonb_array_elements_text(p -> 'days_before') x),
            coalesce(nullif(p -> 'recipients', 'null'::jsonb), '{}'::jsonb), (p ->> 'organization_id')::uuid,
            coalesce((p ->> 'enabled')::boolean, true), '', '', 0)
    returning * into a;
    return notify.date_alert_json(a);
end $$;

-- Change alert p_code: p_changes holds the keys to change (name, description, class_code, condition, date_field,
-- days_before, recipients, organization_id, enabled; a null class_code means every class, a null condition every
-- item, a null organization_id every organization). Null when there is no such alert; `{"stale": true}` when
-- p_row_version is given and the alert changed since.
create function notify.update_date_alert(p_code text, p_changes jsonb, p_row_version int) returns jsonb
language plpgsql as $$
declare
    a notify.date_alert;
begin
    select * into a from notify.date_alert where code = p_code for update;
    if a.id is null then
        return null;
    end if;
    if p_row_version is not null and p_row_version <> a.row_version then
        return jsonb_build_object('stale', true);
    end if;
    update notify.date_alert x
    set name = case when p_changes ? 'name' then p_changes ->> 'name' else x.name end,
        description = case when p_changes ? 'description' then p_changes ->> 'description' else x.description end,
        scope = case when p_changes ?| array['class_code', 'condition']
                     then notify.date_alert_scope(
                         case when p_changes ? 'class_code' then p_changes ->> 'class_code' else x.scope ->> 'class' end,
                         case when p_changes ? 'condition' then p_changes -> 'condition' else x.scope -> 'where' end)
                     else x.scope end,
        date_field = case when p_changes ? 'date_field' then p_changes ->> 'date_field' else x.date_field end,
        days_before = case when p_changes ? 'days_before'
                           then array(select v::int from jsonb_array_elements_text(p_changes -> 'days_before') v)
                           else x.days_before end,
        recipients = case when p_changes ? 'recipients' then coalesce(nullif(p_changes -> 'recipients', 'null'::jsonb),
                                                                      '{}'::jsonb)
                          else x.recipients end,
        org_id = case when p_changes ? 'organization_id' then (p_changes ->> 'organization_id')::uuid
                      else x.org_id end,
        enabled = case when p_changes ? 'enabled' then (p_changes ->> 'enabled')::boolean else x.enabled end
    where x.id = a.id
    returning * into a;
    return notify.date_alert_json(a);
end $$;

-- Delete alert p_code (its versions stay in history; its sent thresholds go). Null when there is none.
create function notify.delete_date_alert(p_code text) returns boolean
language plpgsql as $$
begin
    delete from notify.date_alert where code = p_code;
    if not found then
        return null;
    end if;
    return true;
end $$;

-- How many items an alert would fire for on night p_day, with no write, as the caller (the items they read). p holds
-- class_code, condition, date_field, days_before, organization_id, and code (optional: the thresholds that saved
-- alert already fired are left out). `{items, thresholds: [{days, items}]}`. CMD01 when the scope, the date field or
-- the thresholds do not fit.
create function notify.date_alert_preview(p jsonb, p_day date) returns jsonb
language plpgsql stable set search_path = notify, public as $$
declare
    v_query jsonb := notify.date_alert_query(notify.date_alert_scope(p ->> 'class_code', p -> 'condition'));
    v_days int[] := array(select x::int from jsonb_array_elements_text(coalesce(p -> 'days_before', '[]'::jsonb)) x);
    v_field text := p ->> 'date_field';
    v_org uuid := (p ->> 'organization_id')::uuid;
    v_orgs uuid[];
    v_problem text;
    v_answer jsonb;
begin
    if not notify.days_before_ok(v_days) then
        raise exception 'give 1 to 10 numbers of days before the date, each from 0 to 3650' using errcode = 'CMD01';
    end if;
    if v_field is null or (v_field <> 'end_of_support' and v_field !~ '^attr:[a-z][a-z0-9_]{0,62}$') then
        raise exception 'the date field is end_of_support or attr:<code>' using errcode = 'CMD01';
    end if;
    v_problem := notify.date_alert_problem(v_query, v_field);
    if v_problem is not null then
        raise exception '%', v_problem using errcode = 'CMD01';
    end if;
    if v_org is not null then
        if not exists (select 1 from party.organization_info o where o.id = v_org) then
            raise exception 'unknown organization' using errcode = 'CMD01';
        end if;
        v_orgs := array(select s.id from party.organization_subtree(v_org) s (id));
    end if;
    execute notify.date_alert_sql(v_query, v_field, false)
        into v_answer
        using v_query, p_day, v_days, v_orgs, (select a.id from notify.date_alert a where a.code = p ->> 'code'),
              p ->> 'code', v_field;
    return v_answer;
end $$;

-- 7. Two alerts, off; the schedule ------------------------------------------------------------------------------------

-- Seeded without a change set and without a version (as the trigger my-items of migration 0085): an administrator
-- turns them on in the page "Date alerts", and that change is a version.
alter table date_alert disable trigger date_alert_0_rules;
alter table date_alert disable trigger date_alert_history;
insert into date_alert (code, name, description, scope, date_field, days_before, recipients, enabled, created_by,
                        updated_by, change_set_id)
values ('end-of-support', 'End of support in 90, 30 and 7 days, to the owner',
        'The owner of an item gets a notification in Cairn 90, 30 and 7 days before the end of support of its product '
        'model or operating system.',
        '{"v": 1}', 'end_of_support', array[90, 30, 7],
        '{"people": [], "teams": [], "contact_roles": ["owner"]}', false, 'migration 0088', 'migration 0088', 0),
       ('licence-end', 'Licence end date',
        'The owner of a software licence gets a notification in Cairn 90, 30 and 7 days before its end date.',
        '{"v": 1, "class": "software_licence"}', 'attr:licence_end', array[90, 30, 7],
        '{"people": [], "teams": [], "contact_roles": ["owner"]}', false, 'migration 0088', 'migration 0088', 0);
alter table date_alert enable trigger date_alert_0_rules;
alter table date_alert enable trigger date_alert_history;

insert into jobs.job_schedule (name, kind, description, payload, cron, updated_by) values
    ('date_alerts', 'notify.date_alerts', 'Find the items whose date is near and tell the people of each alert', '{}',
     '15 2 * * *', 'migration 0088');
