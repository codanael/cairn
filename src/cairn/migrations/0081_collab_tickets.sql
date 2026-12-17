-- Phase 7, step 3: links from an item to tickets of an outside tool (roadmap 7.4, section 2.3 of the phase 7 design,
-- ADR 0067 and ADR 0069).
--
-- - `collab.ticket_system`: a ticket tool (Jira, GLPI, ServiceNow): a code, a name, a URL template with `{ref}` once,
--   after the host, an optional pattern of its references, "the default" (at most one) and on or off. Administrators
--   only; everyone reads them (no data of an organization). No tool is seeded (question 14 of the design).
-- - `collab.ci_ticket`: a link from an item to one ticket: the tool, the reference (1 to 100 characters, checked
--   against the pattern of the tool) and an optional label. One link per item, tool and reference.
-- - `collab.ticket_url(template, ref)`: the address of a ticket, built here, with the reference percent-encoded, so
--   that the web UI, later the emails and the webhooks show the same link. Cairn never calls the ticket tool.
--
-- Rights: a ticket link follows the web links (ADR 0067; the owner's answer of 2026-12-12: files and links stay with
-- writers): who may change the item adds and removes it (cmdb.check_ci_addition with p_write). Read-only roles get 403
-- from the API. The tools: an administrator, or a caller without roles (sign-in off), through collab.may_manage (CMD03
-- otherwise). Tenancy: a ticket link belongs to its item, as the links of migration 0079 (the policy asks that the item
-- is visible, through cmdb.ci_info). A tool belongs to no organization. No SECURITY DEFINER function.
--
-- History in collab.history: kind `ticket` (add, removal; with the item) and kind `ticket_system` (add, change,
-- removal; no item: `ci_id` is null, readable by every caller, written only by who manages the tools).
--
-- A pattern is a PostgreSQL regular expression that must match the whole reference (it is wrapped as `^(?:...)$`).
-- To keep a bad pattern from costing much: at most 200 characters, no back reference (`\1` to `\9`: the one feature
-- of the engine that can take exponential time), checked to compile when it is saved; a reference has at most 100
-- characters.
--
-- Undo: `drop table collab.ci_ticket, collab.ticket_system;` drop the functions of this file; `delete from
-- collab.history where kind in ('ticket', 'ticket_system')`; set history.ci_id back to not null, the check of
-- history.kind back to ('link', 'attachment') and the policies of history back to those of migration 0079; create
-- collab.ci_delete_effects of migration 0080 again. Every ticket link and tool is lost; nothing else refers to them.

set local search_path = collab, public;

-- 1. Rules on templates, references and patterns ---------------------------------------------------------------------

-- A reference may hold: 1 to 100 characters, no space around it, no control character nor invisible format character
-- (the list of collab.label_ok, migration 0079). The same list as `_REF` of src/cairn/collab/tickets.py.
create function collab.ticket_ref_ok(p_ref text) returns boolean
language sql immutable as $$
    select p_ref is not null and length(p_ref) between 1 and 100 and p_ref = btrim(p_ref)
           and p_ref !~ '[\u0001-\u001f\u007f-\u009f\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]'
$$;

-- A URL template: http or https, `{ref}` exactly once and after the host (not in the host, nor in its port), no other
-- brace, no `javascript:` anywhere, and once `{ref}` is replaced, an address that collab.url_ok takes (a host with no
-- user name, no space nor invisible character, at most 2,000 characters).
create function collab.ticket_template_ok(p_template text) returns boolean
language sql immutable as $$
    select p_template is not null
           and p_template ~ '^[hH][tT][tT][pP][sS]?://[^/?#@{}]+[/?#]'
           and length(p_template) - length(replace(p_template, '{ref}', '')) = 5
           and replace(p_template, '{ref}', '') !~ '[{}]'
           and position('javascript:' in lower(p_template)) = 0
           and collab.url_ok(replace(p_template, '{ref}', 'x'))
$$;

-- A pattern of references: 1 to 200 characters, no control character, no back reference. Whether it compiles is
-- checked by the trigger of ticket_system (an immutable function may not catch the error).
create function collab.ref_pattern_ok(p_pattern text) returns boolean
language sql immutable as $$
    select p_pattern is not null and length(p_pattern) between 1 and 200
           and p_pattern !~ '[\u0001-\u001f\u007f-\u009f]'
           and p_pattern !~ '\\[1-9]'
$$;

-- The text p percent-encoded, as in RFC 3986: every byte of its UTF-8 form but the letters A-Z and a-z, the digits and
-- `-._~` becomes `%XX` (capitals). So `/`, `?`, `#`, `&` and spaces in a reference stay inside it. The same rule as
-- `encodeRef` of ui/src/app/ticket-links.ts.
create function collab.percent_encode(p text) returns text
language sql immutable strict as $$
    select coalesce(string_agg(
        case when ascii(t.c) between 48 and 57 or ascii(t.c) between 65 and 90 or ascii(t.c) between 97 and 122
                  or t.c in ('-', '.', '_', '~') then t.c
             else upper(regexp_replace(encode(convert_to(t.c, 'UTF8'), 'hex'), '(..)', '%\1', 'g')) end,
        '' order by t.i), '')
    from regexp_split_to_table(p, '') with ordinality as t(c, i)
$$;

-- The address of ticket p_ref in a tool of template p_template.
create function collab.ticket_url(p_template text, p_ref text) returns text
language sql immutable strict as $$
    select replace(p_template, '{ref}', collab.percent_encode(p_ref))
$$;

-- 2. Tables ----------------------------------------------------------------------------------------------------------

create table ticket_system (
    id            uuid primary key default uuidv7(),
    code          text not null unique check (code ~ '^[a-z][a-z0-9-]{0,39}$'),
    name          text not null check (collab.label_ok(name)),
    url_template  text not null check (collab.ticket_template_ok(url_template)),
    ref_pattern   text check (ref_pattern is null or collab.ref_pattern_ok(ref_pattern)),
    is_default    boolean not null default false,
    active        boolean not null default true,
    created_by    text not null,
    created_at    timestamptz not null default now(),
    updated_by    text not null,
    updated_at    timestamptz not null default now(),
    change_set_id bigint not null,  -- of the last write; a cmdb.change_set_info
    row_version   int not null default 1
);
comment on table ticket_system is
    'Ticket tools (roadmap 7.4): a URL template with {ref}, an optional pattern of references, the default one. '
    'Administrators only. Cairn builds links to their tickets and never calls them';
comment on column ticket_system.ref_pattern is
    'A regular expression that a reference must match as a whole (wrapped as ^(?:...)$); null: any reference';
comment on column ticket_system.is_default is
    'The tool of the ticket of a change (cmdb.change_set.ticket_ref): the history of an item links to it';
create unique index ticket_system_one_default on ticket_system ((true)) where is_default;

create table ci_ticket (
    id            uuid primary key default uuidv7(),
    ci_id         uuid not null,  -- a cmdb.ci_info; no foreign key across modules, checked by ci_ticket_0_rules
    system_id     uuid not null references ticket_system (id),
    ref           text not null check (collab.ticket_ref_ok(ref)),
    label         text check (label is null or collab.label_ok(label)),
    created_by    text not null,
    created_at    timestamptz not null default now(),
    change_set_id bigint not null,  -- a cmdb.change_set_info; no foreign key across modules (ADR 0003)
    constraint ci_ticket_once unique (ci_id, system_id, ref)
);
comment on table ci_ticket is
    'Links from an item to tickets of a ticket tool (roadmap 7.4). The address comes from collab.ticket_url';
create index ci_ticket_ref on ci_ticket (system_id, ref);

alter table history drop constraint history_kind_check;
alter table history add constraint history_kind_check
    check (kind in ('link', 'attachment', 'ticket', 'ticket_system'));
alter table history alter column ci_id drop not null;
alter table history add constraint history_item check ((kind = 'ticket_system') = (ci_id is null));

-- 3. Rules -----------------------------------------------------------------------------------------------------------

-- A ticket tool: only who manages the tools (CMD03). The template, the pattern (it must compile) and the name are
-- checked here with a plain message (CMD01). The code never changes. A tool with ticket links is not deleted: turn it
-- off. The bookkeeping comes from the change set.
create function collab.trg_ticket_system_rules() returns trigger
language plpgsql as $$
declare
    who record := collab.change_actor();
begin
    if not collab.may_manage() then
        raise exception 'only an administrator changes the ticket tools' using errcode = 'CMD03';
    end if;
    if tg_op = 'DELETE' then
        if exists (select 1 from collab.ci_ticket t where t.system_id = old.id) then
            raise exception 'this ticket tool has ticket links on items: turn it off instead' using errcode = 'CMD01';
        end if;
        return old;
    end if;
    if new.code is null or new.code !~ '^[a-z][a-z0-9-]{0,39}$' then
        raise exception 'the code holds 1 to 40 small letters, digits or -, and starts with a letter'
            using errcode = 'CMD01';
    end if;
    if not collab.label_ok(new.name) then
        raise exception 'the name holds 1 to 200 characters, on one line, and no invisible character'
            using errcode = 'CMD01';
    end if;
    if not collab.ticket_template_ok(new.url_template) then
        raise exception 'the address must start with http:// or https://, hold {ref} once after the host, and hold no '
                        'space or invisible character' using errcode = 'CMD01';
    end if;
    if new.ref_pattern is not null then
        if not collab.ref_pattern_ok(new.ref_pattern) then
            raise exception 'the pattern holds 1 to 200 characters and no back reference (\1 to \9)'
                using errcode = 'CMD01';
        end if;
        -- The pattern alone must compile too: with unbalanced parentheses, such as `OPS-[0-9]+)|(.*`, it would
        -- escape the wrapper ^(?:...)$ and match any reference.
        begin
            perform '' ~ new.ref_pattern;
            perform '' ~ ('^(?:' || new.ref_pattern || ')$');
        exception when invalid_regular_expression then
            raise exception 'the pattern is not a valid regular expression' using errcode = 'CMD01';
        end;
    end if;
    if tg_op = 'INSERT' then
        new.created_by := who.actor;
        new.created_at := now();
        new.row_version := 1;
    else
        if (new.id, new.code, new.created_by, new.created_at) is distinct from
           (old.id, old.code, old.created_by, old.created_at) then
            raise exception 'the code of a ticket tool never changes' using errcode = 'CMD01';
        end if;
        new.row_version := old.row_version + 1;
    end if;
    new.updated_by := who.actor;
    new.updated_at := now();
    new.change_set_id := who.change_set_id;
    return new;
end $$;

create trigger ticket_system_0_rules before insert or update or delete on ticket_system
    for each row execute function collab.trg_ticket_system_rules();

-- A ticket link: the caller may change the item (cmdb.check_ci_addition with p_write), on add and on removal. The tool
-- must be on, and the reference must match its pattern. A ticket link never changes: remove it and add another. The
-- bookkeeping comes from the change set.
create function collab.trg_ci_ticket_rules() returns trigger
language plpgsql as $$
declare
    who record := collab.change_actor();
    s collab.ticket_system;
begin
    if tg_op = 'UPDATE' then
        raise exception 'a ticket link never changes: remove it and add another' using errcode = 'CMD01';
    end if;
    perform cmdb.check_ci_addition(case when tg_op = 'DELETE' then old.ci_id else new.ci_id end, true);
    if tg_op = 'DELETE' then
        return old;
    end if;
    select * into s from collab.ticket_system where id = new.system_id;
    if s.id is null or not s.active then
        raise exception 'unknown ticket tool, or one that is turned off' using errcode = 'CMD01';
    end if;
    if not collab.ticket_ref_ok(new.ref) then
        raise exception 'the reference holds 1 to 100 characters, no space around it and no invisible character'
            using errcode = 'CMD01';
    end if;
    if s.ref_pattern is not null and new.ref !~ ('^(?:' || s.ref_pattern || ')$') then
        raise exception 'the reference does not have the form of the references of %', s.name using errcode = 'CMD01';
    end if;
    if new.label is not null and not collab.label_ok(new.label) then
        raise exception 'the label holds 1 to 200 characters, on one line, and no invisible character'
            using errcode = 'CMD01';
    end if;
    new.created_by := who.actor;
    new.created_at := now();
    new.change_set_id := who.change_set_id;
    return new;
end $$;

create trigger ci_ticket_0_rules before insert or update or delete on ci_ticket
    for each row execute function collab.trg_ci_ticket_rules();

-- A version of a ticket link (add, removal) or of a tool (add, change, removal), as the caller, through the insert
-- policy of `history`.
create function collab.trg_ci_ticket_history() returns trigger
language plpgsql as $$
declare
    r collab.ci_ticket;
begin
    if tg_op = 'DELETE' then
        r := old;
    else
        r := new;
    end if;
    insert into collab.history (kind, ref, ci_id, op, snapshot, actor, change_set_id)
    select 'ticket', r.id::text, r.ci_id, lower(tg_op),
           jsonb_build_object('system', s.code, 'ref', r.ref, 'label', r.label),
           w.actor, w.change_set_id
    from collab.change_actor() w left join collab.ticket_system s on s.id = r.system_id;
    return null;
end $$;

create trigger ci_ticket_history after insert or delete on ci_ticket
    for each row execute function collab.trg_ci_ticket_history();

create function collab.trg_ticket_system_history() returns trigger
language plpgsql as $$
declare
    r collab.ticket_system;
begin
    if tg_op = 'DELETE' then
        r := old;
    else
        r := new;
    end if;
    insert into collab.history (kind, ref, ci_id, op, snapshot, actor, change_set_id)
    select 'ticket_system', r.code, null, lower(tg_op),
           jsonb_build_object('name', r.name, 'url_template', r.url_template, 'ref_pattern', r.ref_pattern,
                              'is_default', r.is_default, 'active', r.active, 'row_version', r.row_version),
           w.actor, w.change_set_id
    from collab.change_actor() w;
    return null;
end $$;

create trigger ticket_system_history after insert or update or delete on ticket_system
    for each row execute function collab.trg_ticket_system_history();

-- 4. Policies and grants ---------------------------------------------------------------------------------------------

-- Every caller reads the tools (they hold no data of an organization); only who manages them writes (the trigger
-- says so first, with CMD03).
alter table ticket_system enable row level security;
create policy ticket_system_read on ticket_system for select to cairn_scoped using (true);
create policy ticket_system_add on ticket_system for insert to cairn_scoped with check (collab.may_manage());
create policy ticket_system_change on ticket_system for update to cairn_scoped
    using (collab.may_manage()) with check (collab.may_manage());
create policy ticket_system_remove on ticket_system for delete to cairn_scoped using (collab.may_manage());

-- A ticket link is visible, and may be written, when its item is visible to the caller (cmdb.ci_info).
alter table ci_ticket enable row level security;
create policy ci_ticket_scoped on ci_ticket to cairn_scoped
    using (exists (select 1 from cmdb.ci_info c where c.id = ci_ticket.ci_id));

-- Replaces the policies of history of migration 0079: a version of a tool has no item; every caller reads it, and
-- only who manages the tools writes it (from inside a trigger, in the change set of this transaction).
drop policy history_read on history;
create policy history_read on history for select to cairn_scoped
    using (case when history.ci_id is null then history.kind = 'ticket_system'
                else exists (select 1 from cmdb.ci_info c where c.id = history.ci_id) end);
drop policy history_add on history;
create policy history_add on history for insert to cairn_scoped
    with check (pg_trigger_depth() > 0
                and change_set_id = (select cmdb.current_change_set())
                and case when history.ci_id is null then history.kind = 'ticket_system' and collab.may_manage()
                         else exists (select 1 from cmdb.ci_info c where c.id = history.ci_id) end);

grant select, insert, update, delete on ticket_system to cairn_scoped;
grant select, insert, delete on ci_ticket to cairn_scoped;

-- 5. What the API calls ----------------------------------------------------------------------------------------------

-- One tool as the API gives it.
create function collab.ticket_system_json(s collab.ticket_system) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'code', s.code, 'name', s.name, 'url_template', s.url_template, 'ref_pattern', s.ref_pattern,
        'is_default', s.is_default, 'active', s.active, 'created_by', s.created_by, 'created_at', s.created_at,
        'updated_by', s.updated_by, 'updated_at', s.updated_at, 'row_version', s.row_version)
$$;

-- Every tool, by name, with the code of the default one and whether the caller may manage them.
create function collab.ticket_systems_json() returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'items', coalesce((select jsonb_agg(collab.ticket_system_json(s) order by lower(s.name), s.code)
                           from collab.ticket_system s), '[]'::jsonb),
        'default_code', (select s.code from collab.ticket_system s where s.is_default),
        'may_manage', collab.may_manage())
$$;

-- Add a tool. p holds code, name, url_template, ref_pattern, is_default, active. A new default one takes the place of
-- the one before. The trigger checks the rights and the values.
create function collab.add_ticket_system(p jsonb) returns jsonb
language plpgsql as $$
declare
    s collab.ticket_system;
begin
    if coalesce((p ->> 'is_default')::boolean, false) then
        update collab.ticket_system set is_default = false where is_default;
    end if;
    insert into collab.ticket_system (code, name, url_template, ref_pattern, is_default, active, created_by,
                                      updated_by, change_set_id)
    values (p ->> 'code', p ->> 'name', p ->> 'url_template', p ->> 'ref_pattern',
            coalesce((p ->> 'is_default')::boolean, false), coalesce((p ->> 'active')::boolean, true), '', '', 0)
    returning * into s;
    return collab.ticket_system_json(s);
end $$;

-- Change tool p_code: p_changes holds the keys to change (name, url_template, ref_pattern, is_default, active; a null
-- ref_pattern takes the pattern away). Null when there is no such tool; `{"stale": true}` when p_row_version is given
-- and the tool changed since.
create function collab.update_ticket_system(p_code text, p_changes jsonb, p_row_version int) returns jsonb
language plpgsql as $$
declare
    s collab.ticket_system;
begin
    select * into s from collab.ticket_system where code = p_code for update;
    if s.id is null then
        return null;
    end if;
    if p_row_version is not null and p_row_version <> s.row_version then
        return jsonb_build_object('stale', true);
    end if;
    if coalesce((p_changes ->> 'is_default')::boolean, false) and not s.is_default then
        update collab.ticket_system set is_default = false where is_default;
    end if;
    update collab.ticket_system t
    set name = case when p_changes ? 'name' then p_changes ->> 'name' else t.name end,
        url_template = case when p_changes ? 'url_template' then p_changes ->> 'url_template' else t.url_template end,
        ref_pattern = case when p_changes ? 'ref_pattern' then p_changes ->> 'ref_pattern' else t.ref_pattern end,
        is_default = case when p_changes ? 'is_default' then (p_changes ->> 'is_default')::boolean
                          else t.is_default end,
        active = case when p_changes ? 'active' then (p_changes ->> 'active')::boolean else t.active end
    where t.id = s.id
    returning * into s;
    return collab.ticket_system_json(s);
end $$;

-- Delete tool p_code. Null when there is no such tool; CMD01 when it has ticket links.
create function collab.delete_ticket_system(p_code text) returns boolean
language plpgsql as $$
begin
    delete from collab.ticket_system where code = p_code;
    if not found then
        return null;
    end if;
    return true;
end $$;

-- One ticket link as the API gives it, with the address of the ticket.
create function collab.ci_ticket_json(t collab.ci_ticket, s collab.ticket_system) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'id', t.id, 'ci_id', t.ci_id, 'system', s.code, 'system_name', s.name, 'ref', t.ref, 'label', t.label,
        'url', collab.ticket_url(s.url_template, t.ref), 'created_by', t.created_by, 'created_at', t.created_at)
$$;

-- The ticket links of item p_ci, by tool and reference. Null when the caller may not read the item.
create function collab.ci_tickets_json(p_ci uuid) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'ci_id', p_ci,
        'items', coalesce((select jsonb_agg(collab.ci_ticket_json(t, s) order by lower(s.name), t.ref, t.id)
                           from collab.ci_ticket t join collab.ticket_system s on s.id = t.system_id
                           where t.ci_id = p_ci), '[]'::jsonb))
    where exists (select 1 from cmdb.ci_info i where i.id = p_ci)
$$;

-- Add a link from item p_ci to ticket p_ref of tool p_system (a code). Null when the caller may not read the item;
-- CMD01 for an unknown tool; the trigger checks the rights, the tool and the reference.
create function collab.add_ci_ticket(p_ci uuid, p_system text, p_ref text, p_label text) returns jsonb
language plpgsql as $$
declare
    s collab.ticket_system;
    t collab.ci_ticket;
begin
    if not exists (select 1 from cmdb.ci_info i where i.id = p_ci) then
        return null;
    end if;
    select * into s from collab.ticket_system where code = p_system;
    if s.id is null then
        raise exception 'unknown ticket tool, or one that is turned off' using errcode = 'CMD01';
    end if;
    insert into collab.ci_ticket (ci_id, system_id, ref, label, created_by, change_set_id)
    values (p_ci, s.id, p_ref, p_label, '', 0) returning * into t;
    return collab.ci_ticket_json(t, s);
end $$;

-- Remove ticket link p_id (its versions stay in collab.history). Null when the caller may not read it.
create function collab.delete_ci_ticket(p_id uuid) returns boolean
language plpgsql as $$
begin
    delete from collab.ci_ticket where id = p_id;
    if not found then
        return null;
    end if;
    return true;
end $$;

-- The items linked to ticket p_ref of tool p_system that the caller reads (the policy of ci_ticket asks cmdb.ci_info,
-- as the caller), by name. Null when there is no such tool. Through the index ci_ticket_ref.
create function collab.ticket_items_json(p_system text, p_ref text) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'system', s.code, 'system_name', s.name, 'ref', p_ref, 'url', collab.ticket_url(s.url_template, p_ref),
        'items', coalesce((select jsonb_agg(jsonb_build_object(
                               'ticket_id', t.id, 'ci_id', i.id, 'name', i.name, 'class', i.class,
                               'class_label', i.class_label, 'deleted', i.deleted_at is not null, 'label', t.label,
                               'created_by', t.created_by, 'created_at', t.created_at)
                               order by lower(i.name), i.id)
                           from collab.ci_ticket t join cmdb.ci_info i on i.id = t.ci_id
                           where t.system_id = s.id and t.ref = p_ref), '[]'::jsonb))
    from collab.ticket_system s
    where s.code = p_system
$$;

-- For each reference of p_refs, in the same order: the address of its ticket in the default tool, or null when no
-- tool is the default, the default tool is turned off, the reference is not a valid one (null, more than 100
-- characters, a space around it, an invisible character) or does not match the pattern of the tool. For the ticket of
-- a change (cmdb.change_set.ticket_ref) in the history of an item: the pattern runs here, never in the browser. It reads
-- only the tools: nothing about items.
create function collab.change_ticket_urls_json(p_refs text[]) returns jsonb
language sql stable as $$
    select coalesce(jsonb_agg(
               case when s.id is null or not collab.ticket_ref_ok(r.ref) then null
                    when s.ref_pattern is not null and r.ref !~ ('^(?:' || s.ref_pattern || ')$') then null
                    else to_jsonb(collab.ticket_url(s.url_template, r.ref)) end
               order by r.i), '[]'::jsonb)
    from unnest(p_refs) with ordinality as r(ref, i)
    left join collab.ticket_system s on s.is_default and s.active
$$;

-- Replaces collab.ci_delete_effects of migration 0080: the ticket links count too. They stay with a deleted item and
-- show again after a restore.
create or replace function collab.ci_delete_effects(p_ids uuid[]) returns jsonb
language sql stable set search_path = collab, public as $$
    select jsonb_build_array(
        jsonb_build_object(
            'code', 'notes', 'label', 'Notes',
            'count', (select count(*) from note n where n.ci_id = any (p_ids) and n.removed_at is null)),
        jsonb_build_object(
            'code', 'links', 'label', 'Web links',
            'count', (select count(*) from link l where l.ci_id = any (p_ids))),
        jsonb_build_object(
            'code', 'files', 'label', 'Files',
            'count', (select count(*) from attachment a where a.ci_id = any (p_ids) and a.removed_at is null)),
        jsonb_build_object(
            'code', 'tickets', 'label', 'Ticket links',
            'count', (select count(*) from ci_ticket t where t.ci_id = any (p_ids))))
$$;
