-- Phase 7, step 2: files on an item (roadmap 7.1, section 2.2 of the phase 7 design, ADR 0067 and ADR 0068).
--
-- - `collab.attachment`: one file of an item: its name, size, SHA-256, type (from our own check of its first bytes,
--   never from the client), scan state, who added it and when. Removing a file is a soft delete: who and when stay.
-- - `collab.attachment_blob`: the bytes of the file, in a table of its own, so a list never reads them. `storage
--   external`: no compression attempt (most files are compressed already), and a slice is read without the rest.
-- - The daily job `collab.purge` (schedule `collab_purge`) deletes the bytes of a file removed more than 30 days ago;
--   the row stays, as history.
--
-- Limits, checked by the API and again here: 10 MiB per file (10,485,760 bytes; CAIRN_ATTACHMENT_MAX_BYTES may only
-- lower it), 50 files per item (removed ones do not count). An executable (MZ, ELF, Mach-O, `#!`) is refused here too.
--
-- Rights (ADR 0067, owner's answer of 2026-12-12: files stay with writers): who may change the item adds and removes
-- its files (cmdb.check_ci_addition with p_write: class right `update`, write access to its organization, a live
-- item). Same tenancy as the notes and links: the policy asks that the item is visible to the caller (cmdb.ci_info).
-- The bytes follow their file. No SECURITY DEFINER function. Each add and each removal writes a version in
-- collab.history (kind `attachment`), as the caller.
--
-- Undo: `delete from jobs.job_schedule where name = 'collab_purge'; drop table collab.attachment_blob,
-- collab.attachment;` drop the functions of this file; `delete from collab.history where kind = 'attachment'`, set
-- the check of history.kind back to ('link'); create collab.ci_delete_effects of migration 0079 again. Every file is
-- lost; nothing else refers to them.

set local search_path = collab, public;

-- 1. Rules on names and bytes ----------------------------------------------------------------------------------------

-- The largest file the database takes: 10 MiB.
create function collab.attachment_max_bytes() returns bigint
language sql immutable as $$ select 10485760::bigint $$;

-- The most files (not removed) of one item.
create function collab.attachment_max_files() returns int
language sql immutable as $$ select 50 $$;

-- A file name: 1 to 255 characters, not only spaces, not `.` or `..`, no path (`/`, `\`), no control character
-- (U+0001-U+001F, U+007F-U+009F) and no invisible format character (zero-width ones, bidi marks such as U+202E that
-- make `gnp.exe` look like `exe.png`, U+FEFF). Code points, as collab.label_ok (migration 0079). The same list as
-- `_FILE_NAME` of src/cairn/collab/api.py and `fileNameProblem` of ui/src/app/ci-files.ts.
create function collab.file_name_ok(p_name text) returns boolean
language sql immutable as $$
    select p_name is not null and length(p_name) between 1 and 255 and btrim(p_name) <> ''
           and p_name not in ('.', '..')
           and p_name !~ '[/\\\u0001-\u001f\u007f-\u009f\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]'
$$;

-- Does a file start like a program? Windows (`MZ`), ELF, Mach-O (32 and 64 bits, both byte orders, and the fat
-- format, which Java classes share), or a script (`#!`). The same list as src/cairn/collab/sniff.py.
create function collab.is_executable(p_data bytea) returns boolean
language sql immutable as $$
    select substring(p_data from 1 for 2) in ('\x4d5a'::bytea, '\x2321'::bytea)
           or substring(p_data from 1 for 4) in ('\x7f454c46'::bytea, '\xfeedface'::bytea, '\xfeedfacf'::bytea,
                                                 '\xcefaedfe'::bytea, '\xcffaedfe'::bytea, '\xcafebabe'::bytea)
$$;

-- 2. Tables ----------------------------------------------------------------------------------------------------------

create table attachment (
    id                    uuid primary key default uuidv7(),
    ci_id                 uuid not null,  -- a cmdb.ci_info; no foreign key across modules, checked by attachment_0_rules
    file_name             text not null check (collab.file_name_ok(file_name)),
    size_bytes            bigint not null check (size_bytes between 1 and collab.attachment_max_bytes()),
    sha256                text not null check (sha256 ~ '^[0-9a-f]{64}$'),
    media_type            text not null check (media_type in ('application/pdf', 'image/png', 'image/jpeg', 'image/gif',
                                                              'application/zip', 'text/plain',
                                                              'application/octet-stream')),
    scan_state            text not null check (scan_state in ('clean', 'not_scanned')),
    created_by            text not null,
    created_at            timestamptz not null default now(),
    change_set_id         bigint not null,  -- a cmdb.change_set_info; no foreign key across modules (ADR 0003)
    removed_at            timestamptz,
    removed_by            text,
    removed_change_set_id bigint,
    constraint attachment_removed check ((removed_at is null) = (removed_by is null)
                                         and (removed_at is null) = (removed_change_set_id is null))
);
comment on table attachment is
    'Files of an item (ADR 0068): name, size, SHA-256, type from our own check, scan state. The bytes are in '
    'attachment_blob. A removed file keeps who and when; its bytes are purged 30 days later';
comment on column attachment.media_type is
    'The type found from the first bytes (src/cairn/collab/sniff.py), never the one the client sent';
comment on column attachment.scan_state is
    'clean: the virus scan found nothing; not_scanned: no scanner is set (CAIRN_CLAMD_ADDRESS)';
create index attachment_ci on attachment (ci_id, created_at desc, id desc);
create index attachment_removed_at on attachment (removed_at) where removed_at is not null;

create table attachment_blob (
    attachment_id uuid primary key references attachment (id),
    data          bytea not null
);
alter table attachment_blob alter column data set storage external;
comment on table attachment_blob is
    'The bytes of a file of collab.attachment, apart so that lists never read them. Deleted by the job collab.purge '
    '30 days after the file is removed';

alter table history drop constraint history_kind_check;
alter table history add constraint history_kind_check check (kind in ('link', 'attachment'));

-- 3. Rules -----------------------------------------------------------------------------------------------------------

-- A file: the caller may change the item (cmdb.check_ci_addition with p_write), on add and on removal. At most
-- collab.attachment_max_files() files that are not removed per item: the adds of one item take turns (an advisory
-- lock until the end of the transaction), so two at the same time cannot pass the limit. The bookkeeping comes from
-- the change set. A file never changes, but for its removal; it is never deleted.
create function collab.trg_attachment_rules() returns trigger
language plpgsql as $$
declare
    who record := collab.change_actor();
begin
    if tg_op = 'DELETE' then
        raise exception 'a file is never deleted: remove it' using errcode = 'CMD01';
    end if;
    if tg_op = 'INSERT' then
        perform cmdb.check_ci_addition(new.ci_id, true);
        if not collab.file_name_ok(new.file_name) then
            raise exception 'the file name holds 1 to 255 characters, no / or \ and no invisible character'
                using errcode = 'CMD01';
        end if;
        if new.size_bytes is null or new.size_bytes < 1 then
            raise exception 'the file is empty' using errcode = 'CMD01';
        end if;
        if new.size_bytes > collab.attachment_max_bytes() then
            raise exception 'a file holds at most 10 MiB' using errcode = 'CMD01';
        end if;
        perform pg_advisory_xact_lock(hashtextextended('collab.attachment:' || new.ci_id::text, 0));
        if (select count(*) from collab.attachment a where a.ci_id = new.ci_id and a.removed_at is null)
           >= collab.attachment_max_files() then
            raise exception 'an item holds at most 50 files: remove one first' using errcode = 'CMD01';
        end if;
        new.created_by := who.actor;
        new.created_at := now();
        new.change_set_id := who.change_set_id;
        new.removed_at := null;
        new.removed_by := null;
        new.removed_change_set_id := null;
        return new;
    end if;
    perform cmdb.check_ci_addition(old.ci_id, true);
    if old.removed_at is not null then
        raise exception 'this file was removed already' using errcode = 'CMD01';
    end if;
    if new.removed_at is null
       or (new.id, new.ci_id, new.file_name, new.size_bytes, new.sha256, new.media_type, new.scan_state,
           new.created_by, new.created_at, new.change_set_id)
          is distinct from (old.id, old.ci_id, old.file_name, old.size_bytes, old.sha256, old.media_type,
                            old.scan_state, old.created_by, old.created_at, old.change_set_id) then
        raise exception 'a file never changes: remove it and add a new one' using errcode = 'CMD01';
    end if;
    new.removed_at := now();
    new.removed_by := who.actor;
    new.removed_change_set_id := who.change_set_id;
    return new;
end $$;

create trigger attachment_0_rules before insert or update or delete on attachment
    for each row execute function collab.trg_attachment_rules();

-- The bytes of a file: added once, with the file, in the change set that added it, and only when they are what the
-- row says (size and SHA-256), not a program. Never changed. Deleted only by the job collab.purge (the owner of the
-- tables; cairn_scoped has no delete right).
create function collab.trg_attachment_blob_rules() returns trigger
language plpgsql as $$
declare
    a collab.attachment;
begin
    if tg_op = 'UPDATE' then
        raise exception 'the bytes of a file never change: remove it and add a new one' using errcode = 'CMD01';
    end if;
    select * into a from collab.attachment where id = new.attachment_id;
    if a.id is null or a.removed_at is not null or a.change_set_id is distinct from cmdb.current_change_set() then
        raise exception 'the bytes of a file are added with the file only' using errcode = 'CMD01';
    end if;
    if octet_length(new.data) <> a.size_bytes or encode(sha256(new.data), 'hex') <> a.sha256 then
        raise exception 'the file changed on the way: send it again' using errcode = 'CMD01';
    end if;
    if collab.is_executable(new.data) then
        raise exception 'programs and scripts are refused' using errcode = 'CMD01';
    end if;
    return new;
end $$;

create trigger attachment_blob_0_rules before insert or update on attachment_blob
    for each row execute function collab.trg_attachment_blob_rules();

-- A version of a file at its add (op `insert`) and its removal (op `delete`), as the caller, through the insert
-- policy of `history` (migration 0079). No bytes.
create function collab.trg_attachment_history() returns trigger
language plpgsql as $$
begin
    insert into collab.history (kind, ref, ci_id, op, snapshot, actor, change_set_id)
    select 'attachment', new.id::text, new.ci_id, case when tg_op = 'INSERT' then 'insert' else 'delete' end,
           jsonb_build_object('file_name', new.file_name, 'size_bytes', new.size_bytes, 'sha256', new.sha256,
                              'media_type', new.media_type, 'scan_state', new.scan_state),
           w.actor, w.change_set_id
    from collab.change_actor() w;
    return null;
end $$;

create trigger attachment_history after insert or update on attachment
    for each row execute function collab.trg_attachment_history();

-- 4. Policies and grants ---------------------------------------------------------------------------------------------

-- A file is visible, and may be written, when its item is visible to the caller (cmdb.ci_info, security_invoker); its
-- bytes when the file is (the policy of attachment applies inside, as the caller).
alter table attachment enable row level security;
create policy attachment_scoped on attachment to cairn_scoped
    using (exists (select 1 from cmdb.ci_info c where c.id = attachment.ci_id));

alter table attachment_blob enable row level security;
create policy attachment_blob_scoped on attachment_blob to cairn_scoped
    using (exists (select 1 from collab.attachment a where a.id = attachment_blob.attachment_id));

grant select, insert, update on attachment to cairn_scoped;
grant select, insert on attachment_blob to cairn_scoped;

-- 5. What the API calls ----------------------------------------------------------------------------------------------

-- One file as the API gives it (no bytes).
create function collab.attachment_json(a collab.attachment) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'id', a.id, 'ci_id', a.ci_id, 'file_name', a.file_name, 'size_bytes', a.size_bytes, 'sha256', a.sha256,
        'media_type', a.media_type, 'scan_state', a.scan_state, 'created_by', a.created_by,
        'created_at', a.created_at)
$$;

-- The files of item p_ci that are not removed, newest first, with the limit of the item. Null when the caller may not
-- read the item. Reads no bytes.
create function collab.attachments_json(p_ci uuid) returns jsonb
language sql stable as $$
    select jsonb_build_object(
        'ci_id', p_ci,
        'max_files', collab.attachment_max_files(),
        'items', coalesce((select jsonb_agg(collab.attachment_json(a) order by a.created_at desc, a.id desc)
                           from collab.attachment a where a.ci_id = p_ci and a.removed_at is null), '[]'::jsonb))
    where exists (select 1 from cmdb.ci_info i where i.id = p_ci)
$$;

-- Add a file to item p_ci: the row, then its bytes, in one statement. Null when the caller may not read the item; the
-- triggers check the rights, the name, the limits, the size and the SHA-256 against the bytes, and refuse a program.
create function collab.add_attachment(p_ci uuid, p_name text, p_media_type text, p_scan_state text, p_sha256 text,
                                      p_data bytea) returns jsonb
language plpgsql as $$
declare
    a collab.attachment;
begin
    if not exists (select 1 from cmdb.ci_info i where i.id = p_ci) then
        return null;
    end if;
    insert into collab.attachment (ci_id, file_name, size_bytes, sha256, media_type, scan_state, created_by,
                                   change_set_id)
    values (p_ci, p_name, octet_length(p_data), p_sha256, p_media_type, p_scan_state, '', 0)
    returning * into a;
    insert into collab.attachment_blob (attachment_id, data) values (a.id, p_data);
    return collab.attachment_json(a);
end $$;

-- The file p_id with its bytes, for a download: one row (meta, data), none when the caller may not read it, when it
-- is removed or when its bytes are purged.
create function collab.attachment_content(p_id uuid) returns table (meta jsonb, data bytea)
language sql stable as $$
    select collab.attachment_json(a), b.data
    from collab.attachment a join collab.attachment_blob b on b.attachment_id = a.id
    where a.id = p_id and a.removed_at is null
$$;

-- Remove file p_id: who and when stay, the bytes are purged 30 days later. Null when the caller may not read it or it
-- was removed already; CMD03 when the caller may not change its item.
create function collab.remove_attachment(p_id uuid) returns jsonb
language plpgsql as $$
declare
    a collab.attachment;
begin
    update collab.attachment set removed_at = now(), removed_by = '', removed_change_set_id = 0
    where id = p_id and removed_at is null
    returning * into a;
    if a.id is null then
        return null;
    end if;
    return collab.attachment_json(a);
end $$;

-- The job collab.purge: delete the bytes of the files removed more than p_days days ago (the rows stay, as history).
-- Run by the worker, as the owner of the tables.
create function collab.purge(p_days int) returns jsonb
language sql as $$
    with gone as (
        delete from collab.attachment_blob b
        using collab.attachment a
        where a.id = b.attachment_id and a.removed_at < now() - make_interval(days => p_days)
        returning 1)
    select jsonb_build_object('purged', count(*)) from gone
$$;

-- Replaces collab.ci_delete_effects of migration 0079: the files that are not removed count too. They stay with a
-- deleted item and show again after a restore.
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
            'count', (select count(*) from attachment a where a.ci_id = any (p_ids) and a.removed_at is null)))
$$;

-- 6. The daily purge -------------------------------------------------------------------------------------------------

insert into jobs.job_schedule (name, kind, description, payload, cron, updated_by)
values ('collab_purge', 'collab.purge', 'Delete the bytes of files removed more than 30 days ago', '{"days": 30}',
        '45 3 * * *', 'migration 0080');
