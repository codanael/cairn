-- Phase 7, step 8: email (roadmap 7.3, part 2; sections 2.5, 2.6 and 2.9 of the phase 7 design; ADR 0074).
--
-- The lines of notify.notification (migration 0085) may also go out by email. Mail is plain text, sent with the
-- standard library by the job worker only (`cairn.notify.mail`), through the SMTP server the deployer sets
-- (CAIRN_SMTP_*). With no SMTP host, the email channel is off: nothing is queued.
--
-- - `notify.person_setting`: the email settings of one person: `email_mentions` (on by default), `email_my_items`
--   (off by default), `email_alerts` (on by default) and `language` (`en` or `fr`, the language of the mails). No row:
--   the defaults (`notify.settings_of`). Each person reads and writes only their own row (policy
--   `person_setting_own`, the caller's person: `notify.caller_person()`).
-- - Which setting decides the mail of a line (`notify.email_wanted`): a mention (step 9) follows `email_mentions`; a
--   line of the seeded trigger `my-items` follows `email_my_items`; every other line (the other triggers that notify,
--   which an administrator made to tell people, the alerts before a date of step 10, the lines of the system)
--   follows `email_alerts`.
-- - `notify.notification.mail_pending`: a new line waits for the mail step of its pass (default true; old lines:
--   false). In the transaction of the pass, `notify.queue_emails` takes the waiting lines (`skip locked`), clears
--   the flag of each, and, when the email channel is on, queues one email per person: the lines that the person wants
--   by email, at most 20 of them in `notification_ids`, and the count of the others in `more_lines` ("and N more").
--   A person with no email address gets none. With the channel off, the flags are cleared and nothing is queued.
-- - `notify.delivery` gets the channel `email`: `person_id` (never the address), `notification_ids`, `more_lines`,
--   and no webhook (`webhook_id` may be null now; the checks say which column each channel needs). A test mail
--   (`test`) has no line. The address is read when the mail is sent (`notify.take_emails`, through
--   `party.person_email`), never stored in the delivery, never written to a log or a span.
-- - Sending (the job notify.pump, as the owner): `notify.take_emails` (due, `skip locked`, a lease, as
--   notify.take_deliveries; the lines are read again: only those that still exist, that the person may still read and
--   still wants by email) and `notify.record_email`: a 2xx or 3xx answer is sent; 4xx, a broken connection or a time
--   limit are tried again on the schedule of webhooks (notify.retry_wait: 1 min to 24 h, then failed); a 5xx answer,
--   no address, an address Cairn does not send to (`bad_address`) or no line left fail at once.
--   notify.release_deliveries gives back what a pass did not send.
-- - `notify.queue_test_email()`: the test mail of `POST /notification-channels/email/test`, to the caller's own
--   person, as the caller (administrators only, through the policy of notify.delivery).
-- - Published by the party module for it: `party.person_email(uuid)` (the address of an active person; never logged).
--
-- Replaced functions (each from its latest definition):
-- - `notify.collect(int)` of migration 0085: dropped and made again as `notify.collect(int, boolean default false)`
--   (`p_email`: the email channel is on). After the match, it calls notify.queue_emails; the answer of a pass that
--   kept change sets also says `emails`. A call with one argument (the tests) keeps working, with email off.
--
-- No SECURITY DEFINER function. The worker writes as the owner of the tables.
--
-- Undo: `delete from notify.delivery where channel = 'email';` drop the functions of this file and the table
-- notify.person_setting; `alter table notify.notification drop column mail_pending;` `alter table notify.delivery drop
-- column person_id, drop column notification_ids, drop column more_lines, alter column webhook_id set not null;` put
-- back the checks delivery_channel_check and delivery_events of migration 0083; drop notify.collect(int, boolean) and
-- create notify.collect(int) of migration 0085 again. The settings of the people are lost.

-- 1. What the module party publishes for it --------------------------------------------------------------------------

set local search_path = party, public;

-- The email address of an active person; null for anyone else or a person with no address. Published for other modules:
-- the module notify reads it when it sends a mail. Personal data: never logged, never stored elsewhere.
create function party.person_email(p_person uuid)
returns text
language sql stable set search_path = party, public as $$
    select p.email from party p where p.id = p_person and p.kind = 'person' and p.active
$$;

-- 2. The settings of a person ---------------------------------------------------------------------------------------

set local search_path = notify, public;

-- The person of the caller: the person among their parties (rights.caller_parties, set for every signed-in caller by
-- rights.set_caller); null with sign-in off, for a machine, or a sign-in with no person in Cairn.
create function notify.caller_person() returns uuid
language sql stable set search_path = notify, public as $$
    select g.id from party.grantee_info g
    where g.kind = 'person' and g.id = any (rights.caller_parties())
    order by g.id
    limit 1
$$;

create table person_setting (
    person_id      uuid primary key,  -- a person (party.party); no foreign key across modules (ADR 0003)
    email_mentions boolean not null default true,
    email_my_items boolean not null default false,
    email_alerts   boolean not null default true,
    language       text not null default 'en' check (language in ('en', 'fr')),
    updated_at     timestamptz not null default now()
);
comment on table person_setting is
    'The email settings of a person (ADR 0074). No row: the defaults. Each person reads and writes only their own row';
comment on column person_setting.email_my_items is 'The mails of the seeded trigger my-items (off by default)';
comment on column person_setting.email_alerts is
    'The mails of every other line: triggers that notify, alerts before a date, lines of the system';
comment on column person_setting.language is 'The language of the mails: en or fr';

alter table person_setting enable row level security;
create policy person_setting_own on person_setting to cairn_scoped
    using (person_id = (select notify.caller_person()))
    with check (person_id = (select notify.caller_person()));
grant select, insert, update on person_setting to cairn_scoped;

-- The settings of person p_person, with the defaults when they have no row.
create function notify.settings_of(p_person uuid, out email_mentions boolean, out email_my_items boolean,
                                   out email_alerts boolean, out language text)
language sql stable set search_path = notify, public as $$
    select coalesce(s.email_mentions, true), coalesce(s.email_my_items, false), coalesce(s.email_alerts, true),
           coalesce(s.language, 'en')
    from (select 1) one left join person_setting s on s.person_id = p_person
$$;

-- Does person p_person want a line of kind p_kind (of the trigger with code p_trigger) by email? A mention follows
-- email_mentions, the seeded trigger my-items email_my_items, every other line email_alerts (ADR 0074).
create function notify.email_wanted(p_person uuid, p_kind text, p_trigger text) returns boolean
language sql stable set search_path = notify, public as $$
    select case when p_kind = 'mention' then s.email_mentions
                when p_kind = 'trigger' and p_trigger = 'my-items' then s.email_my_items
                else s.email_alerts end
    from notify.settings_of(p_person) s
$$;

-- 3. Email deliveries in the outbox ---------------------------------------------------------------------------------

alter table delivery drop constraint delivery_channel_check;
alter table delivery drop constraint delivery_events;
alter table delivery
    alter column webhook_id drop not null,
    add column person_id uuid,  -- the person of an email (party.party); never the address
    add column notification_ids bigint[] not null default '{}' check (cardinality(notification_ids) <= 20),
    add column more_lines int not null default 0 check (more_lines >= 0),
    add constraint delivery_channel_check check (channel in ('webhook', 'email')),
    add constraint delivery_target
        check ((channel = 'webhook') = (webhook_id is not null) and (channel = 'email') = (person_id is not null)),
    add constraint delivery_events
        check (case channel
                   when 'webhook' then test = (cardinality(event_ids) = 0)
                                       and cardinality(notification_ids) = 0 and more_lines = 0
                   else cardinality(event_ids) = 0 and test = (cardinality(notification_ids) = 0)
                        and (more_lines = 0 or not test)
               end);
comment on column delivery.person_id is
    'For an email: the person it goes to. The address is read when the mail is sent, never stored here (ADR 0074)';
comment on column delivery.notification_ids is 'For an email: the lines it tells, at most 20 (notify.notification)';
comment on column delivery.more_lines is 'For an email: how many more lines the pass made for the person (and N more)';

-- A new line waits for the mail step of its pass; the lines made before this migration do not.
alter table notification add column mail_pending boolean not null default false;
alter table notification alter column mail_pending set default true;
comment on column notification.mail_pending is
    'The line waits for the mail step of the pass that made it (notify.queue_emails clears it in the same transaction)';
create index notification_mail on notification (id) where mail_pending;

-- The lines waiting for their mail step: clear the flag of each, and, when p_on (the email channel is on), queue one
-- email per person with the lines they want by email (at most 20, and the count of the others). A person with no
-- email address gets none. A line taken by another pass is skipped (`skip locked`). Returns the number of emails
-- queued. Called by notify.collect in the transaction of the pass.
create function notify.queue_emails(p_on boolean) returns int
language sql set search_path = notify, public as $$
    with pending as (
        select n.id, n.person_id, n.kind, n.trigger_id from notification n
        where n.mail_pending
        order by n.id
        for update skip locked),
    cleared as (
        update notification n set mail_pending = false from pending p where n.id = p.id
        returning n.id),
    wanted as (
        select p.id, p.person_id
        from pending p left join trigger t on t.id = p.trigger_id
        where p_on and notify.email_wanted(p.person_id, p.kind, t.code)),
    per as (
        select w.person_id, array_agg(w.id order by w.id) as ids
        from wanted w
        where party.person_email(w.person_id) is not null
        group by w.person_id),
    added as (
        insert into delivery (channel, person_id, notification_ids, more_lines, created_by)
        select 'email', p.person_id, p.ids[1:20], greatest(cardinality(p.ids) - 20, 0), 'notify.pump'
        from per p
        order by p.person_id
        returning 1)
    select count(*)::int from added
$$;
revoke execute on function notify.queue_emails(boolean) from public;

-- The lines p_ids of person p_person that still exist, that they may still read and still want by email, oldest
-- first: names and codes only, as the API gives them (the worker builds the sentences, in the person's language).
create function notify.email_lines(p_person uuid, p_ids bigint[]) returns jsonb
language sql stable set search_path = notify, public as $$
    select coalesce(jsonb_agg(jsonb_build_object(
               'id', n.id, 'kind', n.kind, 'created_at', n.created_at, 'organization', o.name, 'ci_id', n.ci_id,
               'item_count', n.item_count, 'change_set_id', n.change_set_id, 'params', n.params) order by n.id),
           '[]'::jsonb)
    from notification n
    left join trigger t on t.id = n.trigger_id
    left join party.organization_info o on o.id = n.org_id
    where n.id = any (p_ids) and n.person_id = p_person
      and notify.person_reads(p_person, n.org_id) and notify.email_wanted(p_person, n.kind, t.code)
$$;
revoke execute on function notify.email_lines(uuid, bigint[]) from public;

-- Take up to p_limit emails due at p_now, oldest first: count the attempt and set a lease of p_lease_seconds, as
-- notify.take_deliveries does for webhooks (`skip locked`: an email is sent by one worker). Returns each with the
-- address of its person, read now (null when there is none), the language of the person, its lines (read again) and
-- the count of the others.
create function notify.take_emails(p_now timestamptz, p_limit int, p_lease_seconds int) returns jsonb
language sql set search_path = notify, public as $$
    with due as (
        select d.id from delivery d
        where d.state = 'queued' and d.channel = 'email' and d.next_attempt_at <= p_now
        order by d.next_attempt_at, d.id
        limit p_limit
        for update of d skip locked),
    taken as (
        update delivery d
        set attempts = d.attempts + 1, next_attempt_at = p_now + make_interval(secs => p_lease_seconds),
            updated_at = p_now
        from due where d.id = due.id
        returning d.id, d.attempts, d.test, d.person_id, d.notification_ids, d.more_lines)
    select coalesce(jsonb_agg(jsonb_build_object(
               'id', t.id, 'attempt', t.attempts, 'test', t.test, 'to', party.person_email(t.person_id),
               'language', s.language,
               'lines', case when t.test then '[]'::jsonb else notify.email_lines(t.person_id, t.notification_ids) end,
               'more', t.more_lines) order by t.id), '[]'::jsonb)
    from taken t cross join lateral notify.settings_of(t.person_id) s
$$;
revoke execute on function notify.take_emails(timestamptz, int, int) from public;

-- The outcome of the attempt of email p_id at p_now: the SMTP code of the answer (null: none) and a short error code
-- (null: none). 2xx or 3xx with no error: sent. 5xx, no address (`no_address`), an address Cairn does not send to
-- (`bad_address`) or no line left (`no_lines`): failed at once. Otherwise (4xx, a broken connection, a time limit, a
-- setting to fix) the email waits for its next attempt (notify.retry_wait, as webhooks) or has failed. Returns `{state, next_attempt_at}`; null when the email is not
-- waiting any more (another worker recorded it).
create function notify.record_email(p_id bigint, p_now timestamptz, p_code int, p_error text) returns jsonb
language plpgsql set search_path = notify, public as $$
declare
    d delivery;
    v_wait interval;
begin
    select * into d from delivery where id = p_id and state = 'queued' and channel = 'email' for update;
    if d.id is null then
        return null;
    end if;
    if p_error is null and p_code between 200 and 399 then
        update delivery set state = 'sent', sent_at = p_now, last_status = p_code, last_error = null,
                            updated_at = p_now
        where id = d.id;
        return jsonb_build_object('state', 'sent', 'next_attempt_at', null);
    end if;
    if not (coalesce(p_code between 500 and 599, false)
            or coalesce(p_error in ('no_address', 'bad_address', 'no_lines'), false)) then
        v_wait := notify.retry_wait(d.attempts);
    end if;
    update delivery
    set state = case when v_wait is null then 'failed' else 'queued' end,
        next_attempt_at = coalesce(p_now + v_wait, next_attempt_at),
        last_status = case when p_code between 100 and 599 then p_code end, last_error = p_error, updated_at = p_now
    where id = d.id
    returning * into d;
    return jsonb_build_object(
        'state', d.state, 'next_attempt_at', case when d.state = 'queued' then d.next_attempt_at end);
end $$;
revoke execute on function notify.record_email(bigint, timestamptz, int, text) from public;

-- Queue a test mail to the caller's own person (POST /notification-channels/email/test), as the caller: only an
-- administrator may (the policy of notify.delivery). `{"no_person": true}` for a caller with no person,
-- `{"no_address": true}` for a person with no email address; else the delivery `{id, state, created_at}`.
create function notify.queue_test_email() returns jsonb
language plpgsql set search_path = notify, public as $$
declare
    v_person uuid := notify.caller_person();
    d notify.delivery;
begin
    if v_person is null then
        return jsonb_build_object('no_person', true);
    end if;
    if party.person_email(v_person) is null then
        return jsonb_build_object('no_address', true);
    end if;
    insert into notify.delivery (channel, person_id, test, created_by)
    values ('email', v_person, true, coalesce((select a.actor from notify.change_actor() a), 'anonymous'))
    returning * into d;
    return jsonb_build_object('id', d.id, 'state', d.state, 'created_at', d.created_at);
end $$;

-- 4. The pass ------------------------------------------------------------------------------------------------------

-- Replaces notify.collect of migration 0085 (dropped: one more argument). p_email: the email channel is on (the
-- worker has an SMTP host). After the match, the lines of the pass get their emails (notify.queue_emails); the answer
-- of a pass that kept change sets also says `emails`. Otherwise the same.
drop function notify.collect(int);
create function notify.collect(p_limit int, p_email boolean default false) returns jsonb
language plpgsql set search_path = notify, public as $$
declare
    v_rule record := notify.collect_rule();
    v_taken bigint[];
    v_kept bigint[];
    v_by_type jsonb;
    v_ids bigint[];
    v_made record;
    v_emails int;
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
        select * into v_made from notify.match(v_ids);
    else
        select 0 as deliveries, 0 as notifications into v_made;
    end if;
    v_emails := notify.queue_emails(coalesce(p_email, false));
    return jsonb_build_object(
        'changes', cardinality(v_taken), 'kept', cardinality(v_kept),
        'events', (select coalesce(sum(value::int), 0) from jsonb_each_text(v_by_type)), 'by_type', v_by_type,
        'deliveries', v_made.deliveries, 'notifications', v_made.notifications, 'emails', v_emails);
end $$;
revoke execute on function notify.collect(int, boolean) from public;
