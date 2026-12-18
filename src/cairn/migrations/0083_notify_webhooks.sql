-- Phase 7, step 5: webhooks and their deliveries (roadmap 7.2, part 2; section 2.5 of the phase 7 design; ADR 0071).
--
-- - `notify.webhook`: an HTTPS address outside Cairn that gets events, signed with a secret read by name (never stored
--   here), with an optional previous secret for a change of secret without a gap. On or off; turned off by the worker
--   when the receiver answers 410 or fails for 3 days (`disabled_reason`). Administrators only: a webhook sends data out
--   of Cairn.
-- - `notify.trigger`: "when these events happen, do this action". In this step: the event types, the organization (with
--   its subtree; null: every organization) and the action `webhook`. Step 6 of phase 7 adds only columns (origins,
--   class_code, condition) and replaces only `notify.match`; step 7 adds the action `notify` and its recipients.
--   Administrators only.
-- - `notify.delivery`: the outbox. One message to send, with its retries, for one webhook, one trigger and one
--   organization, carrying up to 100 events. Made by `notify.collect` in the transaction that inserts the events, so
--   no event is matched twice nor skipped. Only the job worker sends (`notify.take_deliveries`, then
--   `notify.record_delivery`); the times are given by the caller (the tests give their clock). Only the status and a
--   short error code are kept, never an answer.
-- - `notify.history`: the versions of webhooks and triggers (add, change, removal), with the actor. Written as the
--   caller through an insert policy, as reporting.history (migration 0060); a webhook that the worker turns off is a
--   version too, with the actor `notify.pump` and no change set.
--
-- Tenancy: a trigger gets an event only when the organization of the event is in the subtree of the organization of
-- the trigger; a webhook has no scope of its own. One delivery holds the events of one organization. A webhook call
-- carries no attribute value (question 3 of the design): ids, names, the codes of the changed fields, the actor, the
-- origin, the reason and the ticket of the change. Every table is for administrators only (notify.may_manage), and
-- cairn_scoped reads none of it otherwise. No SECURITY DEFINER function.
--
-- The address of a webhook is checked by the API before it is saved and by the worker before every call (cairn.net:
-- the allow list of the deployer, refused addresses, https only); the database checks only its form.
--
-- Undo: `drop table notify.delivery, notify.trigger, notify.webhook, notify.history;` drop the functions of this file;
-- create notify.collect of migration 0082 again; `delete from notify.setting where key =
-- 'delivery_days'` and put back the check setting_value of migration 0082. Every webhook, trigger and delivery is lost.

set local search_path = notify, public;

-- 1. Who calls, and the rules on texts -------------------------------------------------------------------------------

-- May the caller manage webhooks and triggers? An administrator, or a caller without roles (sign-in off, a trusted
-- caller, the worker).
create function notify.may_manage() returns boolean
language sql stable as $$
    select rights.current_roles() is null or 'admin' = any (rights.current_roles())
$$;

-- The actor and the change set of this transaction; both null when there is none (the worker).
create function notify.change_actor(out actor text, out change_set_id bigint)
language sql stable as $$
    select i.actor, i.id from cmdb.change_set_info i
    where i.id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint
$$;

-- A name: 1 to 200 characters once trimmed, no control character nor invisible format character.
create function notify.label_ok(p_label text) returns boolean
language sql immutable as $$
    select p_label is not null and length(btrim(p_label)) between 1 and 200
           and p_label !~ '[\u0001-\u001f\u007f-\u009f\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]'
$$;

-- The name of a secret, as cairn.secrets reads it: 1 to 200 letters, digits, `_`, `.` or `-`, not starting with `.`
-- or `-`.
create function notify.secret_name_ok(p_name text) returns boolean
language sql immutable as $$
    select p_name is not null and p_name ~ '^[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}$'
$$;

-- The form of a webhook address: https, a host, no user name, no space nor control character, at most 2,000
-- characters. The allow list of the deployer is checked by cairn.net (the API on save, the worker at every call).
create function notify.webhook_url_ok(p_url text) returns boolean
language sql immutable as $$
    select p_url is not null and length(p_url) <= 2000
           and p_url ~ '^[hH][tT][tT][pP][sS]://[^/?#@]+([/?].*)?$'
           and p_url !~ '[ \u0001-\u001f\u007f-\u00a0\u1680\u180e\u2000-\u200f\u2028-\u202f\u205f-\u206f\u3000\ufeff#]'
$$;

-- The event types a trigger may listen to: those of notify.event (migration 0082).
create function notify.trigger_types_ok(p_types text[]) returns boolean
language sql immutable as $$
    select p_types is not null and cardinality(p_types) between 1 and 20 and array_position(p_types, null) is null
           and p_types <@ array['ci.created', 'ci.updated', 'ci.deleted', 'ci.restored', 'ci.lifecycle_changed',
                                'ci.moved', 'ci.moved_out', 'rel.created', 'rel.deleted', 'note.added',
                                'attachment.added', 'link.added', 'ticket.linked']
$$;

-- 2. Tables ----------------------------------------------------------------------------------------------------------

create table webhook (
    id                   uuid primary key default uuidv7(),
    code                 text not null unique check (code ~ '^[a-z][a-z0-9-]{0,39}$'),
    name                 text not null check (notify.label_ok(name)),
    url                  text not null check (notify.webhook_url_ok(url)),
    secret_name          text not null check (notify.secret_name_ok(secret_name)),
    previous_secret_name text check (previous_secret_name is null or notify.secret_name_ok(previous_secret_name)),
    enabled              boolean not null default true,
    failing_since        timestamptz,  -- the first failure since the last success; null when the last call worked
    disabled_at          timestamptz,
    disabled_reason      text check (disabled_reason in ('gone', 'failing')),
    created_by           text not null,
    created_at           timestamptz not null default now(),
    updated_by           text not null,
    updated_at           timestamptz not null default now(),
    change_set_id        bigint,  -- of the last change; null when the worker made it; a cmdb.change_set_info
    row_version          int not null default 1,
    constraint webhook_disabled check (disabled_reason is null or not enabled)
);
comment on table webhook is
    'Webhooks (ADR 0071): an HTTPS address outside Cairn that gets events, signed with the secret named by '
    'secret_name (never stored here). Administrators only';
comment on column webhook.url is
    'May hold a token in its path or query: never logged, never in a span (only the host)';
comment on column webhook.disabled_reason is
    'Why the worker turned it off: gone (the receiver answered 410) or failing (every call failed for 3 days)';

create table trigger (
    id            uuid primary key default uuidv7(),
    code          text not null unique check (code ~ '^[a-z][a-z0-9-]{0,39}$'),
    name          text not null check (notify.label_ok(name)),
    description   text check (description is null or length(description) <= 2000),
    event_types   text[] not null check (notify.trigger_types_ok(event_types)),
    org_id        uuid,  -- the organization and its subtree; null: every organization; a party.organization_info
    action        text not null default 'webhook' check (action in ('webhook')),
    webhook_id    uuid references webhook (id) on delete cascade,
    enabled       boolean not null default true,
    created_by    text not null,
    created_at    timestamptz not null default now(),
    updated_by    text not null,
    updated_at    timestamptz not null default now(),
    change_set_id bigint not null,  -- of the last change; a cmdb.change_set_info
    row_version   int not null default 1,
    constraint trigger_action check ((action = 'webhook') = (webhook_id is not null))
);
comment on table trigger is
    'Triggers (ADR 0071): when events of these types happen in this organization (and its subtree), do the action. '
    'Administrators only';
create index trigger_webhook on trigger (webhook_id);

create table delivery (
    id              bigint generated always as identity primary key,
    channel         text not null default 'webhook' check (channel in ('webhook')),
    webhook_id      uuid not null references webhook (id) on delete cascade,
    trigger_id      uuid references trigger (id) on delete set null,
    org_id          uuid,  -- the organization of its events; null for a test call; a party.organization_info
    event_ids       bigint[] not null default '{}' check (cardinality(event_ids) <= 100),
    test            boolean not null default false,
    state           text not null default 'queued' check (state in ('queued', 'sent', 'failed')),
    attempts        int not null default 0 check (attempts >= 0),
    next_attempt_at timestamptz not null default now(),
    last_status     int check (last_status between 100 and 599),
    last_error      text check (last_error ~ '^[a-z][a-z0-9_]{0,39}$'),
    created_by      text not null,
    created_at      timestamptz not null default now(),
    updated_at      timestamptz not null default now(),
    sent_at         timestamptz,
    constraint delivery_events check (test = (cardinality(event_ids) = 0))
);
comment on table delivery is
    'The outbox (ADR 0071): one message to send with its retries. Only the job worker sends. Only the status and a '
    'short error code are kept, never an answer';
comment on column delivery.next_attempt_at is
    'When it may be sent; while a worker sends it, the end of its lease (a worker that stops sends it again later)';
create index delivery_due on delivery (next_attempt_at, id) where state = 'queued';
create index delivery_webhook on delivery (webhook_id, id desc);
create index delivery_done on delivery (updated_at) where state <> 'queued';

create table history (
    id            bigint generated always as identity primary key,
    kind          text not null check (kind in ('webhook', 'trigger')),
    code          text not null,
    op            text not null check (op in ('insert', 'update', 'delete')),
    snapshot      jsonb not null,
    actor         text not null,
    at            timestamptz not null default now(),
    change_set_id bigint  -- null for a change of the worker; a cmdb.change_set_info
);
comment on table history is 'Versions of webhooks and triggers: who changed what and when (ADR 0071)';
create index history_code on history (kind, code, id desc);

-- Finished deliveries are kept 30 days, as events (question 17 of the design).
alter table setting drop constraint setting_value;
alter table setting add constraint setting_value check (case key
    when 'collect_origins' then jsonb_typeof(value) = 'array'
        and value <@ '["ui", "api", "csv", "sync", "job"]'::jsonb  -- the origins of cmdb.change_set (0010)
    when 'event_days' then jsonb_typeof(value) = 'number' and (value::text) ~ '^[0-9]+$'
        and (value::text)::numeric between 1 and 3650
    when 'delivery_days' then jsonb_typeof(value) = 'number' and (value::text) ~ '^[0-9]+$'
        and (value::text)::numeric between 1 and 3650
    else true end);
insert into setting (key, value, description, updated_by) values
    ('delivery_days', '30',
     'Days a sent or failed delivery is kept; the daily job notify.cleanup deletes the older ones', 'migration 0083');

-- 3. Rules -----------------------------------------------------------------------------------------------------------

-- A webhook: only who manages them (CMD03), in a change set. The worker (no change set) may only note a failure
-- (failing_since) or turn the webhook off with a reason. Turning a webhook on again clears its reason and its failure.
-- The code never changes. The bookkeeping comes from the change set.
create function notify.trg_webhook_rules() returns trigger
language plpgsql as $$
declare
    v_cs bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
    v_actor text := (select i.actor from cmdb.change_set_info i where i.id = v_cs);
begin
    if v_cs is null then
        if tg_op = 'UPDATE'
           and (new.id, new.code, new.name, new.url, new.secret_name, new.previous_secret_name, new.created_by,
                new.created_at, new.updated_by, new.updated_at, new.change_set_id, new.row_version)
               is not distinct from
               (old.id, old.code, old.name, old.url, old.secret_name, old.previous_secret_name, old.created_by,
                old.created_at, old.updated_by, old.updated_at, old.change_set_id, old.row_version)
           and (new.enabled = old.enabled or (not new.enabled and new.disabled_reason is not null)) then
            if old.enabled and not new.enabled then
                new.updated_by := 'notify.pump';
                new.updated_at := coalesce(new.disabled_at, now());
                new.change_set_id := null;
                new.row_version := old.row_version + 1;
            end if;
            return new;
        end if;
        raise exception 'no change set: call cmdb.begin_change() first' using errcode = 'CMD01';
    end if;
    if not notify.may_manage() then
        raise exception 'only an administrator changes the webhooks' using errcode = 'CMD03';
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
    if not notify.webhook_url_ok(new.url) then
        raise exception 'the address must start with https://, have a host, and hold no user name, no space and no #'
            using errcode = 'CMD01';
    end if;
    if not notify.secret_name_ok(new.secret_name)
       or (new.previous_secret_name is not null and not notify.secret_name_ok(new.previous_secret_name)) then
        raise exception 'the name of a secret holds 1 to 200 letters, digits, _, . or -, and does not start with . or -'
            using errcode = 'CMD01';
    end if;
    if tg_op = 'INSERT' then
        new.created_by := v_actor;
        new.created_at := now();
        new.row_version := 1;
        new.failing_since := null;
        new.disabled_at := null;
        new.disabled_reason := null;
    else
        if (new.id, new.code, new.created_by, new.created_at) is distinct from
           (old.id, old.code, old.created_by, old.created_at) then
            raise exception 'the code of a webhook never changes' using errcode = 'CMD01';
        end if;
        if new.enabled and not old.enabled then
            new.failing_since := null;
            new.disabled_at := null;
            new.disabled_reason := null;
        elsif not new.enabled and old.enabled then
            new.disabled_at := now();
        end if;
        new.row_version := old.row_version + 1;
    end if;
    new.updated_by := v_actor;
    new.updated_at := now();
    new.change_set_id := v_cs;
    return new;
end $$;

create trigger webhook_0_rules before insert or update or delete on webhook
    for each row execute function notify.trg_webhook_rules();

-- A trigger: only who manages them (CMD03), in a change set. The organization must exist (as the caller sees it), and
-- the webhook of a webhook action too. The code never changes.
create function notify.trg_trigger_rules() returns trigger
language plpgsql as $$
declare
    v_cs bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
    v_actor text := (select i.actor from cmdb.change_set_info i where i.id = v_cs);
begin
    if v_cs is null then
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
    if new.org_id is not null and not exists (select 1 from party.organization_info o where o.id = new.org_id) then
        raise exception 'unknown organization' using errcode = 'CMD01';
    end if;
    if new.action = 'webhook' and not exists (select 1 from notify.webhook w where w.id = new.webhook_id) then
        raise exception 'unknown webhook' using errcode = 'CMD01';
    end if;
    new.event_types := array(select distinct t from unnest(new.event_types) t order by t);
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

create trigger trigger_0_rules before insert or update or delete on trigger
    for each row execute function notify.trg_trigger_rules();

-- A version of a webhook (never its failures: only a change of its settings, or of on and off) or of a trigger, as
-- the caller through the insert policy of `history` (as the owner for the worker).
create function notify.trg_webhook_history() returns trigger
language plpgsql as $$
declare
    r notify.webhook;
begin
    if tg_op = 'DELETE' then
        r := old;
    elsif tg_op = 'UPDATE' and new.row_version = old.row_version then
        return null;  -- a failure noted by the worker
    else
        r := new;
    end if;
    insert into notify.history (kind, code, op, snapshot, actor, change_set_id)
    select 'webhook', r.code, lower(tg_op),
           jsonb_build_object('name', r.name, 'url', r.url, 'secret_name', r.secret_name,
                              'previous_secret_name', r.previous_secret_name, 'enabled', r.enabled,
                              'disabled_reason', r.disabled_reason, 'row_version', r.row_version),
           coalesce(w.actor, 'notify.pump'), w.change_set_id
    from (select 1) one left join notify.change_actor() w on true;
    return null;
end $$;

create trigger webhook_history after insert or update or delete on webhook
    for each row execute function notify.trg_webhook_history();

create function notify.trg_trigger_history() returns trigger
language plpgsql as $$
declare
    r notify.trigger;
begin
    if tg_op = 'DELETE' then
        r := old;
    else
        r := new;
    end if;
    insert into notify.history (kind, code, op, snapshot, actor, change_set_id)
    select 'trigger', r.code, lower(tg_op),
           jsonb_build_object('name', r.name, 'description', r.description, 'event_types', to_jsonb(r.event_types),
                              'org_id', r.org_id, 'action', r.action, 'webhook', wh.code, 'enabled', r.enabled,
                              'row_version', r.row_version),
           w.actor, w.change_set_id
    from notify.change_actor() w left join notify.webhook wh on wh.id = r.webhook_id;
    return null;
end $$;

create trigger trigger_history after insert or update or delete on trigger
    for each row execute function notify.trg_trigger_history();

-- 4. Policies and grants ---------------------------------------------------------------------------------------------

-- Administrators only (notify.may_manage), for every table of this file; the triggers say so first, with CMD03.
alter table webhook enable row level security;
create policy webhook_admin on webhook to cairn_scoped
    using (notify.may_manage()) with check (notify.may_manage());
alter table trigger enable row level security;
create policy trigger_admin on trigger to cairn_scoped
    using (notify.may_manage()) with check (notify.may_manage());
alter table delivery enable row level security;
create policy delivery_admin on delivery to cairn_scoped
    using (notify.may_manage()) with check (notify.may_manage());
alter table history enable row level security;
create policy history_read on history for select to cairn_scoped using (notify.may_manage());
create policy history_add on history for insert to cairn_scoped
    with check (pg_trigger_depth() > 0 and notify.may_manage()
                and change_set_id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint);

grant select, insert, update, delete on webhook, trigger to cairn_scoped;
-- A test call and a retry are queued by an administrator; only the worker sends and records.
grant select, insert, update on delivery to cairn_scoped;
grant select, insert on history to cairn_scoped;

-- 5. Matching and sending (the job notify.pump, as the owner of the tables) ------------------------------------------

-- The deliveries of the events p_events: for each enabled trigger of a webhook that is on, the events of its types
-- whose organization is in the subtree of its organization (every organization when it has none), in deliveries of
-- at most 100 events of one organization, in the order of the events. Returns the number of deliveries made. Called
-- by notify.collect in the transaction that inserts the events. Step 6 of phase 7 replaces this function (origins,
-- class, condition).
create function notify.match(p_events bigint[]) returns int
language sql set search_path = notify, public as $$
    with ev as (
        select e.id, e.type, e.org_id from event e where e.id = any (p_events)),
    live as (
        select t.id, t.webhook_id, t.event_types, t.org_id
        from trigger t join webhook w on w.id = t.webhook_id
        where t.enabled and t.action = 'webhook' and w.enabled),
    scope as (
        select l.id as trigger_id, s.org_id
        from live l cross join lateral party.organization_subtree(l.org_id) s(org_id)
        where l.org_id is not null),
    hit as (
        select l.id as trigger_id, l.webhook_id, ev.org_id, ev.id as event_id
        from ev join live l on ev.type = any (l.event_types)
        where l.org_id is null
           or exists (select 1 from scope s where s.trigger_id = l.id and s.org_id = ev.org_id)),
    parted as (
        select h.*, (row_number() over (partition by h.trigger_id, h.org_id order by h.event_id) - 1) / 100 as part
        from hit h),
    added as (
        insert into delivery (webhook_id, trigger_id, org_id, event_ids, created_by)
        select p.webhook_id, p.trigger_id, p.org_id, array_agg(p.event_id order by p.event_id), 'notify.pump'
        from parted p
        group by p.webhook_id, p.trigger_id, p.org_id, p.part
        order by min(p.event_id)
        returning 1)
    select count(*)::int from added
$$;
revoke execute on function notify.match(bigint[]) from public;

-- Replaces notify.collect of migration 0082: the events inserted are matched with the triggers in the same
-- transaction (notify.match), so an event is matched once, also when two collectors run. The answer is unchanged.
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
        where b.org_id is not null and (v_rule.types is null or b.type = any (v_rule.types))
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

-- The body of delivery d: `{"events": [...]}`, in the order of the events. Each event: id, type, time, organization
-- {id, name}, item {id, name, class}, changed (codes), actor, origin, reason, ticket (of the change), links {api, ui}
-- (when p_public, the address of Cairn, is set). No attribute value: the receiver reads the item through the API
-- with its own token. A test call carries one event `test.ping`, with no id and no item.
create function notify.delivery_body(d notify.delivery, p_public text) returns jsonb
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
            order by e.id)
        from event e
        left join party.organization_info o on o.id = e.org_id
        left join cmdb.change_set_info c on c.id = e.change_set_id
        where e.id = any (d.event_ids)), '[]'::jsonb)) end
$$;
revoke execute on function notify.delivery_body(notify.delivery, text) from public;

-- Take up to p_limit deliveries that are due at p_now, of webhooks that are on, oldest first: count the attempt and
-- set a lease of p_lease_seconds (another worker does not take them meanwhile; a worker that stops sends them again
-- at the end of the lease). A delivery locked by another worker is skipped, so it is sent once. Returns each with
-- its webhook (code, url, names of the secrets) and its body.
create function notify.take_deliveries(p_now timestamptz, p_limit int, p_lease_seconds int, p_public text)
returns jsonb
language sql set search_path = notify, public as $$
    with due as (
        select d.id from delivery d join webhook w on w.id = d.webhook_id
        where d.state = 'queued' and d.next_attempt_at <= p_now and w.enabled
        order by d.next_attempt_at, d.id
        limit p_limit
        for update of d skip locked),
    taken as (
        update delivery d
        set attempts = d.attempts + 1, next_attempt_at = p_now + make_interval(secs => p_lease_seconds),
            updated_at = p_now
        from due where d.id = due.id
        returning d.id, d.attempts, d.test, d.webhook_id, d as rec)
    select coalesce(jsonb_agg(jsonb_build_object(
               'id', t.id, 'attempt', t.attempts, 'test', t.test, 'webhook', w.code, 'url', w.url,
               'secret_name', w.secret_name, 'previous_secret_name', w.previous_secret_name,
               'body', notify.delivery_body(t.rec, p_public)) order by t.id), '[]'::jsonb)
    from taken t join webhook w on w.id = t.webhook_id
$$;
revoke execute on function notify.take_deliveries(timestamptz, int, int, text) from public;

-- Give back deliveries that a sender took and did not call (its run reached its time limit): the attempt is not
-- counted and the lease ends at p_now, so the next run takes them at once. Only deliveries still queued and still
-- leased (next_attempt_at after p_now). Returns how many were given back.
create function notify.release_deliveries(p_ids bigint[], p_now timestamptz) returns int
language sql set search_path = notify, public as $$
    with released as (
        update delivery
        set attempts = greatest(attempts - 1, 0), next_attempt_at = p_now, updated_at = p_now
        where id = any (p_ids) and state = 'queued' and next_attempt_at > p_now
        returning 1)
    select count(*)::int from released
$$;
revoke execute on function notify.release_deliveries(bigint[], timestamptz) from public;

-- The wait before the next attempt, after attempt p_attempt failed: 1 min, 5 min, 30 min, 2 h, 6 h, 12 h, 24 h; null
-- after the eighth attempt (the delivery has failed).
create function notify.retry_wait(p_attempt int) returns interval
language sql immutable as $$
    select (array[interval '1 minute', interval '5 minutes', interval '30 minutes', interval '2 hours',
                  interval '6 hours', interval '12 hours', interval '24 hours'])[p_attempt]
$$;

-- The outcome of the attempt of delivery p_id at p_now: the status of the answer (null: none) and a short error code
-- (null: none). 2xx: sent, and the webhook is no longer failing. 410: failed, and the webhook is turned off (gone).
-- Otherwise the delivery waits for its next attempt (notify.retry_wait) or has failed; the webhook is failing since
-- its first failure, and turned off once it has failed for 3 days. Returns `{state, next_attempt_at, disabled}`
-- (disabled: the reason, when this outcome turned the webhook off);
-- null when the delivery is not waiting any more (another worker recorded it).
create function notify.record_delivery(p_id bigint, p_now timestamptz, p_status int, p_error text) returns jsonb
language plpgsql set search_path = notify, public as $$
declare
    d delivery;
    w webhook;
    v_wait interval;
    v_disabled text;
begin
    select * into d from delivery where id = p_id and state = 'queued' for update;
    if d.id is null then
        return null;
    end if;
    select * into w from webhook where id = d.webhook_id for update;
    if p_status between 200 and 299 then
        update delivery set state = 'sent', sent_at = p_now, last_status = p_status, last_error = null,
                            updated_at = p_now
        where id = d.id;
        if w.failing_since is not null then
            update webhook set failing_since = null where id = w.id;
        end if;
        return jsonb_build_object('state', 'sent', 'next_attempt_at', null, 'disabled', null);
    end if;
    if p_status = 410 then
        update delivery set state = 'failed', last_status = p_status, last_error = 'gone', updated_at = p_now
        where id = d.id;
        v_disabled := 'gone';
    else
        v_wait := notify.retry_wait(d.attempts);
        update delivery
        set state = case when v_wait is null then 'failed' else 'queued' end,
            next_attempt_at = coalesce(p_now + v_wait, next_attempt_at),
            last_status = p_status, last_error = p_error, updated_at = p_now
        where id = d.id
        returning * into d;
        if w.failing_since is not null and p_now - w.failing_since >= interval '3 days' then
            v_disabled := 'failing';
        end if;
    end if;
    if not w.enabled then
        v_disabled := null;  -- turned off already (by another delivery of the same pass, or by an administrator)
    end if;
    if v_disabled is not null then
        update webhook set enabled = false, disabled_reason = v_disabled, disabled_at = p_now,
                           failing_since = coalesce(failing_since, p_now)
        where id = w.id;
    elsif w.failing_since is null then
        update webhook set failing_since = p_now where id = w.id;
    end if;
    return jsonb_build_object(
        'state', case when p_status = 410 then 'failed' else d.state end,
        'next_attempt_at', case when p_status <> 410 and d.state = 'queued' then d.next_attempt_at end,
        'disabled', v_disabled);
end $$;
revoke execute on function notify.record_delivery(bigint, timestamptz, int, text) from public;

-- For the job notify.cleanup, after notify.cleanup: delete the deliveries sent or failed more than `delivery_days` ago
-- (30 by default). Returns `{deleted}`.
create function notify.cleanup_deliveries() returns jsonb
language sql set search_path = notify, public as $$
    with done as (
        delete from delivery d
        where d.state <> 'queued' and d.updated_at < now() - make_interval(days => coalesce(
            (select (s.value::text)::int from setting s where s.key = 'delivery_days'), 30))
        returning 1)
    select jsonb_build_object('deleted', count(*)) from done
$$;
revoke execute on function notify.cleanup_deliveries() from public;

-- 6. What the API calls (as the caller: administrators only, through the policies) -----------------------------------

-- One trigger as the API gives it, with the name of its organization and the code of its webhook.
create function notify.trigger_json(t notify.trigger) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'code', t.code, 'name', t.name, 'description', t.description, 'event_types', to_jsonb(t.event_types),
        'organization', case when t.org_id is not null then jsonb_build_object(
            'id', t.org_id, 'name', (select o.name from party.organization_info o where o.id = t.org_id)) end,
        'action', t.action, 'webhook', (select w.code from notify.webhook w where w.id = t.webhook_id),
        'enabled', t.enabled, 'created_by', t.created_by, 'created_at', t.created_at, 'updated_by', t.updated_by,
        'updated_at', t.updated_at, 'row_version', t.row_version)
$$;

-- One webhook as the API gives it, with its triggers and the count of its deliveries by state.
create function notify.webhook_json(w notify.webhook) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'code', w.code, 'name', w.name, 'url', w.url, 'secret_name', w.secret_name,
        'previous_secret_name', w.previous_secret_name, 'enabled', w.enabled, 'failing_since', w.failing_since,
        'disabled_at', w.disabled_at, 'disabled_reason', w.disabled_reason, 'created_by', w.created_by,
        'created_at', w.created_at, 'updated_by', w.updated_by, 'updated_at', w.updated_at,
        'row_version', w.row_version,
        'triggers', coalesce((select jsonb_agg(notify.trigger_json(t) order by lower(t.name), t.code)
                              from notify.trigger t where t.webhook_id = w.id), '[]'::jsonb),
        'deliveries', (select jsonb_build_object(
                           'queued', count(*) filter (where d.state = 'queued'),
                           'sent', count(*) filter (where d.state = 'sent'),
                           'failed', count(*) filter (where d.state = 'failed'),
                           'last_sent_at', max(d.sent_at))
                       from notify.delivery d where d.webhook_id = w.id))
$$;

-- Every webhook, by name.
create function notify.webhooks_json() returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'items', coalesce((select jsonb_agg(notify.webhook_json(w) order by lower(w.name), w.code)
                           from notify.webhook w), '[]'::jsonb))
$$;

-- Add a webhook. p holds code, name, url, secret_name, previous_secret_name, enabled, and optionally `trigger`
-- ({code, name, event_types, organization_id}): a trigger of this webhook, made in the same statement.
create function notify.add_webhook(p jsonb) returns jsonb
language plpgsql as $$
declare
    w notify.webhook;
    t jsonb := p -> 'trigger';
begin
    insert into notify.webhook (code, name, url, secret_name, previous_secret_name, enabled, created_by, updated_by)
    values (p ->> 'code', p ->> 'name', p ->> 'url', p ->> 'secret_name', p ->> 'previous_secret_name',
            coalesce((p ->> 'enabled')::boolean, true), '', '')
    returning * into w;
    if t is not null and jsonb_typeof(t) = 'object' then
        insert into notify.trigger (code, name, event_types, org_id, action, webhook_id, created_by, updated_by,
                                    change_set_id)
        values (coalesce(t ->> 'code', w.code), coalesce(t ->> 'name', w.name),
                array(select jsonb_array_elements_text(t -> 'event_types')), (t ->> 'organization_id')::uuid,
                'webhook', w.id, '', '', 0);
    end if;
    return notify.webhook_json(w);
end $$;

-- Change webhook p_code: p_changes holds the keys to change (name, url, secret_name, previous_secret_name, enabled; a
-- null previous_secret_name takes it away). Null when there is no such webhook; `{"stale": true}` when p_row_version
-- is given and the webhook changed since.
create function notify.update_webhook(p_code text, p_changes jsonb, p_row_version int) returns jsonb
language plpgsql as $$
declare
    w notify.webhook;
begin
    select * into w from notify.webhook where code = p_code for update;
    if w.id is null then
        return null;
    end if;
    if p_row_version is not null and p_row_version <> w.row_version then
        return jsonb_build_object('stale', true);
    end if;
    update notify.webhook x
    set name = case when p_changes ? 'name' then p_changes ->> 'name' else x.name end,
        url = case when p_changes ? 'url' then p_changes ->> 'url' else x.url end,
        secret_name = case when p_changes ? 'secret_name' then p_changes ->> 'secret_name' else x.secret_name end,
        previous_secret_name = case when p_changes ? 'previous_secret_name' then p_changes ->> 'previous_secret_name'
                                    else x.previous_secret_name end,
        enabled = case when p_changes ? 'enabled' then (p_changes ->> 'enabled')::boolean else x.enabled end
    where x.id = w.id
    returning * into w;
    return notify.webhook_json(w);
end $$;

-- Delete webhook p_code, with its triggers and its deliveries (their versions stay in history). Null when there is
-- no such webhook.
create function notify.delete_webhook(p_code text) returns boolean
language plpgsql as $$
begin
    delete from notify.webhook where code = p_code;
    if not found then
        return null;
    end if;
    return true;
end $$;

-- One webhook by code; null when there is none.
create function notify.webhook_by_code_json(p_code text) returns jsonb
language sql stable as $$
    select notify.webhook_json(w) from notify.webhook w where w.code = p_code
$$;

-- Queue a test call of webhook p_code (one event test.ping), sent by the worker like the others. Null when there is
-- no such webhook; `{"off": true}` when it is turned off.
create function notify.queue_test(p_code text) returns jsonb
language plpgsql as $$
declare
    w notify.webhook;
    d notify.delivery;
begin
    select * into w from notify.webhook where code = p_code;
    if w.id is null then
        return null;
    end if;
    if not w.enabled then
        return jsonb_build_object('off', true);
    end if;
    insert into notify.delivery (webhook_id, test, created_by)
    values (w.id, true, coalesce((select a.actor from notify.change_actor() a), 'anonymous'))
    returning * into d;
    return notify.delivery_json(d);
end $$;

-- One delivery as the API gives it: never its body.
create function notify.delivery_json(d notify.delivery) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'id', d.id, 'state', d.state, 'test', d.test,
        'trigger', (select t.code from notify.trigger t where t.id = d.trigger_id),
        'organization', case when d.org_id is not null then jsonb_build_object(
            'id', d.org_id, 'name', (select o.name from party.organization_info o where o.id = d.org_id)) end,
        'events', cardinality(d.event_ids), 'event_ids', to_jsonb(d.event_ids), 'attempts', d.attempts,
        'next_attempt_at', case when d.state = 'queued' then d.next_attempt_at end,
        'last_status', d.last_status, 'last_error', d.last_error, 'created_by', d.created_by,
        'created_at', d.created_at, 'updated_at', d.updated_at, 'sent_at', d.sent_at)
$$;

-- A page of the deliveries of webhook p_code, newest first, of state p_state (null: every state). One row more than
-- the page tells whether an older page exists. Null when there is no such webhook.
create function notify.deliveries_json(p_code text, p_state text, p_limit int, p_offset int) returns jsonb
language sql stable as $$
    with hook as (
        select w.id from notify.webhook w where w.code = p_code),
    page as (
        select d.id, d as rec from notify.delivery d
        where d.webhook_id = (select h.id from hook h) and (p_state is null or d.state = p_state)
        order by d.id desc
        limit p_limit + 1 offset p_offset)
    select jsonb_build_object(
        'limit', p_limit, 'offset', p_offset, 'more', (select count(*) from page) > p_limit,
        'items', coalesce((select jsonb_agg(x.j order by x.id desc)
                           from (select p.id, notify.delivery_json(p.rec) as j from page p
                                 order by p.id desc limit p_limit) x), '[]'::jsonb))
    where exists (select 1 from hook)
$$;

-- Queue again the failed delivery p_id of webhook p_code, for now, from its first attempt. Null when there is no such
-- delivery of this webhook; `{"not_failed": true}` when it has not failed.
create function notify.retry_delivery(p_code text, p_id bigint) returns jsonb
language plpgsql as $$
declare
    d notify.delivery;
begin
    select d0.* into d from notify.delivery d0 join notify.webhook w on w.id = d0.webhook_id
    where d0.id = p_id and w.code = p_code for update of d0;
    if d.id is null then
        return null;
    end if;
    if d.state <> 'failed' then
        return jsonb_build_object('not_failed', true);
    end if;
    update notify.delivery set state = 'queued', attempts = 0, next_attempt_at = now(), updated_at = now()
    where id = d.id
    returning * into d;
    return notify.delivery_json(d);
end $$;

-- Every trigger, by name.
create function notify.triggers_json() returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'items', coalesce((select jsonb_agg(notify.trigger_json(t) order by lower(t.name), t.code)
                           from notify.trigger t), '[]'::jsonb))
$$;

-- One trigger by code; null when there is none.
create function notify.trigger_by_code_json(p_code text) returns jsonb
language sql stable as $$
    select notify.trigger_json(t) from notify.trigger t where t.code = p_code
$$;

-- Add a trigger. p holds code, name, description, event_types, organization_id, webhook (a code), enabled. CMD01 for
-- an unknown webhook.
create function notify.add_trigger(p jsonb) returns jsonb
language plpgsql as $$
declare
    v_hook uuid := (select w.id from notify.webhook w where w.code = p ->> 'webhook');
    t notify.trigger;
begin
    if v_hook is null then
        raise exception 'unknown webhook' using errcode = 'CMD01';
    end if;
    insert into notify.trigger (code, name, description, event_types, org_id, action, webhook_id, enabled,
                                created_by, updated_by, change_set_id)
    values (p ->> 'code', p ->> 'name', p ->> 'description', array(select jsonb_array_elements_text(p -> 'event_types')),
            (p ->> 'organization_id')::uuid, 'webhook', v_hook, coalesce((p ->> 'enabled')::boolean, true), '', '', 0)
    returning * into t;
    return notify.trigger_json(t);
end $$;

-- Change trigger p_code: p_changes holds the keys to change (name, description, event_types, organization_id,
-- webhook, enabled; a null organization_id means every organization). Null when there is no such trigger;
-- `{"stale": true}` when p_row_version is given and the trigger changed since.
create function notify.update_trigger(p_code text, p_changes jsonb, p_row_version int) returns jsonb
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
        org_id = case when p_changes ? 'organization_id' then (p_changes ->> 'organization_id')::uuid
                      else x.org_id end,
        webhook_id = coalesce(v_hook, x.webhook_id),
        enabled = case when p_changes ? 'enabled' then (p_changes ->> 'enabled')::boolean else x.enabled end
    where x.id = t.id
    returning * into t;
    return notify.trigger_json(t);
end $$;

-- Delete trigger p_code (its versions stay in history; its deliveries stay, without it). Null when there is none.
create function notify.delete_trigger(p_code text) returns boolean
language plpgsql as $$
begin
    delete from notify.trigger where code = p_code;
    if not found then
        return null;
    end if;
    return true;
end $$;
