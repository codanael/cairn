-- Phase 7, step 9: mentions in notes (roadmap 7.3, part 3; section 2.6 of the phase 7 design; ADR 0075).
--
-- In a note, `@username` names a person. `collab.add_note` finds the names in the text and resolves them in the same
-- statement, as the caller, against the people the caller may see (`party.grantee_info`, whose policy is the one of
-- party.party: with read isolation on, the people of the organizations the caller reads, the people of no
-- organization, and the caller themself; with it off, everyone). It writes one row of `collab.note_mention` per
-- person found. A name that is not found, or the name of a person the caller may not see, stays plain text: the
-- answer of the API and the note look the same in both cases, so a mention never tells that a hidden person exists.
--
-- - `party.grantee_info` gets the column `username` (its columns only grow; still security_invoker).
-- - `collab.mention_names(text)`: the names written in a text, lower case, each once: `@` after the start of the text
--   or after a character that is not a letter, a digit, `_`, `.`, `@`, `/` or `-` (so an email address is not a
--   mention), then a letter or a digit, then letters, digits, `.`, `_` or `-`, ending on a letter, a digit or `_`
--   (so the dot that ends a sentence is not part of the name). At most 200 characters. The same rule as
--   `MENTION` of ui/src/app/mentions.ts: keep the two the same. A note holds at most 50 different names (CMD01).
-- - `collab.note_mention`: (note, person). Written once, with the note; never changed. The policy: the note is
--   visible to the caller. Insert as the caller only for a note of the change set of this transaction and a person the
--   caller sees.
-- - The note as the API gives it (`collab.note_json`) has `mentions`: the people of its mentions that the reader may
--   see now (id, user name, name), none for a removed note. The UI draws `@username` as a link only for these.
-- - The event `note.added` (`collab.events_of`) carries the ids of the mentioned people in `data.mentions` (none for
--   a note removed before the pass). Ids only: the module notify reads mentions only through the event, and collab
--   does not know notify. `GET /events` leaves `mentions` out of `data`.
-- - The pass (`notify.collect`) always reads the notes with mentions, also when no trigger listens to `note.added` or
--   to the origin of the change (the volume guard of ADR 0072 does not apply to them: a mention is one person who
--   wrote a note). `notify.tell_mentions` writes one line of kind `mention` per note and person who may read the
--   organization of the item (`notify.person_reads`), but not to the author of the note. One line per person and
--   note (unique index). The mail follows `email_mentions` (notify.email_wanted, migration 0086, unchanged).
--
-- Replaced functions (each from its latest definition):
-- - `collab.note_json` and `collab.add_note` of migration 0079: the mentions.
-- - `collab.events_of` of migration 0082: `mentions` in the data of `note.added`.
-- - `notify.collect(int, boolean)` of migration 0086: the notes with mentions of every change set taken, and their
--   lines; the answer of a pass that made events also says `mentions` (the lines of kind mention).
--
-- No SECURITY DEFINER function. Notes stay append only: a note is never edited, so a name is resolved once, when the
-- note is added.
--
-- Undo: `drop table collab.note_mention;` drop collab.mention_names and notify.tell_mentions; `drop index
-- notify.notification_mention_once;` `delete from notify.notification where kind = 'mention';` create the functions
-- named above again from migrations 0079, 0082 and 0086, and party.grantee_info from migration 0015 (drop the view
-- and create it again: a column cannot be dropped by `create or replace view`; then `security_invoker` as in
-- migration 0016). The mentions are lost; the notes keep their text.

-- 1. What the module party publishes for it --------------------------------------------------------------------------

set local search_path = party, public;

-- Replaces party.grantee_info of migration 0015: the user name of a person, at the end (the columns only grow).
create or replace view grantee_info with (security_invoker = true) as
select p.id, p.kind, p.name, p.active, p.parent_id, p.username
from party p
where p.kind in ('person', 'team');
comment on view grantee_info is
    'Published interface of the party module: people and teams, for other modules (grants of the rights, mentions)';

-- 2. Mentions in the module collab -----------------------------------------------------------------------------------

set local search_path = collab, public;

-- The names a text mentions, lower case, each once (see the head of this file).
create function collab.mention_names(p_body text) returns text[]
language sql immutable as $$
    select coalesce(array_agg(distinct lower(m[1]) order by lower(m[1])), '{}'::text[])
    from regexp_matches(coalesce(p_body, ''),
                        '(?:^|[^A-Za-z0-9_.@/-])@([A-Za-z0-9](?:[A-Za-z0-9._-]{0,198}[A-Za-z0-9_])?)', 'g') m
$$;

create table note_mention (
    note_id   uuid not null references note (id),
    person_id uuid not null,  -- a person (party.grantee_info); no foreign key across modules (ADR 0003)
    primary key (note_id, person_id)
);
comment on table note_mention is
    'The people a note mentions (@username, ADR 0075), resolved as the author when the note was added';

alter table note_mention enable row level security;
create policy note_mention_read on note_mention for select to cairn_scoped
    using (exists (select 1 from collab.note n where n.id = note_mention.note_id));
-- Only with its note (a note of the change set of this transaction) and for a person the caller sees.
create policy note_mention_add on note_mention for insert to cairn_scoped
    with check (exists (select 1 from collab.note n
                        where n.id = note_mention.note_id and n.change_set_id = (select cmdb.current_change_set()))
                and exists (select 1 from party.grantee_info g
                            where g.id = note_mention.person_id and g.kind = 'person' and g.active));
grant select, insert on note_mention to cairn_scoped;

-- Replaces collab.note_json of migration 0079: `mentions`, the people of the mentions of the note that the reader
-- sees now (none for a removed note), by user name.
create or replace function collab.note_json(n collab.note, p_me text) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'id', n.id, 'ci_id', n.ci_id, 'body', n.body, 'author', n.author, 'created_at', n.created_at,
        'removed', n.removed_at is not null, 'removed_at', n.removed_at, 'removed_by', n.removed_by,
        'mine', coalesce(n.author_subject = p_me, false),
        'may_remove', n.removed_at is null
                      and (collab.may_manage() or coalesce(n.author_subject = p_me, false)),
        'mentions', case when n.removed_at is not null then '[]'::jsonb else coalesce((
            select jsonb_agg(jsonb_build_object('person_id', g.id, 'username', g.username, 'name', g.name)
                             order by lower(g.username), g.id)
            from collab.note_mention m
            join party.grantee_info g on g.id = m.person_id and g.kind = 'person'
            where m.note_id = n.id and g.username is not null), '[]'::jsonb) end)
$$;

-- Replaces collab.add_note of migration 0079: the names of the text are resolved, as the caller, against the active
-- people the caller sees; one row of collab.note_mention per person found. An unknown or hidden name stays text.
create or replace function collab.add_note(p_ci uuid, p_body text, p_me text) returns jsonb
language plpgsql as $$
declare
    n collab.note;
    v_names text[] := collab.mention_names(p_body);
begin
    if not exists (select 1 from cmdb.ci_info i where i.id = p_ci) then
        return null;
    end if;
    if cardinality(v_names) > 50 then
        raise exception 'a note mentions at most 50 people' using errcode = 'CMD01';
    end if;
    insert into collab.note (ci_id, body, author, change_set_id) values (p_ci, p_body, '', 0) returning * into n;
    if cardinality(v_names) > 0 then
        insert into collab.note_mention (note_id, person_id)
        select distinct n.id, g.id
        from party.grantee_info g
        where g.kind = 'person' and g.active and lower(g.username) = any (v_names);
    end if;
    return collab.note_json(n, p_me);
end $$;

-- Replaces collab.events_of of migration 0082: the data of `note.added` has `mentions`, the ids of the mentioned
-- people, when the note has some and is not removed. Otherwise the same events. notify.collect calls it on every pass,
-- so it must stay cheap with many notes: the notes of p_ids are read first (index note_change_set), then only their
-- mentions. Now plpgsql with plan_cache_mode = force_custom_plan, as cmdb.events_of: each call is planned with the
-- change sets it reads (a plan for any change set would expect thousands of notes and read the whole table), and
-- `jit = off`, as notify.match. No change set: no event, nothing read.
create or replace function collab.events_of(p_ids bigint[])
returns table (type text, at timestamptz, org_id uuid, ci_id uuid, class_code text, subject_name text,
               changed text[], change_set_id bigint, data jsonb)
language plpgsql stable
set search_path = collab, public set plan_cache_mode = force_custom_plan set jit = off as $$
#variable_conflict use_column
begin
    if coalesce(cardinality(p_ids), 0) = 0 then
        return;
    end if;
    return query
    with picked as materialized (
        select n.id, n.created_at, n.ci_id, n.change_set_id, n.removed_at
        from note n
        where n.change_set_id = any (p_ids)),
    mentioned as (
        select m.note_id, jsonb_agg(m.person_id order by m.person_id) as people
        from picked p
        join note_mention m on m.note_id = p.id
        where p.removed_at is null
        group by m.note_id)
    select 'note.added'::text, p.created_at, i.org_id, p.ci_id, i.class, i.name, '{}'::text[], p.change_set_id,
           jsonb_build_object('note_id', p.id)
           || case when x.people is null then '{}'::jsonb else jsonb_build_object('mentions', x.people) end
    from picked p
    join cmdb.ci_info i on i.id = p.ci_id
    left join mentioned x on x.note_id = p.id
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
    where h.change_set_id = any (p_ids) and h.op = 'insert' and h.kind in ('link', 'attachment', 'ticket');
end $$;
revoke execute on function collab.events_of(bigint[]) from public;

-- 3. Lines of kind mention in the module notify ----------------------------------------------------------------------

set local search_path = notify, public;

-- One line per person and note, even if a pass met the note twice.
create unique index notification_mention_once on notification (person_id, (params ->> 'note_id'))
    where kind = 'mention';

-- The lines of the mentions of the events p_events (`note.added` with `data.mentions`), in the pass, as the owner:
-- one per note and mentioned person who may read the organization of the item (notify.person_reads), but not to the
-- author of the note (the subject of its change set). `params`: note_id, actor, item (name, class). Returns the
-- number of lines made.
create function notify.tell_mentions(p_events bigint[]) returns int
language sql set search_path = notify, public as $$
    with ev as materialized (
        select e.id, e.org_id, e.ci_id, e.class_code, e.subject_name, e.change_set_id, e.actor,
               e.data ->> 'note_id' as note_id, e.data -> 'mentions' as mentions
        from event e
        where e.id = any (p_events) and e.type = 'note.added' and jsonb_typeof(e.data -> 'mentions') = 'array'),
    pairs as (
        select distinct on (ev.note_id, m.person_id)
               ev.id, ev.org_id, ev.ci_id, ev.class_code, ev.subject_name, ev.change_set_id, ev.actor, ev.note_id,
               m.person_id
        from ev
        cross join lateral (select x::uuid as person_id from jsonb_array_elements_text(ev.mentions) x) m
        order by ev.note_id, m.person_id, ev.id),
    added as (
        insert into notification (person_id, kind, org_id, ci_id, change_set_id, item_count, params)
        select p.person_id, 'mention', p.org_id, p.ci_id, p.change_set_id, 1,
               jsonb_build_object('note_id', p.note_id, 'actor', p.actor,
                                  'item', jsonb_build_object('name', p.subject_name, 'class', p.class_code))
        from pairs p
        left join cmdb.change_set_info c on c.id = p.change_set_id
        where notify.person_reads(p.person_id, p.org_id)
          and (c.actor_subject is null or c.actor_subject is distinct from party.person_subject(p.person_id))
        order by p.id, p.person_id
        on conflict (person_id, (params ->> 'note_id')) where kind = 'mention' do nothing
        returning 1)
    select count(*)::int from added
$$;
revoke execute on function notify.tell_mentions(bigint[]) from public;

-- Replaces notify.collect of migration 0086 (same arguments). The change sets of the origins that a trigger listens
-- to are read as before; from the other change sets taken, only the notes with mentions (ADR 0075: mentions do not
-- need a trigger). An event is kept when a trigger listens to its type from its origin, or when it is a note with
-- mentions. After the match, the lines of the mentions (notify.tell_mentions), then the emails. The answer of a pass
-- that made events or read change sets also says `mentions`; a pass that read none and made no event gives the short
-- answer, as before.
create or replace function notify.collect(p_limit int, p_email boolean default false) returns jsonb
language plpgsql set search_path = notify, public as $$
declare
    v_rule record := notify.collect_rule();
    v_taken bigint[];
    v_kept bigint[];
    v_other bigint[];
    v_by_type jsonb;
    v_ids bigint[];
    v_made record;
    v_mentions int;
    v_emails int;
begin
    v_taken := array(select t from cmdb.take_pending_changes(p_limit) t);
    v_kept := array(select c.id from cmdb.change_set_info c
                    where c.id = any (v_taken) and c.origin = any (v_rule.origins) order by c.id);
    v_other := array(select t from unnest(v_taken) t where t <> all (v_kept) order by t);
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
    if cardinality(v_kept) = 0 and cardinality(v_ids) = 0 then
        return jsonb_build_object('changes', cardinality(v_taken), 'kept', 0, 'events', 0, 'by_type', '{}'::jsonb);
    end if;
    if cardinality(v_ids) > 0 then
        select * into v_made from notify.match(v_ids);
        v_mentions := notify.tell_mentions(v_ids);
    else
        select 0 as deliveries, 0 as notifications into v_made;
        v_mentions := 0;
    end if;
    v_emails := notify.queue_emails(coalesce(p_email, false));
    return jsonb_build_object(
        'changes', cardinality(v_taken), 'kept', cardinality(v_kept),
        'events', (select coalesce(sum(value::int), 0) from jsonb_each_text(v_by_type)), 'by_type', v_by_type,
        'deliveries', v_made.deliveries, 'notifications', v_made.notifications, 'mentions', v_mentions,
        'emails', v_emails);
end $$;
revoke execute on function notify.collect(int, boolean) from public;
