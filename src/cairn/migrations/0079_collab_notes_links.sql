-- Phase 7, step 1: the module `collab` (schema `collab`): notes and web links on an item (roadmap 7.1, section 2.1
-- of the phase 7 design, ADR 0067).
--
-- - `collab.note`: a note on an item, in Markdown. A case log: append only, no edit. The author or an administrator
--   removes a note: its text is erased and the line stays, "Note removed by X on date" (personal data written by
--   mistake).
-- - `collab.link`: a web link on an item (a label and an http or https address).
-- - `collab.history`: the versions of links, written as the caller through an insert policy (the pattern of
--   reporting.history). Notes need none: they never change, and a removal is on the row.
--
-- A row belongs to its item. No copy of the organization: the policy of each table asks that the item is visible to
-- the caller (`cmdb.ci_info`, as the caller), so the policy of cmdb.ci decides, also after the item moves.
--
-- Rights (ADR 0067; the owner's answer to question 7 of the design: read-only roles may also add notes):
-- - a note: whoever reads the item and has it in their scope may add one: a grant of any level that covers its
--   organization, or write access to it, or no scope check (an administrator, sign-in off, the scope check off). A
--   shared organization seen only because it is shared is not enough: a note there would be read by every unit.
--   The API lets the read-only roles call it (mark `x-cairn-notes`);
-- - a removal: the author (the same Keycloak subject) or an administrator; also on a deleted item;
-- - a link: who may change the item, as for its contacts: the class right `update` and write access to its
--   organization (CMD03, 403). Read-only roles are refused by the API (403).
-- Every write needs a change set; its actor is the author. Messages name no item and no organization.
--
-- New published function of the module cmdb: `cmdb.check_ci_addition(uuid, boolean)` (the item exists for the caller,
-- is live, is locked until the end of the transaction, and with `p_write` the caller may change it). No new SECURITY
-- DEFINER function. `collab.ci_delete_effects(uuid[])` adds the notes and links to the delete preview (migration 0068).
-- Notes and links stay when an item is soft-deleted, and show again when it is restored.
--
-- Undo: `drop schema collab cascade; drop function cmdb.check_ci_addition(uuid, boolean);` (every note, link and link
-- version is lost; nothing else refers to them).

-- 1. What the module cmdb publishes for it ---------------------------------------------------------------------------

set local search_path = cmdb, public;

-- May the caller add something to item p_ci (a note, a link, later a file)? Published for the module collab (ADR 0003).
-- An item the caller may not read is unknown (CMD01), as one that does not exist; a deleted item takes nothing new
-- (CMD01). With p_write, the caller must also may change the item: the class right `update` (rights.check_right,
-- CMD03) and write access to its organization (CMD03). Returns the organization of the item. Runs with the rights of
-- the caller, so read isolation applies. The item row is locked (FOR SHARE) until the end of the transaction, as
-- cmdb.check_contact_change does: a delete or a move at the same time waits, and one that came first is seen. Not
-- STABLE: a STABLE function may not lock rows.
create function cmdb.check_ci_addition(p_ci uuid, p_write boolean)
returns uuid language plpgsql set search_path = cmdb, public as $$
declare
    cls smallint;
    org uuid;
    gone timestamptz;
begin
    select c.class_id, c.org_id, c.deleted_at into cls, org, gone from ci c where c.id = p_ci for share;
    if cls is null then
        raise exception 'unknown configuration item' using errcode = 'CMD01';
    end if;
    if p_write then
        perform rights.check_right(cls, 'update');
        if not rights.may_write_org(org) then
            raise exception 'you have no write access to the organization of this item' using errcode = 'CMD03';
        end if;
    end if;
    if gone is not null then
        raise exception 'the item is deleted: restore it first' using errcode = 'CMD01';
    end if;
    return org;
end $$;

-- 2. Tables ----------------------------------------------------------------------------------------------------------

create schema collab;
grant usage on schema collab to cairn_scoped;
set local search_path = collab, public;

-- An address a link may hold: http or https, a host with no user name or password, at most 2,000 characters, and none
-- of these characters: the space, the control characters (U+0001-U+001F, U+007F-U+009F; a text never holds U+0000),
-- the other Unicode spaces and the invisible format characters (zero-width ones, bidi marks such as U+202E, U+FEFF).
-- An invisible character can make an address look like another one. The characters are written as code points, not
-- as [:space:] or [:cntrl:], whose meaning depends on the locale of the database; and no case-insensitive match (~*),
-- for the same reason. The rule of `safeHref` of the web UI (`NOT_IN_ADDRESS` of ui/src/app/markdown.ts) for http
-- and https: keep the two lists the same.
create function collab.url_ok(p_url text) returns boolean
language sql immutable as $$
    select p_url is not null and length(p_url) <= 2000
           and p_url ~ '^[hH][tT][tT][pP][sS]?://[^/?#@]+([/?#].*)?$'
           and p_url !~ '[ \u0001-\u001f\u007f-\u00a0\u1680\u180e\u2000-\u200f\u2028-\u202f\u205f-\u206f\u3000\ufeff]'
$$;

-- A label a link may hold: 1 to 200 characters once trimmed, and no control character (U+0001-U+001F, U+007F-U+009F)
-- nor invisible format character (U+180E, U+200B-U+200F, U+2028-U+202E, U+2060-U+206F, U+FEFF). Spaces, also the
-- no-break ones, are fine. Code points, not [:cntrl:], as for collab.url_ok. The same list as `NOT_IN_LABEL` of
-- ui/src/app/ci-files.ts and `_LABEL` of src/cairn/collab/api.py.
create function collab.label_ok(p_label text) returns boolean
language sql immutable as $$
    select p_label is not null and length(btrim(p_label)) between 1 and 200
           and p_label !~ '[\u0001-\u001f\u007f-\u009f\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]'
$$;

create table note (
    id                    uuid primary key default uuidv7(),
    ci_id                 uuid not null,  -- a cmdb.ci_info; no foreign key across modules, checked by note_0_rules
    body                  text check (length(body) between 1 and 20000),
    author                text not null,
    author_subject        text,
    change_set_id         bigint not null,  -- a cmdb.change_set_info; no foreign key across modules (ADR 0003)
    created_at            timestamptz not null default now(),
    removed_at            timestamptz,
    removed_by            text,
    removed_change_set_id bigint,
    constraint note_removed check ((removed_at is null) = (body is not null)
                                   and (removed_at is null) = (removed_by is null)
                                   and (removed_at is null) = (removed_change_set_id is null))
);
comment on table note is
    'Notes on an item (ADR 0067): a case log in Markdown, append only. A removed note keeps who and when, not its text';
comment on column note.author is 'The actor of the change set that added it (the preferred username when signed in)';
comment on column note.author_subject is
    'The Keycloak subject of the author; null with sign-in off. The author may remove the note';
comment on column note.body is 'The text, in Markdown; null once the note is removed (the text is erased)';
create index note_ci on note (ci_id, created_at desc, id desc);

create table link (
    id            uuid primary key default uuidv7(),
    ci_id         uuid not null,  -- a cmdb.ci_info; no foreign key across modules, checked by link_0_rules
    label         text not null check (collab.label_ok(label)),
    url           text not null check (collab.url_ok(url)),
    created_by    text not null,
    created_at    timestamptz not null default now(),
    updated_by    text not null,
    updated_at    timestamptz not null default now(),
    change_set_id bigint not null,  -- of the last write; a cmdb.change_set_info
    row_version   int not null default 1
);
comment on table link is 'Web links on an item (ADR 0067): a label and an http or https address';
create index link_ci on link (ci_id);

create table history (
    id            bigint generated always as identity primary key,
    kind          text not null check (kind in ('link')),
    ref           text not null,
    ci_id         uuid not null,
    op            text not null check (op in ('insert', 'update', 'delete')),
    snapshot      jsonb not null,
    actor         text not null,
    at            timestamptz not null default now(),
    change_set_id bigint not null  -- a cmdb.change_set_info; no foreign key across modules (ADR 0003)
);
comment on table history is
    'Versions of the links (later of files and tickets) of the module collab: who changed what and when';
create index history_ci on history (ci_id, id desc);
create index history_ref on history (kind, ref, id desc);

-- 3. Who calls -------------------------------------------------------------------------------------------------------

-- May the caller manage every note (remove any)? An administrator, or a caller without roles (sign-in off, a trusted
-- caller).
create function collab.may_manage() returns boolean
language sql stable as $$
    select rights.current_roles() is null or 'admin' = any (rights.current_roles())
$$;

-- May the caller add a note to an item of organization p_org? The item must also be visible and live
-- (cmdb.check_ci_addition). Yes without a scope check (rights.scope_all: an administrator, sign-in off, the check off),
-- with write access to the organization, or with a grant of any level that covers it (rights.covered_orgs). Not for
-- an organization seen only because it is shared: every unit reads its notes.
create function collab.may_note(p_org uuid) returns boolean
language sql stable as $$
    select rights.scope_all() or rights.may_write_org(p_org) or p_org = any (rights.covered_orgs())
$$;

-- The actor and the subject of the change set of this transaction (CMD01 without one).
create function collab.change_actor(out actor text, out subject text, out change_set_id bigint)
language sql stable as $$
    select i.actor, i.actor_subject, i.id from cmdb.change_set_info i where i.id = cmdb.current_change_set()
$$;

-- 4. Rules -----------------------------------------------------------------------------------------------------------

-- A note: the author and the bookkeeping come from the change set, never from the input; the caller may add a note to
-- the item (collab.may_note). A note never changes, but for its removal: by the author (the same subject) or an
-- administrator, also on a deleted item. A note is never deleted.
create function collab.trg_note_rules() returns trigger
language plpgsql as $$
declare
    who record := collab.change_actor();
    v_org uuid;
begin
    if tg_op = 'DELETE' then
        raise exception 'a note is never deleted: remove it, and its text is erased' using errcode = 'CMD01';
    end if;
    if tg_op = 'INSERT' then
        v_org := cmdb.check_ci_addition(new.ci_id, false);
        if not collab.may_note(v_org) then
            raise exception 'to add a note, you need a grant on the organization of this item' using errcode = 'CMD03';
        end if;
        if new.body is null or btrim(new.body) = '' then
            raise exception 'the note is empty' using errcode = 'CMD01';
        end if;
        if length(new.body) > 20000 then
            raise exception 'a note holds at most 20,000 characters' using errcode = 'CMD01';
        end if;
        new.author := who.actor;
        new.author_subject := who.subject;
        new.change_set_id := who.change_set_id;
        new.created_at := now();
        new.removed_at := null;
        new.removed_by := null;
        new.removed_change_set_id := null;
        return new;
    end if;
    if old.removed_at is not null then
        raise exception 'this note was removed already' using errcode = 'CMD01';
    end if;
    if new.body is not null or new.removed_at is null
       or (new.id, new.ci_id, new.author, new.author_subject, new.change_set_id, new.created_at)
          is distinct from (old.id, old.ci_id, old.author, old.author_subject, old.change_set_id, old.created_at) then
        raise exception 'a note never changes: remove it and add a new one' using errcode = 'CMD01';
    end if;
    if not collab.may_manage() and (old.author_subject is null or old.author_subject is distinct from who.subject) then
        raise exception 'only the author of a note or an administrator removes it' using errcode = 'CMD03';
    end if;
    new.removed_at := now();
    new.removed_by := who.actor;
    new.removed_change_set_id := who.change_set_id;
    return new;
end $$;

create trigger note_0_rules before insert or update or delete on note
    for each row execute function collab.trg_note_rules();

-- A link: the caller may change the item (cmdb.check_ci_addition with p_write: class right `update`, write access to
-- its organization), on add, change and delete. The address and the label are checked here with a plain message
-- (CMD01), before the check constraints. A link never moves to another item. The bookkeeping comes from the change
-- set.
create function collab.trg_link_rules() returns trigger
language plpgsql as $$
declare
    who record := collab.change_actor();
begin
    perform cmdb.check_ci_addition(case when tg_op = 'DELETE' then old.ci_id else new.ci_id end, true);
    if tg_op = 'DELETE' then
        return old;
    end if;
    if not collab.url_ok(new.url) then
        raise exception 'the address must start with http:// or https://, name a host without a user name, hold no '
                        'space or invisible character and have at most 2,000 characters' using errcode = 'CMD01';
    end if;
    if not collab.label_ok(new.label) then
        raise exception 'the label holds 1 to 200 characters, on one line, and no invisible character'
            using errcode = 'CMD01';
    end if;
    if tg_op = 'INSERT' then
        new.created_by := who.actor;
        new.created_at := now();
        new.row_version := 1;
    else
        if (new.id, new.ci_id, new.created_by, new.created_at) is distinct from
           (old.id, old.ci_id, old.created_by, old.created_at) then
            raise exception 'a link never moves to another item: remove it and add a new one' using errcode = 'CMD01';
        end if;
        new.row_version := old.row_version + 1;
    end if;
    new.updated_by := who.actor;
    new.updated_at := now();
    new.change_set_id := who.change_set_id;
    return new;
end $$;

create trigger link_0_rules before insert or update or delete on link
    for each row execute function collab.trg_link_rules();

-- A version of a link, each write. Written as the caller (no SECURITY DEFINER): the insert policy of `history` lets a
-- scoped caller write versions only from inside a trigger, in the change set of this transaction.
create function collab.trg_link_history() returns trigger
language plpgsql as $$
declare
    r collab.link;
begin
    if tg_op = 'DELETE' then
        r := old;
    else
        r := new;
    end if;
    insert into collab.history (kind, ref, ci_id, op, snapshot, actor, change_set_id)
    select 'link', r.id::text, r.ci_id, lower(tg_op),
           jsonb_build_object('label', r.label, 'url', r.url, 'row_version', r.row_version),
           w.actor, w.change_set_id
    from collab.change_actor() w;
    return null;
end $$;

create trigger link_history after insert or update or delete on link
    for each row execute function collab.trg_link_history();

-- 5. Policies and grants ---------------------------------------------------------------------------------------------

-- A row is visible, and may be written, when its item is visible to the caller: the policy of cmdb.ci decides through
-- the published view cmdb.ci_info (security_invoker).
alter table note enable row level security;
create policy note_scoped on note to cairn_scoped
    using (exists (select 1 from cmdb.ci_info c where c.id = note.ci_id));

alter table link enable row level security;
create policy link_scoped on link to cairn_scoped
    using (exists (select 1 from cmdb.ci_info c where c.id = link.ci_id));

alter table history enable row level security;
create policy history_read on history for select to cairn_scoped
    using (exists (select 1 from cmdb.ci_info c where c.id = history.ci_id));
-- A version only from inside a trigger (trg_link_history), in the change set of this transaction: a plain
-- `insert into collab.history` of a scoped caller is refused (as reporting.history).
create policy history_add on history for insert to cairn_scoped
    with check (pg_trigger_depth() > 0
                and change_set_id = (select cmdb.current_change_set())
                and exists (select 1 from cmdb.ci_info c where c.id = history.ci_id));

grant select, insert, update on note to cairn_scoped;
grant select, insert, update, delete on link to cairn_scoped;
grant select, insert on history to cairn_scoped;

-- 6. What the API calls ----------------------------------------------------------------------------------------------

-- One note as the API gives it, for the caller p_me (the subject; null with sign-in off). A removed note has no text.
create function collab.note_json(n collab.note, p_me text) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'id', n.id, 'ci_id', n.ci_id, 'body', n.body, 'author', n.author, 'created_at', n.created_at,
        'removed', n.removed_at is not null, 'removed_at', n.removed_at, 'removed_by', n.removed_by,
        'mine', coalesce(n.author_subject = p_me, false),
        'may_remove', n.removed_at is null
                      and (collab.may_manage() or coalesce(n.author_subject = p_me, false)))
$$;

-- A page of the notes of item p_ci, newest first, with the total and whether the caller may add one now. Null when
-- the caller may not read the item (the API answers 404, as for an id that does not exist).
create function collab.notes_json(p_ci uuid, p_me text, p_limit int, p_offset int) returns jsonb
language sql stable as $$
    with item as (
        select i.org_id, i.deleted_at from cmdb.ci_info i where i.id = p_ci),
    page as (
        select n from collab.note n where n.ci_id = p_ci
        order by n.created_at desc, n.id desc limit p_limit offset p_offset)
    select jsonb_build_object(
        'total', (select count(*) from collab.note n where n.ci_id = p_ci),
        'limit', p_limit, 'offset', p_offset,
        'may_add', it.deleted_at is null and collab.may_note(it.org_id),
        'items', coalesce((select jsonb_agg(collab.note_json(p.n, p_me) order by (p.n).created_at desc, (p.n).id desc)
                           from page p), '[]'::jsonb))
    from item it
$$;

-- Add a note to item p_ci. Null when the caller may not read the item; the trigger checks the rights and the text.
create function collab.add_note(p_ci uuid, p_body text, p_me text) returns jsonb
language plpgsql as $$
declare
    n collab.note;
begin
    if not exists (select 1 from cmdb.ci_info i where i.id = p_ci) then
        return null;
    end if;
    insert into collab.note (ci_id, body, author, change_set_id) values (p_ci, p_body, '', 0) returning * into n;
    return collab.note_json(n, p_me);
end $$;

-- Remove note p_id: its text is erased, who and when stay. Null when the caller may not read it (its item); CMD03
-- when they are not its author or an administrator; CMD01 when it was removed already.
create function collab.remove_note(p_id uuid, p_me text) returns jsonb
language plpgsql as $$
declare
    n collab.note;
begin
    update collab.note set body = null, removed_at = now(), removed_by = '', removed_change_set_id = 0
    where id = p_id
    returning * into n;
    if n.id is null then
        return null;
    end if;
    return collab.note_json(n, p_me);
end $$;

-- One link as the API gives it.
create function collab.link_json(l collab.link) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'id', l.id, 'ci_id', l.ci_id, 'label', l.label, 'url', l.url, 'created_by', l.created_by,
        'created_at', l.created_at, 'updated_by', l.updated_by, 'updated_at', l.updated_at,
        'row_version', l.row_version)
$$;

-- The links of item p_ci, by label. Null when the caller may not read the item.
create function collab.links_json(p_ci uuid) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'ci_id', p_ci,
        'items', coalesce((select jsonb_agg(collab.link_json(l) order by lower(l.label), l.id)
                           from collab.link l where l.ci_id = p_ci), '[]'::jsonb))
    where exists (select 1 from cmdb.ci_info i where i.id = p_ci)
$$;

-- Add a link to item p_ci. Null when the caller may not read the item; the trigger checks the rights, the address
-- and the label.
create function collab.add_link(p_ci uuid, p_label text, p_url text) returns jsonb
language plpgsql as $$
declare
    l collab.link;
begin
    if not exists (select 1 from cmdb.ci_info i where i.id = p_ci) then
        return null;
    end if;
    insert into collab.link (ci_id, label, url, created_by, updated_by, change_set_id)
    values (p_ci, p_label, p_url, '', '', 0) returning * into l;
    return collab.link_json(l);
end $$;

-- Change link p_id: p_changes holds the keys to change (label, url). Null when the caller may not read it;
-- `{"stale": true}` when p_row_version is given and the link changed since.
create function collab.update_link(p_id uuid, p_changes jsonb, p_row_version int) returns jsonb
language plpgsql as $$
declare
    l collab.link;
begin
    select * into l from collab.link where id = p_id for update;
    if l.id is null then
        return null;
    end if;
    if p_row_version is not null and p_row_version <> l.row_version then
        return jsonb_build_object('stale', true);
    end if;
    update collab.link k
    set label = case when p_changes ? 'label' then p_changes ->> 'label' else k.label end,
        url = case when p_changes ? 'url' then p_changes ->> 'url' else k.url end
    where k.id = p_id
    returning * into l;
    return collab.link_json(l);
end $$;

-- Delete link p_id (its versions stay in collab.history). Null when the caller may not read it.
create function collab.delete_link(p_id uuid) returns boolean
language plpgsql as $$
begin
    delete from collab.link where id = p_id;
    if not found then
        return null;
    end if;
    return true;
end $$;

-- The notes (not removed) and the links of the items p_ids, for the delete preview (cmdb.delete_effects_json,
-- migration 0068). They stay with a deleted item and show again after a restore. As the caller.
create function collab.ci_delete_effects(p_ids uuid[]) returns jsonb
language sql stable set search_path = collab, public as $$
    select jsonb_build_array(
        jsonb_build_object(
            'code', 'notes', 'label', 'Notes',
            'count', (select count(*) from note n where n.ci_id = any (p_ids) and n.removed_at is null)),
        jsonb_build_object(
            'code', 'links', 'label', 'Web links',
            'count', (select count(*) from link l where l.ci_id = any (p_ids))))
$$;
