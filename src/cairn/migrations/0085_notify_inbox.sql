-- Phase 7, step 7: notifications in Cairn, the bell (roadmap 7.3, part 1; section 2.6 of the phase 7 design;
-- ADR 0073).
--
-- A trigger may now tell people instead of calling a webhook: the action `notify`, with its recipients.
--
-- - `notify.trigger.recipients jsonb`: `{"people": [ids], "teams": [ids], "contact_roles": [codes]}`: people, the
--   members of teams, and the contacts of the item with these roles (party.ci_contact: "the owner", "the support
--   team"). Set for the action `notify` only. The check `trigger_action_check` is widened to `notify`; the check
--   `trigger_action` (a webhook for the action webhook, none otherwise) is unchanged. New columns with no default:
--   the table is not written again (ADR 0072).
-- - `notify.trigger.lifecycle_to text[]`: for `ci.lifecycle_changed`, only the changes to these states (null: every
--   change). It lets one trigger say "retired, deleted or moved": a condition of the filter engine is tested on every
--   type, so it cannot say "retired" for the lifecycle changes only. For webhooks too.
-- - `notify.person_reads(person, org)`: may this person read this organization in Cairn? The one rule of "who really
--   gets it", computed from the grants, because the worker does not know the roles of a token: an active person with
--   a sign-in (`keycloak_subject`), and read isolation off, or the organization shared (`shared_read`), or covered by
--   the grants of the person (`rights.covered_by_grants(subject)`, their teams included). An administrator with no
--   grant is not covered (question 6 of the design). A person with no sign-in reads nothing in Cairn.
-- - `notify.notification`: one line for one person. `kind` (`trigger` now; `mention`, `date_alert` and `system`
--   come with steps 9 and 10), `org_id`, `ci_id` (the item when the line is about one item), `trigger_id`,
--   `change_set_id`, `item_count`, `params` (names and codes only: the UI builds the sentence, so it can be French
--   later), `created_at`, `read_at`. One line per person, trigger, change set and organization: a bulk change of
--   2,000 items gives one line with `item_count` 2,000 (a change of the items of two organizations gives one line per
--   organization, so that every line keeps the rule of its own organization). The email of step 8 and the settings
--   of a person (`notify.person_setting`) read these lines; nothing here needs to change for them.
-- - Policy (cairn_scoped): the line of the caller's own person (`rights.caller_parties()`), and its organization
--   readable now (`rights.read_orgs()`): a person who loses access no longer sees their old lines. The statements of
--   the API also keep only the caller's own lines, for a caller who keeps the owner role (read isolation off, an
--   administrator). A caller may only set `read_at` (a column grant).
-- - `notify.tell(trigger, events)`: the lines of the events of one trigger (in the pass, as the owner).
-- - Retention: `notify.cleanup_notifications()`, called by the daily job notify.cleanup after notify.cleanup:
--   read lines older than the setting `notification_days` (90) are deleted.
-- - The seeded trigger `my-items`, off: "Tell the contacts of an item when it is retired, deleted or moved" (the
--   contact roles owner, business owner, technical owner and support team). It listens to ci.moved (an event of the
--   new organization) and ci.moved_out (of the old one): notify.person_reads then keeps, for each contact, the line
--   of the organization they may read.
-- - Published by the party module for it: `party.people_of(uuid[])` (the active people among the parties given and
--   the active members of the active teams given) and `party.person_subject(uuid)` (the sign-in of an active person).
--
-- Replaced functions (each from its latest definition):
-- - `notify.collect` of migration 0084: the answer has `deliveries` and `notifications` too, when it kept a change set.
-- - `notify.match` of migration 0084: dropped and made again with two out parameters (deliveries, notifications);
--   the action `notify` (`notify.tell`) and `lifecycle_to`. Only notify.collect calls it.
-- - `notify.trg_trigger_rules`, `notify.trg_trigger_history`, `notify.trigger_json`, `notify.add_trigger`,
--   `notify.update_trigger` of migration 0084: the action, the recipients and `lifecycle_to`.
-- - `notify.collect_rule` of migration 0084 is not changed: it already counts every enabled trigger, of either action
--   (the volume guard of ADR 0072).
--
-- No SECURITY DEFINER function. The worker writes the lines as the owner of the tables.
--
-- Undo: `drop table notify.notification;` drop the functions notify.person_reads, notify.tell,
-- notify.cleanup_notifications, notify.recipients_ok, notify.recipients_json, party.people_of and
-- party.person_subject; `delete from notify.trigger where action = 'notify';` `alter table notify.trigger drop column
-- recipients, drop column lifecycle_to;` put back the check of the action of migration 0083 and the check
-- setting_value of migration 0084; `delete from notify.setting where key = 'notification_days';` drop notify.match and
-- create the functions named above again from migration 0084. Webhooks, triggers of webhooks and deliveries are kept.

-- 1. What the module party publishes for it --------------------------------------------------------------------------

set local search_path = party, public;

-- The people a notification goes to, from a list of parties: each active person of the list, and each active member
-- of each active team of the list. `party_id` is the party of the list the person comes from. Published for other
-- modules (the recipients of a trigger, ADR 0073); its columns only grow.
create function party.people_of(p_parties uuid[])
returns table (party_id uuid, person_id uuid)
language sql stable set search_path = party, public as $$
    select p.id, p.id
    from party p
    where p.id = any (p_parties) and p.kind = 'person' and p.active
    union
    select t.id, m.person_id
    from party t
    join team_member m on m.team_id = t.id
    join party p on p.id = m.person_id and p.kind = 'person' and p.active
    where t.id = any (p_parties) and t.kind = 'team' and t.active
$$;

-- The sign-in (Keycloak subject) of an active person; null for anyone else. Published for other modules: the module
-- notify computes from it what a person may read (rights.covered_by_grants). Never logged.
create function party.person_subject(p_person uuid)
returns text
language sql stable set search_path = party, public as $$
    select p.keycloak_subject from party p where p.id = p_person and p.kind = 'person' and p.active
$$;

-- 2. Who may read what ----------------------------------------------------------------------------------------------

set local search_path = notify, public;

-- May person p_person read organization p_org in Cairn? An active person with a sign-in, and read isolation off, or
-- the organization shared, or covered by their grants (with their teams and the subtree of each grant). Computed from
-- the grants only: the worker knows no token, so an administrator with no grant is not covered (question 6 of the
-- design). The one rule of every notification (ADR 0073).
create function notify.person_reads(p_person uuid, p_org uuid) returns boolean
language sql stable set search_path = notify, public as $$
    select s.subject is not null
           and (not rights.read_scope_checked()
                or exists (select 1 from party.organization_info o where o.id = p_org and o.shared_read)
                or exists (select 1 from rights.covered_by_grants(s.subject) c where c.org_id = p_org))
    from (select party.person_subject(p_person) as subject) s
$$;

-- 3. The action notify ----------------------------------------------------------------------------------------------

-- The form of the recipients of a trigger: an object with the keys people, teams (ids) and contact_roles (codes),
-- each an array of at most 50, at least one recipient in all. Whether they exist is checked by the rules of a trigger.
create function notify.recipients_ok(p jsonb) returns boolean
language sql immutable as $$
    select case
        when p is null or jsonb_typeof(p) <> 'object' then false
        when exists (select 1 from jsonb_object_keys(p) k where k not in ('people', 'teams', 'contact_roles')) then false
        when exists (select 1 from jsonb_each(p) e
                     where case when jsonb_typeof(e.value) <> 'array' then true
                                else jsonb_array_length(e.value) > 50 end) then false
        when exists (select 1
                     from jsonb_array_elements(coalesce(p -> 'people', '[]'::jsonb) || coalesce(p -> 'teams', '[]'::jsonb)) x
                     where jsonb_typeof(x) <> 'string'
                        or (x #>> '{}') !~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
            then false
        when exists (select 1 from jsonb_array_elements(coalesce(p -> 'contact_roles', '[]'::jsonb)) x
                     where jsonb_typeof(x) <> 'string' or (x #>> '{}') !~ '^[a-z][a-z0-9_]{0,62}$') then false
        else jsonb_array_length(coalesce(p -> 'people', '[]'::jsonb)) + jsonb_array_length(coalesce(p -> 'teams', '[]'::jsonb))
             + jsonb_array_length(coalesce(p -> 'contact_roles', '[]'::jsonb)) >= 1
    end
$$;

alter table trigger drop constraint trigger_action_check;
alter table trigger
    add constraint trigger_action_check check (action in ('webhook', 'notify')),
    add column recipients jsonb,
    add column lifecycle_to text[]
        check (lifecycle_to is null or (cardinality(lifecycle_to) between 1 and 20
                                        and array_position(lifecycle_to, null) is null)),
    add constraint trigger_recipients
        check ((action = 'notify') = (recipients is not null)
               and (recipients is null or notify.recipients_ok(recipients)));
comment on column trigger.recipients is
    'For the action notify: {"people": [ids], "teams": [ids], "contact_roles": [codes]} (ADR 0073); null otherwise';
comment on column trigger.lifecycle_to is
    'For ci.lifecycle_changed: only the changes to these lifecycle states; null: every change (ADR 0073)';

-- The recipients as the API gives them, with the names of the people and teams and the labels of the roles (as the
-- caller: administrators only read triggers). A person or a team that is gone is left out.
create function notify.recipients_json(p jsonb) returns jsonb
language sql stable set search_path = notify, public as $$
    select case when p is null then null else jsonb_build_object(
        'people', coalesce((select jsonb_agg(jsonb_build_object('id', g.id, 'name', g.name) order by lower(g.name), g.id)
                            from party.grantee_info g
                            where g.kind = 'person'
                              and g.id in (select x::uuid from jsonb_array_elements_text(p -> 'people') x)),
                           '[]'::jsonb),
        'teams', coalesce((select jsonb_agg(jsonb_build_object('id', g.id, 'name', g.name) order by lower(g.name), g.id)
                           from party.grantee_info g
                           where g.kind = 'team'
                             and g.id in (select x::uuid from jsonb_array_elements_text(p -> 'teams') x)),
                          '[]'::jsonb),
        'contact_roles', coalesce((select jsonb_agg(jsonb_build_object('code', r.code, 'label', r.label)
                                                    order by r.sort_order, r.code)
                                   from party.contact_role r
                                   where r.code in (select jsonb_array_elements_text(p -> 'contact_roles'))),
                                  '[]'::jsonb)) end
$$;

-- 4. Notifications --------------------------------------------------------------------------------------------------

create table notification (
    id            bigint generated always as identity primary key,
    person_id     uuid not null,  -- a person (party.party); no foreign key across modules (ADR 0003)
    kind          text not null check (kind in ('trigger', 'mention', 'date_alert', 'system')),
    org_id        uuid not null,  -- the organization of what it is about; a party.organization_info
    ci_id         uuid,           -- the item, when the line is about one item; a cmdb.ci_info
    trigger_id    uuid references trigger (id) on delete set null,
    change_set_id bigint,         -- the change it is about; a cmdb.change_set_info
    item_count    int not null default 1 check (item_count >= 1),
    params        jsonb not null default '{}'
        check (jsonb_typeof(params) = 'object' and octet_length(params::text) <= 8192),
    created_at    timestamptz not null default now(),
    read_at       timestamptz
);
comment on table notification is
    'Notifications in Cairn (ADR 0073): one line for one person, about one change of one organization. Written by the '
    'job notify.pump; each person reads and marks their own lines';
comment on column notification.params is
    'Names and codes only (the trigger, the types, the item, the actor, the lifecycle): the UI builds the sentence';
comment on column notification.item_count is 'How many items of the change the line is about (a bulk change: many)';
create index notification_person on notification (person_id, id desc);
create index notification_unread on notification (person_id) where read_at is null;
create index notification_read on notification (read_at) where read_at is not null;
-- One line per person, trigger, change set and organization, even if a pass met the change set twice.
create unique index notification_once on notification (person_id, trigger_id, change_set_id, org_id)
    where kind = 'trigger';

alter table notification enable row level security;
create policy notification_own on notification for select to cairn_scoped
    using (person_id = any ((select rights.caller_parties())::uuid[])
           and org_id = any ((select rights.read_orgs())::uuid[]));
create policy notification_mark on notification for update to cairn_scoped
    using (person_id = any ((select rights.caller_parties())::uuid[])
           and org_id = any ((select rights.read_orgs())::uuid[]))
    with check (person_id = any ((select rights.caller_parties())::uuid[])
                and org_id = any ((select rights.read_orgs())::uuid[]));
grant select on notification to cairn_scoped;
grant update (read_at) on notification to cairn_scoped;

-- Read lines are kept 90 days (question 17 of the design).
alter table setting drop constraint setting_value;
alter table setting add constraint setting_value check (case key
    when 'event_days' then jsonb_typeof(value) = 'number' and (value::text) ~ '^[0-9]+$'
        and (value::text)::numeric between 1 and 3650
    when 'delivery_days' then jsonb_typeof(value) = 'number' and (value::text) ~ '^[0-9]+$'
        and (value::text)::numeric between 1 and 3650
    when 'notification_days' then jsonb_typeof(value) = 'number' and (value::text) ~ '^[0-9]+$'
        and (value::text)::numeric between 1 and 3650
    else true end);
insert into setting (key, value, description, updated_by) values
    ('notification_days', '90',
     'Days a read notification is kept; the daily job notify.cleanup deletes the older ones', 'migration 0085');

-- For the job notify.cleanup, after notify.cleanup: delete the lines read more than `notification_days` ago (90 by
-- default). Unread lines stay. Returns `{deleted}`.
create function notify.cleanup_notifications() returns jsonb
language sql set search_path = notify, public as $$
    with gone as (
        delete from notification n
        where n.read_at is not null and n.read_at < now() - make_interval(days => coalesce(
            (select (s.value::text)::int from setting s where s.key = 'notification_days'), 90))
        returning 1)
    select jsonb_build_object('deleted', count(*)) from gone
$$;
revoke execute on function notify.cleanup_notifications() from public;

-- The lines of the events p_events of trigger p_trigger (action notify), in the pass, as the owner. The recipients
-- are its people, the members of its teams, and the contacts of each item with its roles (each a person, or the
-- members of a team). A person gets a line only for an organization they may read (notify.person_reads). One line per
-- person, change set and organization, with the count of its items; `ci_id` and the name of the item when it is one
-- item. Returns the number of lines made.
create function notify.tell(p_trigger uuid, p_events bigint[]) returns int
language plpgsql set search_path = notify, public set jit = off as $$
declare
    t notify.trigger;
    v_parties uuid[];
    v_roles text[];
    v_n int;
begin
    select * into t from trigger x where x.id = p_trigger;
    if t.id is null or t.recipients is null or cardinality(p_events) = 0 then
        return 0;
    end if;
    v_parties := array(select x::uuid from jsonb_array_elements_text(coalesce(t.recipients -> 'people', '[]'::jsonb)) x)
                 || array(select x::uuid from jsonb_array_elements_text(coalesce(t.recipients -> 'teams', '[]'::jsonb)) x);
    v_roles := array(select jsonb_array_elements_text(coalesce(t.recipients -> 'contact_roles', '[]'::jsonb)));
    with ev as materialized (
        select e.id, e.type, e.org_id, e.ci_id, e.class_code, e.subject_name, e.change_set_id, e.actor, e.data
        from event e where e.id = any (p_events)),
    fixed as (
        select distinct p.person_id from party.people_of(v_parties) p),
    contact as (
        select distinct k.ci_id, p.person_id
        from party.ci_contact_info k
        cross join lateral party.people_of(array[k.party_id]) p
        where cardinality(v_roles) > 0 and k.role = any (v_roles)
          and k.ci_id in (select ev.ci_id from ev where ev.ci_id is not null)),
    pairs as (
        select f.person_id, ev.id as event_id from ev cross join fixed f
        union
        select c.person_id, ev.id from ev join contact c on c.ci_id = ev.ci_id),
    readers as (
        select r.person_id, r.org_id
        from (select distinct p.person_id, ev.org_id from pairs p join ev on ev.id = p.event_id) r
        where notify.person_reads(r.person_id, r.org_id)),
    grouped as (
        select p.person_id, ev.org_id, ev.change_set_id,
               count(distinct ev.ci_id)::int as items,
               array_agg(distinct ev.type order by ev.type) as types,
               (array_agg(ev.id order by ev.id desc))[1] as last_id,
               (array_agg(ev.id order by ev.id desc) filter (where ev.type = 'ci.lifecycle_changed'))[1] as life_id
        from pairs p
        join ev on ev.id = p.event_id
        join readers r on r.person_id = p.person_id and r.org_id = ev.org_id
        group by p.person_id, ev.org_id, ev.change_set_id),
    added as (
        insert into notification (person_id, kind, org_id, ci_id, trigger_id, change_set_id, item_count, params)
        select g.person_id, 'trigger', g.org_id, case when g.items = 1 then l.ci_id end, t.id, g.change_set_id,
               greatest(g.items, 1),
               jsonb_strip_nulls(jsonb_build_object(
                   'trigger', t.code, 'trigger_name', t.name, 'types', to_jsonb(g.types), 'actor', l.actor,
                   'item', case when g.items = 1 then jsonb_build_object('name', l.subject_name,
                                                                          'class', l.class_code) end,
                   'lifecycle', case when lc.id is not null then jsonb_build_object('from', lc.data -> 'from',
                                                                                     'to', lc.data -> 'to') end))
        from grouped g
        join ev l on l.id = g.last_id
        left join ev lc on lc.id = g.life_id
        order by g.change_set_id, g.person_id
        on conflict (person_id, trigger_id, change_set_id, org_id) where kind = 'trigger' do nothing
        returning 1)
    select count(*)::int into v_n from added;
    return v_n;
end $$;
revoke execute on function notify.tell(uuid, bigint[]) from public;

-- 5. Matching --------------------------------------------------------------------------------------------------------

-- Replaces notify.match of migration 0084 (dropped: the answer has two out parameters now). The same, with: the
-- triggers of the action notify are live with no webhook, `lifecycle_to` keeps only the lifecycle changes to its
-- states, and a trigger of the action notify makes its lines (notify.tell) instead of deliveries. Returns the
-- deliveries and the notifications made.
drop function notify.match(bigint[]);
create function notify.match(p_events bigint[], out deliveries int, out notifications int)
language plpgsql set search_path = notify, public set jit = off as $$
declare
    t record;
    v_ids bigint[];
    v_items uuid[];
    v_query jsonb;
    v_problem text;
    v_state text;
    v_n int;
begin
    deliveries := 0;
    notifications := 0;
    for t in
        with ev as (
            select e.id, e.type, e.origin, e.org_id, e.class_code, e.data from event e where e.id = any (p_events)),
        live as (
            select x.id, x.action, x.webhook_id, x.event_types, x.origins, x.org_id, x.class_code, x.condition,
                   x.lifecycle_to, x.state, x.problem, x.row_version,
                   case when x.class_code is null then null
                        else array(select k.code from cmdb.ci_class k join cmdb.ci_class r on k.path <@ r.path
                                   where r.code = x.class_code) end as classes
            from trigger x left join webhook w on w.id = x.webhook_id
            where x.enabled and ((x.action = 'webhook' and w.enabled) or x.action = 'notify')),
        scope as (
            select l.id as trigger_id, s.org_id
            from live l cross join lateral party.organization_subtree(l.org_id) s(org_id)
            where l.org_id is not null),
        hit as (
            select l.id as trigger_id, ev.id as event_id
            from ev join live l on ev.type = any (l.event_types) and ev.origin = any (l.origins)
            where (l.org_id is null
                   or exists (select 1 from scope s where s.trigger_id = l.id and s.org_id = ev.org_id))
              and (l.classes is null or ev.class_code = any (l.classes))
              and (ev.type <> 'ci.lifecycle_changed' or l.lifecycle_to is null
                   or ev.data ->> 'to' = any (l.lifecycle_to)))
        select l.id, l.action, l.webhook_id, l.class_code, l.condition, l.state, l.problem, l.row_version,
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
        if t.action = 'notify' then
            notifications := notifications + notify.tell(t.id, v_ids);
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
        deliveries := deliveries + v_n;
    end loop;
end $$;
revoke execute on function notify.match(bigint[]) from public;

-- Replaces notify.collect of migration 0084: when it read change sets, the answer also says how many deliveries and
-- notifications the pass made (not when it kept none: that answer is unchanged). Otherwise the same.
create or replace function notify.collect(p_limit int) returns jsonb
language plpgsql set search_path = notify, public as $$
declare
    v_rule record := notify.collect_rule();
    v_taken bigint[];
    v_kept bigint[];
    v_by_type jsonb;
    v_ids bigint[];
    v_made record;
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
    return jsonb_build_object(
        'changes', cardinality(v_taken), 'kept', cardinality(v_kept),
        'events', (select coalesce(sum(value::int), 0) from jsonb_each_text(v_by_type)), 'by_type', v_by_type,
        'deliveries', v_made.deliveries, 'notifications', v_made.notifications);
end $$;

-- 6. Rules and versions of a trigger ---------------------------------------------------------------------------------

-- Replaces notify.trg_trigger_rules of migration 0084: the action notify needs its recipients (people and teams that
-- exist and are active, contact roles that exist and are active; "active" is checked only when the recipients are
-- new or changed) and no webhook; the action webhook needs a webhook and no recipients. `lifecycle_to` holds states
-- of the lifecycle and needs the type ci.lifecycle_changed. Otherwise the same.
create or replace function notify.trg_trigger_rules() returns trigger
language plpgsql as $$
declare
    v_cs bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
    v_actor text := (select i.actor from cmdb.change_set_info i where i.id = v_cs);
    v_problem text;
    v_new_recipients boolean;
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
    if new.action = 'webhook' and new.recipients is not null then
        raise exception 'a trigger that calls a webhook has no recipients' using errcode = 'CMD01';
    end if;
    if new.action = 'notify' then
        if new.webhook_id is not null then
            raise exception 'a trigger that notifies people calls no webhook' using errcode = 'CMD01';
        end if;
        if not notify.recipients_ok(new.recipients) then
            raise exception 'choose at least one person, team or contact role (at most 50 of each)'
                using errcode = 'CMD01';
        end if;
        -- Who is still active is checked only when the recipients are new or changed (as the class and the
        -- condition below): a person who left later does not block a change of another field, such as turning
        -- the trigger off.
        v_new_recipients := tg_op = 'INSERT' or new.recipients is distinct from old.recipients;
        if v_new_recipients
           and exists (select 1 from jsonb_array_elements_text(coalesce(new.recipients -> 'people', '[]'::jsonb)) x
                   where not exists (select 1 from party.grantee_info g
                                     where g.id = x::uuid and g.kind = 'person' and g.active)) then
            raise exception 'a person of the recipients is unknown or no longer active' using errcode = 'CMD01';
        end if;
        if v_new_recipients
           and exists (select 1 from jsonb_array_elements_text(coalesce(new.recipients -> 'teams', '[]'::jsonb)) x
                   where not exists (select 1 from party.grantee_info g
                                     where g.id = x::uuid and g.kind = 'team' and g.active)) then
            raise exception 'a team of the recipients is unknown or no longer active' using errcode = 'CMD01';
        end if;
        if v_new_recipients
           and exists (select 1
                       from jsonb_array_elements_text(coalesce(new.recipients -> 'contact_roles', '[]'::jsonb)) x
                       where not exists (select 1 from party.contact_role r where r.code = x and r.active)) then
            raise exception 'a contact role of the recipients is unknown or no longer used' using errcode = 'CMD01';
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
    end if;
    if new.lifecycle_to is not null then
        if cardinality(new.lifecycle_to) = 0 then
            new.lifecycle_to := null;
        elsif not 'ci.lifecycle_changed' = any (new.event_types) then
            raise exception 'lifecycle states need the event type ci.lifecycle_changed' using errcode = 'CMD01';
        elsif cardinality(new.lifecycle_to) > 20 or array_position(new.lifecycle_to, null) is not null
              or exists (select 1 from unnest(new.lifecycle_to) s
                         where not exists (select 1 from cmdb.lifecycle_state l where l.code = s)) then
            raise exception 'choose up to 20 states of the lifecycle' using errcode = 'CMD01';
        else
            new.lifecycle_to := array(select distinct x from unnest(new.lifecycle_to) x order by x);
        end if;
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

-- Replaces notify.trg_trigger_history of migration 0084: the version holds the recipients and lifecycle_to too.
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
                              'condition', r.condition, 'lifecycle_to', to_jsonb(r.lifecycle_to),
                              'action', r.action, 'webhook', wh.code, 'recipients', r.recipients,
                              'enabled', r.enabled, 'row_version', r.row_version),
           w.actor, w.change_set_id
    from notify.change_actor() w left join notify.webhook wh on wh.id = r.webhook_id;
    return null;
end $$;

-- 7. What the API calls ----------------------------------------------------------------------------------------------

-- Replaces notify.trigger_json of migration 0084: with lifecycle_to and the recipients (named).
create or replace function notify.trigger_json(t notify.trigger) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'code', t.code, 'name', t.name, 'description', t.description, 'event_types', to_jsonb(t.event_types),
        'origins', to_jsonb(t.origins),
        'organization', case when t.org_id is not null then jsonb_build_object(
            'id', t.org_id, 'name', (select o.name from party.organization_info o where o.id = t.org_id)) end,
        'class_code', t.class_code,
        'class_label', (select k.label from cmdb.ci_class k where k.code = t.class_code),
        'condition', t.condition, 'lifecycle_to', to_jsonb(t.lifecycle_to), 'state', t.state, 'problem', t.problem,
        'action', t.action, 'webhook', (select w.code from notify.webhook w where w.id = t.webhook_id),
        'recipients', notify.recipients_json(t.recipients),
        'enabled', t.enabled, 'created_by', t.created_by, 'created_at', t.created_at, 'updated_by', t.updated_by,
        'updated_at', t.updated_at, 'row_version', t.row_version)
$$;

-- Replaces notify.add_trigger of migration 0084. p holds code, name, description, event_types, origins (default:
-- every origin but sync), organization_id, class_code, condition, lifecycle_to, action (webhook by default), webhook
-- (a code, for the action webhook), recipients (for the action notify), enabled. CMD01 for an unknown webhook,
-- class, organization, person, team or role, and for a condition that does not fit the model.
create or replace function notify.add_trigger(p jsonb) returns jsonb
language plpgsql as $$
declare
    v_action text := coalesce(p ->> 'action', 'webhook');
    v_hook uuid := (select w.id from notify.webhook w where w.code = p ->> 'webhook');
    t notify.trigger;
begin
    if v_action = 'webhook' and v_hook is null then
        raise exception 'unknown webhook' using errcode = 'CMD01';
    end if;
    if v_action = 'notify' and p ->> 'webhook' is not null then
        raise exception 'a trigger that notifies people calls no webhook' using errcode = 'CMD01';
    end if;
    insert into notify.trigger (code, name, description, event_types, origins, org_id, class_code, condition,
                                lifecycle_to, action, webhook_id, recipients, enabled, created_by, updated_by,
                                change_set_id)
    values (p ->> 'code', p ->> 'name', p ->> 'description', array(select jsonb_array_elements_text(p -> 'event_types')),
            case when jsonb_typeof(p -> 'origins') = 'array' then array(select jsonb_array_elements_text(p -> 'origins'))
                 else array['ui', 'api', 'csv', 'job'] end,
            (p ->> 'organization_id')::uuid, p ->> 'class_code', nullif(p -> 'condition', 'null'::jsonb),
            case when jsonb_typeof(p -> 'lifecycle_to') = 'array'
                 then array(select jsonb_array_elements_text(p -> 'lifecycle_to')) end,
            v_action, case when v_action = 'webhook' then v_hook end,
            case when v_action = 'notify' then coalesce(nullif(p -> 'recipients', 'null'::jsonb), '{}'::jsonb) end,
            coalesce((p ->> 'enabled')::boolean, true), '', '', 0)
    returning * into t;
    return notify.trigger_json(t);
end $$;

-- Replaces notify.update_trigger of migration 0084. p_changes holds the keys to change (name, description,
-- event_types, origins, organization_id, class_code, condition, lifecycle_to, action, webhook, recipients, enabled;
-- a null organization_id means every organization, a null class_code every class, a null condition none, a null
-- lifecycle_to every change). A trigger that becomes `notify` drops its webhook; one that becomes `webhook` drops its
-- recipients and needs a webhook; recipients given to a trigger that is or stays `webhook` are refused (not dropped).
-- Null when there is no such trigger; `{"stale": true}` when p_row_version is given
-- and the trigger changed since.
create or replace function notify.update_trigger(p_code text, p_changes jsonb, p_row_version int) returns jsonb
language plpgsql as $$
declare
    t notify.trigger;
    v_hook uuid;
    v_action text;
begin
    select * into t from notify.trigger where code = p_code for update;
    if t.id is null then
        return null;
    end if;
    if p_row_version is not null and p_row_version <> t.row_version then
        return jsonb_build_object('stale', true);
    end if;
    v_action := coalesce(p_changes ->> 'action', t.action);
    if p_changes ? 'webhook' and p_changes ->> 'webhook' is not null then
        v_hook := (select w.id from notify.webhook w where w.code = p_changes ->> 'webhook');
        if v_hook is null then
            raise exception 'unknown webhook' using errcode = 'CMD01';
        end if;
    end if;
    if v_action = 'webhook' and coalesce(v_hook, t.webhook_id) is null then
        raise exception 'choose the webhook to call' using errcode = 'CMD01';
    end if;
    if v_action = 'notify' and v_hook is not null then
        raise exception 'a trigger that notifies people calls no webhook' using errcode = 'CMD01';
    end if;
    if v_action = 'webhook' and p_changes ? 'recipients' and p_changes -> 'recipients' <> 'null'::jsonb then
        raise exception 'a trigger that calls a webhook has no recipients: choose the action notify'
            using errcode = 'CMD01';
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
        lifecycle_to = case when not p_changes ? 'lifecycle_to' then x.lifecycle_to
                            when jsonb_typeof(p_changes -> 'lifecycle_to') = 'array'
                            then array(select jsonb_array_elements_text(p_changes -> 'lifecycle_to')) end,
        action = v_action,
        webhook_id = case when v_action = 'notify' then null else coalesce(v_hook, x.webhook_id) end,
        recipients = case when v_action = 'webhook' then null
                          when p_changes ? 'recipients' then coalesce(nullif(p_changes -> 'recipients', 'null'::jsonb),
                                                                      '{}'::jsonb)
                          else coalesce(x.recipients, '{}'::jsonb) end,
        enabled = case when p_changes ? 'enabled' then (p_changes ->> 'enabled')::boolean else x.enabled end
    where x.id = t.id
    returning * into t;
    return notify.trigger_json(t);
end $$;

-- 8. The trigger "my items", off -------------------------------------------------------------------------------------

-- Seeded without a change set and without a version (as the defaults of other migrations): an administrator turns it
-- on in the page "Triggers", and that change is a version.
alter table trigger disable trigger trigger_0_rules;
alter table trigger disable trigger trigger_history;
insert into trigger (code, name, description, event_types, origins, lifecycle_to, action, recipients, enabled,
                     created_by, updated_by, change_set_id)
values ('my-items', 'Tell the contacts of an item when it is retired, deleted or moved',
        'The owner, the business owner, the technical owner and the support team of an item get a notification in '
        'Cairn when the item is retired, deleted or moved to another organization.',
        array['ci.deleted', 'ci.lifecycle_changed', 'ci.moved', 'ci.moved_out'], array['api', 'csv', 'job', 'ui'],
        array['retired'],
        'notify',
        '{"people": [], "teams": [], "contact_roles": ["business_owner", "owner", "support_team", "technical_owner"]}',
        false, 'migration 0085', 'migration 0085', 0);
alter table trigger enable trigger trigger_0_rules;
alter table trigger enable trigger trigger_history;
