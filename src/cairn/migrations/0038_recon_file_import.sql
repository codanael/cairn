-- Reconciliation, step 7: the mapped CSV import on the engine (roadmap 4.4, part 1, ADR 0033), in the schema `recon`.
--
-- A CSV file becomes a run of a source of the kind `file`:
-- 1. Upload (`upload_file`): the rows of the file are staged as records of a new run (state `open`, mode `review`),
--    with the header. The payload of a record is the cells by column name; its key is a column the person chose, or
--    the line. The run gets a mapping of its own (`run_mapping`): the mapping saved on the source for the type `row`,
--    else one proposed from the header (columns named as in the old CSV format: `class`, `name`, `lifecycle`,
--    `organization`, `identifier:<kind>`, attribute codes).
-- 2. Map (`set_run_mapping`): the person changes the mapping of the run (and an administrator may save it on the
--    source for the next file).
-- 3. Plan (`plan_file_run`): the records move to source_record (as `complete_run` does) and the job `recon.run` is
--    added. Mode `review`: the run stops at `planned`, with its plan, and waits for the person.
-- 4. Apply (`approve_run` with `p_atomic`): all or nothing (`atomic`, at most 20,000 records: every batch in one
--    transaction, `apply_atomic`; any refusal rolls everything back, and the refused records say why) or in batches
--    (as a sync: refused records are reported, the others are applied).
--
-- Two kinds of file sources:
-- - The import by hand (`manual-import`, seeded): for corrections by people, the same meaning as the old CSV import.
--   Each file is its own run (`run.own_records`: the key of a record holds the run, and runs of different people do
--   not wait for each other). The run writes as the person who sent the file (their roles and subject), with change
--   sets of origin `csv` and the person as the actor; its claims are claims of `manual` (edits by hand) with the person
--   as the actor. It has no owner organization: a new item without an organization gets the only write grant of the
--   person, or the default organization for a person who may write everywhere; with several grants the row must name
--   one (as the CSV import); an organization a row names is the owner of the item,
--   also of an item that exists. Its runs and records are read by the person who sent the file (and by callers who
--   are not scoped). After the run, its records say nothing more (dropped_run): they never count as a source that
--   still sees an item, and they leave the review queue.
-- - Named file sources an administrator adds (`finance-assets`): a real source, with its priority, missing policy and
--   owner rules; one run at a time. An administrator, or an importer with write access to the source's organization,
--   sends a file; the run writes as that person, with the actor `source:<code>` (origin `sync`).
-- A file matches its items as the CSV import does, after the identification rules: a record that no rule matched
-- takes the live item of its class with its name (`match_file`). The class right `import` is checked too.
--
-- The old CSV endpoints (`cmdb.import_cis`, `cmdb.import_relationships`) are not changed.
--
-- Replaces (each from its latest definition): recon.trg_source_rules and recon.run_json of migrations 0032 and 0035;
-- recon.prepare_run, recon.start_apply, recon.apply_items and recon.check_silent_sources of migration 0037;
-- recon.approve_run and recon.cancel_run of migration 0035.
--
-- No function here is SECURITY DEFINER: everything runs as the caller (the run as the person who sent the file).
--
-- Undo: delete the runs, records and claims of the source `manual-import` and the source; drop the functions
-- upload_file, set_run_mapping, plan_file_run, file_run_json, propose_mapping, check_uploader, check_file_run,
-- my_upload, match_file, apply_atomic, approve_run(bigint, boolean), trg_run_rules and trg_run_closed with their
-- triggers, and the table run_mapping; create the replaced functions again from the migrations named above; put back
-- the policies run_scoped, source_record_scoped, run_record_scoped, run_item_scoped and run_seen_scoped, the index
-- run_one_working and the check source_check1 of migrations 0032, 0033 and 0035; drop the columns own_records,
-- decimal_comma, header and key_column of recon.run.

set local search_path = recon, public;

-- 1. Runs of files ---------------------------------------------------------------------------------------------------

alter table run add column own_records boolean not null default false;
alter table run add column decimal_comma boolean not null default false;
alter table run add column header text[];
alter table run add column key_column text;
comment on column run.own_records is
    'An import by hand: the records are the run''s own (their key holds the run); it does not block other runs';
comment on column run.decimal_comma is 'A file separated by `;` or tab: `12,5` is a decimal number';
comment on column run.header is 'The columns of the file, in order; null for a run that is not a file';
comment on column run.key_column is 'The column of the file that gives the key of each record; null: the line';
comment on column run.atomic is 'All or nothing: every batch in one transaction (a file of at most 20,000 records)';

-- Runs of the import by hand do not wait for each other: each holds its own records.
drop index run_one_working;
create unique index run_one_working on run (source_id)
    where state in ('open', 'loaded', 'matching', 'planned', 'applying', 'held') and not own_records;

-- The import by hand has no owner organization: each person imports into the organizations they may write.
alter table source drop constraint source_check1;
alter table source add constraint source_check1 check (kind = 'manual' or code = 'manual-import' or org_id is not null);

-- Replaces recon.trg_source_rules of migration 0032: the import by hand (`manual-import`) has no owner organization,
-- and none can be given to it. Otherwise the same.
-- Only administrators change sources; the code and the kind never change; the owner organization must be active, and
-- it does not change while a run of the source is open or loaded (its runs and records follow the source's
-- organization). A real change gets the next row_version.
create or replace function trg_source_rules()
returns trigger language plpgsql set search_path = recon, public as $$
begin
    perform check_admin();
    if tg_op = 'UPDATE' then
        if new.code <> old.code then
            raise exception 'the code of a source cannot change' using errcode = 'CMD01';
        end if;
        if new.kind <> old.kind then
            raise exception 'the kind of a source cannot change' using errcode = 'CMD01';
        end if;
        if row_diff(to_jsonb(old), to_jsonb(new)) = '{}' then
            return new;
        end if;
        new.row_version := old.row_version + 1;
        new.updated_at := now();
    end if;
    new.priority := coalesce(new.priority, case new.kind when 'manual' then 0 when 'file' then 50 else 100 end);
    if new.kind = 'manual' then
        if tg_op = 'INSERT' then
            raise exception 'there is only one source of edits by hand' using errcode = 'CMD01';
        end if;
    elsif new.code = 'manual-import' then
        if new.org_id is not null then
            raise exception 'the import by hand has no owner organization: each person imports into the '
                            'organizations they may write' using errcode = 'CMD01';
        end if;
    elsif new.org_id is null then
        raise exception 'a source needs an owner organization' using errcode = 'CMD01';
    elsif (tg_op = 'INSERT' or new.org_id is distinct from old.org_id)
          and not exists (select 1 from party.organization_info o where o.id = new.org_id and o.active) then
        raise exception 'the owner organization of a source must be an active organization' using errcode = 'CMD01';
    end if;
    if tg_op = 'UPDATE' and new.org_id is distinct from old.org_id
       and exists (select 1 from run r
                   where r.source_id = new.id
                     and r.state in ('open', 'loaded', 'matching', 'planned', 'applying', 'held')) then
        raise exception 'the owner organization of a source does not change while a run of it is open or loaded'
            using errcode = 'CMD01';
    end if;
    return new;
end $$;

-- The import by hand: corrections by people, from a CSV file (its claims are claims of `manual`). Its first run needs
-- no administrator: each run waits for the person who sent the file. It never finds missing records.
insert into source (code, label, kind, roles, first_run_approved, stop_missing_pct, stop_min_records_pct)
values ('manual-import', 'Import by hand', 'file', '{importer}', true, null, null);

-- A run of the import by hand holds its own records, and only such a run does: it comes from a file.
create function trg_run_rules()
returns trigger language plpgsql set search_path = recon, public as $$
begin
    if (select s.code from source s where s.id = new.source_id) = 'manual-import' then
        if not new.own_records then
            raise exception 'the import by hand takes CSV files only (POST /sources/manual-import/files)'
                using errcode = 'CMD01';
        end if;
    elsif new.own_records then
        raise exception 'only the import by hand holds the records of each run apart' using errcode = 'CMD01';
    end if;
    return new;
end $$;
create trigger run_0_rules before insert on run
    for each row execute function trg_run_rules();

-- When a run of the import by hand ends (done, failed or cancelled), its records say nothing more: their key holds the
-- run, so no later run sends them. They are dropped (dropped_run): they never count as a source that still sees an
-- item (the missing step of other sources), and those that waited for a person leave the review queue (`gone`).
create function trg_run_closed()
returns trigger language plpgsql set search_path = recon, public as $$
begin
    update source_record set
        dropped_run = new.id,
        status = case when status in ('new', 'ambiguous', 'conflict', 'unmatched', 'suppressed') then 'gone'
                      else status end
    where source_id = new.source_id and last_seen_run = new.id and dropped_run is null;
    return null;
end $$;
create trigger run_9_closed after update of state on run
    for each row when (new.own_records and new.state in ('done', 'failed', 'cancelled') and old.state <> new.state)
    execute function trg_run_closed();

-- 2. The mapping of a run -------------------------------------------------------------------------------------------

-- The mapping of one run (a file): the same rows as source_mapping. The person who sent the file sets it; the run
-- uses it instead of the mapping of its source.
create table run_mapping (
    run_id        bigint not null references run,
    record_type   text not null check (record_type ~ '^[a-z][a-z0-9_]{0,62}$'),
    class_code    text check (class_code ~ '^[a-z][a-z0-9_]*$'),
    target        text not null
                  check (target ~ ('^(identity|class|name|lifecycle|organization|attr:[a-z][a-z0-9_]*'
                                   '|identifier:[a-z][a-z0-9_]*)$')),
    from_field    text check (from_field ~ '^[^.]+(\.[^.]+)*$' and length(from_field) <= 200),
    transform     text not null default 'none' check (transform in ('none', 'trim', 'lower', 'upper', 'map', 'const')),
    transform_arg jsonb,
    may_create    boolean not null default false,
    version       bigint not null,
    primary key (run_id, record_type, target),
    check (target = 'identity' or (transform = 'const') = (from_field is null)),
    check (target <> 'identity' or (from_field is null and transform = 'none' and transform_arg is null
                                    and class_code is null)),
    check (transform <> 'const' or transform_arg is not null),
    check (transform <> 'map' or jsonb_typeof(transform_arg) = 'object'),
    check (not may_create or target in ('name', 'identity'))
);
comment on table run_mapping is 'The mapping of one run (a file, ADR 0033); without rows the run uses its source''s';
comment on column run_mapping.version is 'The save that wrote the rows (mapping_version_seq): records are mapped again';

-- What a mapping of a run names must exist (as trg_mapping_rules of migration 0033; the person who sent the file sets
-- it, so no check of the administrator role here: set_run_mapping checks who may).
create function trg_run_mapping_rules()
returns trigger language plpgsql set search_path = recon, public as $$
declare
    v_kind text := split_part(new.target, ':', 1);
    v_code text := split_part(new.target, ':', 2);
begin
    if new.class_code is not null and not exists (select 1 from cmdb.ci_class k where k.code = new.class_code) then
        raise exception 'unknown class "%"', new.class_code using errcode = 'CMD01';
    end if;
    if v_kind = 'attr' and not exists (
        select 1 from cmdb.class_attr_effective a
        where a.code = v_code and (new.class_code is null or a.class_code = new.class_code)) then
        raise exception 'unknown attribute "%"%', v_code,
            case when new.class_code is not null then format(' for class %s', new.class_code) else '' end
            using errcode = 'CMD01';
    end if;
    if v_kind = 'identifier' and not exists (select 1 from cmdb.identifier_kind k where k.code = v_code) then
        raise exception 'unknown identifier kind "%"', v_code using errcode = 'CMD01';
    end if;
    if new.transform = 'map' and exists (select 1 from jsonb_each(new.transform_arg) e
                                         where jsonb_typeof(e.value) in ('object', 'array')) then
        raise exception 'a value table maps values to plain values (text, number, true or false)' using errcode = 'CMD01';
    end if;
    return new;
end $$;
create trigger run_mapping_0_rules before insert or update on run_mapping
    for each row execute function trg_run_mapping_rules();

-- 3. Who sends files, who reads their runs --------------------------------------------------------------------------

-- Is run p_run a run of the import by hand that the caller sent? Its runs, records and work rows are theirs to read.
create function my_upload(p_run bigint)
returns boolean language sql stable set search_path = recon, public as $$
    select exists (select 1 from run r
                   where r.id = p_run and r.own_records and r.run_as_subject = rights.caller_subject())
$$;

-- The Keycloak subject of the caller of this transaction, from its change set; null with sign-in off.
create function change_subject()
returns text language sql stable set search_path = recon, public as $$
    select c.actor_subject
    from cmdb.change_set_info c
    where c.id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint
$$;

-- May the caller send a file to source s? Callers without roles (sign-in off) and administrators may. The import by
-- hand: a caller with a role that may write (each row is then checked: the right to import, create or change its
-- class, and the write scope). A named file source: an importer with write access to the source's organization. CMD03
-- otherwise.
create function check_uploader(s source)
returns void language plpgsql stable set search_path = recon, public as $$
declare
    roles text[] := rights.current_roles();
begin
    if roles is null or 'admin' = any (roles) then
        return;
    end if;
    if s.code = 'manual-import' then
        if not exists (select 1 from rights.user_role u where u.code = any (roles) and u.can_write) then
            raise exception 'your roles do not allow importing files' using errcode = 'CMD03';
        end if;
        return;
    end if;
    if not 'importer' = any (roles) then
        raise exception 'only an administrator or an importer sends files to this source' using errcode = 'CMD03';
    end if;
    if not rights.may_write_org(s.org_id) then
        raise exception 'you have no write access to the organization of this source' using errcode = 'CMD03';
    end if;
end $$;

-- May the caller map, plan, approve or cancel the run r of a file of source s? A run of the import by hand: the person
-- who sent the file, or an administrator (callers without roles too). A named file source: as any run of it
-- (check_run_manager: an administrator, or an importer with write access to its organization; p_first: only an
-- administrator approves the first run of a source). CMD03 otherwise.
create function check_file_run(r run, s source, p_first boolean)
returns void language plpgsql stable set search_path = recon, public as $$
declare
    roles text[] := rights.current_roles();
begin
    if roles is null or 'admin' = any (roles) then
        return;
    end if;
    if r.own_records then
        if r.run_as_subject is null or r.run_as_subject is distinct from change_subject() then
            raise exception 'only the person who sent the file, or an administrator, can do this' using errcode = 'CMD03';
        end if;
        return;
    end if;
    perform check_run_manager(s, p_first);
end $$;

-- 4. Reading a run ---------------------------------------------------------------------------------------------------

-- Replaces recon.run_json of migration 0035: also whether the run is applied all or nothing, and whether it is a file.
-- Otherwise the same.
-- A run as JSON, as the caller sees it; null when the caller may not read it.
create or replace function run_json(p_id bigint)
returns jsonb language sql stable set search_path = recon, public as $$
    select jsonb_build_object(
        'id', r.id, 'uid', r.uid, 'source', s.code, 'source_label', s.label, 'state', r.state, 'full', r.is_full,
        'record_types', to_jsonb(r.record_types), 'mode', r.mode, 'expected', r.expected, 'received', r.received,
        'counts', r.counts, 'message', r.message, 'started_by', r.started_by, 'started_at', r.started_at,
        'loaded_at', r.loaded_at, 'ended_at', r.ended_at,
        'stop_reason', r.stop_reason, 'approved_by', r.approved_by, 'approved_at', r.approved_at,
        'heartbeat_at', r.heartbeat_at,
        'progress', case when r.batches <> '{}'::jsonb
                         then jsonb_build_object('done', r.applied_batch, 'total', batch_total(r.batches)) end,
        'atomic', r.atomic, 'file', r.header is not null)
    from run r join source s on s.id = r.source_id
    where r.id = p_id
$$;

-- A proposed mapping of a file with the columns p_header (record type `row`): the columns named as in the CSV import
-- map to their field (`class`, `name`, `lifecycle`, `organization`, `identifier:<kind>` of a known kind, the code of an
-- attribute of some class). Other columns are not mapped. The `name` row lets the file create items.
create function propose_mapping(p_header text[])
returns jsonb language sql stable set search_path = recon, public as $$
    select coalesce(jsonb_agg(x.r || jsonb_build_object('record_type', 'row', 'from_field', x.h)
                              order by x.n), '[]')
    from (select u.h, u.n,
                 case when u.h = 'class' then '{"target": "class", "transform": "lower"}'::jsonb
                      when u.h = 'name' then '{"target": "name", "transform": "trim", "may_create": true}'::jsonb
                      when u.h = 'lifecycle' then '{"target": "lifecycle", "transform": "lower"}'::jsonb
                      when u.h = 'organization' then '{"target": "organization", "transform": "trim"}'::jsonb
                      when u.h ~ '^identifier:[a-z][a-z0-9_]*$'
                           and exists (select 1 from cmdb.identifier_kind k where k.code = substr(u.h, 12))
                          then jsonb_build_object('target', u.h, 'transform', 'trim')
                      when u.h ~ '^[a-z][a-z0-9_]*$'
                           and exists (select 1 from cmdb.class_attr_effective a where a.code = u.h)
                          then jsonb_build_object('target', 'attr:' || u.h, 'transform', 'none')
                 end as r
          from unnest(p_header) with ordinality as u(h, n)) x
    where x.r is not null
$$;

-- The mapping rows of run p_run, in a stable order (the API's MappingRow).
create function run_mapping_rows(p_run bigint)
returns jsonb language sql stable set search_path = recon, public as $$
    select coalesce(jsonb_agg(jsonb_build_object(
        'record_type', m.record_type, 'target', m.target, 'from_field', m.from_field, 'transform', m.transform,
        'transform_arg', m.transform_arg, 'class_code', m.class_code, 'may_create', m.may_create)
        order by m.record_type, m.target), '[]')
    from run_mapping m
    where m.run_id = p_run
$$;

-- A run of a file as the caller sees it: the run, the columns of the file, the key column, the first rows (at most 5,
-- in the order of the file) and the mapping of the run. Null when the caller may not read the run, or it is not a
-- file.
create function file_run_json(p_run bigint)
returns jsonb language sql stable set search_path = recon, public as $$
    select jsonb_build_object(
        'run', run_json(r.id), 'header', to_jsonb(r.header), 'key_column', r.key_column,
        'samples', (select coalesce(jsonb_agg(jsonb_build_object('key', x.k, 'cells', x.payload) order by x.o), '[]')
                    from (select y.k, y.payload, y.o
                          from (select g.external_key as k, g.payload,
                                       lpad(regexp_replace(g.external_key, '^[0-9]+:', ''), 12, '0') as o
                                from run_record g where g.run_id = r.id
                                union all
                                select g.external_key, g.payload,
                                       lpad(regexp_replace(g.external_key, '^[0-9]+:', ''), 12, '0')
                                from source_record g
                                where g.source_id = r.source_id and g.last_seen_run = r.id) y
                          order by y.o limit 5) x),
        'rows', run_mapping_rows(r.id))
    from run r
    where r.id = p_run and r.header is not null
$$;

-- 5. Upload, map, plan -----------------------------------------------------------------------------------------------

-- A file sent to source p_code (kind `file`): a new run in mode `review`, state `open`, with the rows of the file
-- staged as records of the type `row` (run_record). p_rows: `[{"line": n, "cells": {"column": "text"}}]`, in the
-- order of the file. The key of a record is the column p_key, else the line; for the import by hand it also holds the
-- run (`<run>:<line>`). The run writes as the caller (their roles, else the source's, and their subject). Its mapping
-- is the one saved on the source for `row`, else one proposed from the header. Returns the run of the file; null for
-- an unknown source.
create function upload_file(p_code text, p_header text[], p_rows jsonb, p_key text, p_full boolean,
                            p_decimal_comma boolean)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    s source;
    by_hand boolean;
    new_id bigint;
    bad text;
begin
    select * into s from source where code = p_code;
    if not found then
        return null;
    end if;
    if s.kind <> 'file' then
        raise exception 'the source % takes no files: only a source of the kind file does', s.label
            using errcode = 'CMD01';
    end if;
    perform check_uploader(s);
    if not s.enabled then
        raise exception 'the source is turned off' using errcode = 'CMD01';
    end if;
    by_hand := s.code = 'manual-import';
    if by_hand and (p_key is not null or p_full) then
        raise exception 'the import by hand has no key column and never holds a full list' using errcode = 'CMD01';
    end if;
    if not by_hand then
        if not exists (select 1 from party.organization_info o where o.id = s.org_id and o.active) then
            raise exception 'the owner organization of the source is inactive' using errcode = 'CMD01';
        end if;
        perform check_not_busy(s.id);
    end if;
    if p_key is not null then
        if not p_key = any (p_header) then
            raise exception 'the key column "%" is not in the file', left(p_key, 100) using errcode = 'CMD01';
        end if;
        select format('line %s has no value in the key column', x ->> 'line') into bad
        from jsonb_array_elements(p_rows) x
        where coalesce(btrim(x -> 'cells' ->> p_key), '') = '' or length(btrim(x -> 'cells' ->> p_key)) > 500
        limit 1;
        if bad is null then
            select format('the key "%s" is on more than one line', left(btrim(x -> 'cells' ->> p_key), 100)) into bad
            from jsonb_array_elements(p_rows) x
            group by btrim(x -> 'cells' ->> p_key) having count(*) > 1
            limit 1;
        end if;
        if bad is not null then
            raise exception '%', bad using errcode = 'CMD01';
        end if;
    end if;
    begin
        insert into run (source_id, is_full, record_types, mode, run_as_subject, run_as_roles, started_by,
                         change_set_id, own_records, decimal_comma, header, key_column, received)
        values (s.id, coalesce(p_full, false), '{row}', 'review', change_subject(),
                coalesce(rights.current_roles(), s.roles), current_actor(),
                nullif(current_setting('cmdb.change_set_id', true), '')::bigint, by_hand,
                coalesce(p_decimal_comma, false), p_header, p_key,
                jsonb_build_object('row', jsonb_array_length(p_rows)))
        returning id into new_id;
    exception when unique_violation then
        -- Another file of the source was sent at the same time and committed first.
        perform check_not_busy(s.id);
        raise exception 'the source has a run in progress: wait for it or cancel it first' using errcode = 'CMD01';
    end;
    insert into run_record (run_id, source_id, record_type, external_key, payload, links, payload_hash)
    select new_id, s.id, 'row',
           case when by_hand then format('%s:%s', new_id, x ->> 'line')
                when p_key is not null then btrim(x -> 'cells' ->> p_key)
                else x ->> 'line' end,
           x -> 'cells', '[]', sha256(convert_to(jsonb_build_array(x -> 'cells', '[]'::jsonb)::text, 'UTF8'))
    from jsonb_array_elements(p_rows) x;
    insert into run_mapping (run_id, record_type, class_code, target, from_field, transform, transform_arg,
                             may_create, version)
    select new_id, x.record_type, x.class_code, x.target, x.from_field, coalesce(x.transform, 'none'),
           x.transform_arg, coalesce(x.may_create, false), nextval('mapping_version_seq')
    from jsonb_to_recordset(case when exists (select 1 from source_mapping m
                                              where m.source_id = s.id and m.record_type = 'row')
                                 then mapping_rows(s.id) else propose_mapping(p_header) end)
         as x(record_type text, target text, from_field text, transform text, transform_arg jsonb, class_code text,
              may_create boolean)
    where x.record_type = 'row';
    return file_run_json(new_id);
end $$;

-- The person who sent a file changes the mapping of its run (`[MappingRow]`, the whole mapping), while the run is open
-- or waits at `planned`: a planned run is planned again (its job is added). With p_save, the mapping is also saved on
-- the source for the next file (administrators only, recon.set_mapping). Returns the run of the file; null when the
-- caller may not read the run, or it is not a file.
create function set_run_mapping(p_run bigint, p_rows jsonb, p_save boolean)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run;
    s source;
    twice text;
    v bigint;
begin
    select * into r from run where id = p_run and header is not null for update;
    if not found then
        return null;
    end if;
    select * into s from source where id = r.source_id;
    perform check_file_run(r, s, false);
    if r.state not in ('open', 'planned') then
        raise exception 'the run is %: its mapping can change only before it is applied', r.state
            using errcode = 'CMD01';
    end if;
    select format('%s of record type %s', x.target, x.record_type) into twice
    from jsonb_to_recordset(p_rows) as x(record_type text, target text)
    group by x.record_type, x.target having count(*) > 1
    limit 1;
    if twice is not null then
        raise exception 'the mapping has the target % twice', twice using errcode = 'CMD01';
    end if;
    select x.record_type into twice
    from jsonb_to_recordset(p_rows) as x(record_type text, class_code text)
    group by x.record_type having count(distinct x.class_code) > 1
    limit 1;
    if twice is not null then
        raise exception 'the mapping of record type % names more than one class', twice using errcode = 'CMD01';
    end if;
    select x.record_type into twice
    from jsonb_to_recordset(p_rows) as x(record_type text, target text)
    group by x.record_type having bool_or(x.target = 'identity') and count(*) > 1
    limit 1;
    if twice is not null then
        raise exception 'the row `identity` of record type % must be its only row', twice using errcode = 'CMD01';
    end if;
    delete from run_mapping where run_id = r.id;
    v := nextval('mapping_version_seq');
    insert into run_mapping (run_id, record_type, class_code, target, from_field, transform, transform_arg,
                             may_create, version)
    select r.id, x.record_type, x.class_code, x.target, x.from_field, coalesce(x.transform, 'none'), x.transform_arg,
           coalesce(x.may_create, false), v
    from jsonb_to_recordset(p_rows) as x(record_type text, target text, from_field text, transform text,
                                          transform_arg jsonb, class_code text, may_create boolean);
    if p_save then
        perform set_mapping(s.code, p_rows, null);
    end if;
    if r.state = 'planned' then
        update run set state = 'loaded', stop_reason = null where id = r.id;
        insert into jobs.job (kind, payload, created_by)
        values ('recon.run', jsonb_build_object('run_id', r.id), current_actor());
    end if;
    return file_run_json(r.id);
end $$;

-- Plan the run of a file (the dry run): its records move from run_record to source_record, as complete_run does (a
-- new payload moves last_changed_run, every record moves last_seen_run), the run is `loaded` and its job is added. The
-- job stops at `planned` (mode `review`): the plan waits for the person. A run already planned (or further) is
-- returned as it is. Returns the run; null when the caller may not read it, or it is not a file.
create function plan_file_run(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run;
    s source;
begin
    select * into r from run where id = p_run and header is not null for update;
    if not found then
        return null;
    end if;
    select * into s from source where id = r.source_id;
    perform check_file_run(r, s, false);
    if r.state in ('loaded', 'matching', 'planned', 'applying', 'done') then
        return run_json(r.id);
    end if;
    if r.state <> 'open' then
        raise exception 'the run is %: it cannot be planned', r.state using errcode = 'CMD01';
    end if;
    insert into source_record as t (source_id, record_type, external_key, payload, links, payload_hash,
                                    first_seen_run, last_seen_run, last_changed_run)
    select g.source_id, g.record_type, g.external_key, g.payload, g.links, g.payload_hash, r.id, r.id, r.id
    from run_record g
    where g.run_id = r.id
    on conflict (source_id, record_type, external_key) do update
    set payload = excluded.payload, links = excluded.links, payload_hash = excluded.payload_hash,
        last_seen_run = excluded.last_seen_run, last_seen_at = now(),
        last_changed_run = case when t.payload_hash = excluded.payload_hash then t.last_changed_run
                                else excluded.last_changed_run end;
    delete from run_record where run_id = r.id;
    update run set state = 'loaded', expected = received, loaded_at = now() where id = r.id;
    -- The job holds the run id only: jobs are read by every role (ADR 0017).
    insert into jobs.job (kind, payload, created_by)
    values ('recon.run', jsonb_build_object('run_id', r.id), current_actor());
    return run_json(r.id);
end $$;

-- 6. Functions of earlier steps, written again in full -------------------------------------------------------------

-- Replaces recon.prepare_run of migration 0037: the mapping of the run (a file) when it has one, else the mapping of
-- its source; decimal numbers with a comma in a file that is not separated by commas; for a file, the right to import
-- the class (as in the CSV import); for the import by hand, a new item without an organization gets the only write
-- grant of the person (the default organization when they may write everywhere, none with several grants), and the
-- organization a row names moves an item that exists (as in the CSV import). Otherwise the same.
-- Step 1 of the job `recon.run`: fill run_item with the records of the run that need work, mapped. A record that did
-- not change, keeps its mapping and is linked to a live item is left out: its item already holds what it says. Taken:
-- a record that is new or changed in this run, whose mapping changed, that is not settled (new, error, unmatched,
-- ambiguous, conflict), that has a new decision of a person, whose item is gone (or hidden from the source), whose
-- last run was never applied (cancelled or failed after it planned the record: its plan is lost), that lost its
-- claims when it was missing (dropped_run), or whose item a person deleted and that waits in the review queue. Then
-- the owner organization of a new item: the first owner rule that fits, else the organization the record names, else
-- the source's own. Safe to run again: the run's items are made again. Runs as the run's source. Returns the state.
create or replace function prepare_run(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    s source;
    n bigint;
    grants uuid[];
    own_org uuid;
begin
    if r.state not in ('loaded', 'matching') then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;
    select * into s from source where id = r.source_id;
    -- An import by hand: a new item without an organization gets the default organization for a person who may write
    -- everywhere, else the only write grant of the person, as in the CSV import (cmdb.import_cis; the import by hand
    -- has no organization of its own). With several grants or none, it gets none: match_file says why.
    if r.own_records then
        if rights.scope_all() then
            own_org := party.default_organization();
        else
            grants := rights.caller_write_grants();
            if cardinality(grants) = 1 then
                own_org := grants[1];
            end if;
        end if;
    end if;
    delete from run_item where run_id = r.id;

    insert into run_item (run_id, record_id, source_id, class_code, class_id, name, lifecycle, attrs, identifiers,
                          org_text, org_id, org_from, may_create, decision, prev_ci_id, mapping_version, messages)
    -- The mapping of the run (a file, migration 0038), else the mapping of the source.
    with maps as (
        select m.record_type, m.target, m.from_field, m.transform, m.transform_arg, m.class_code, m.may_create,
               m.version
        from run_mapping m
        where m.run_id = r.id
        union all
        select m.record_type, m.target, m.from_field, m.transform, m.transform_arg, m.class_code, m.may_create,
               m.version
        from source_mapping m
        where m.source_id = s.id and not exists (select 1 from run_mapping x where x.run_id = r.id)),
    types as (
        select m.record_type, max(m.version) as version, max(m.class_code) as class_code,
               bool_or(m.target = 'identity') as identity, bool_or(m.may_create) as may_create
        from maps m
        group by m.record_type),
    todo as (
        select x.id, x.record_type, x.payload, x.decision, x.ci_id, t.version, t.class_code,
               t.record_type is not null and not t.identity as mapped, coalesce(t.may_create, false) as may_create
        from source_record x
        left join types t on t.record_type = x.record_type
        left join run p on p.id = x.processed_run
        where x.source_id = s.id and x.last_seen_run = r.id
          and (x.last_changed_run = r.id
               or x.mapping_version is distinct from t.version
               or x.status in ('new', 'error', 'unmatched', 'ambiguous', 'conflict')
               or p.state in ('cancelled', 'failed')
               or x.processed_run = r.id
               or x.dropped_run is not null
               or (x.status = 'suppressed' and x.decision is null)
               or (x.decided_at is not null and x.decided_at > coalesce(x.processed_at, '-infinity'))
               or (x.ci_id is not null
                   and not exists (select 1 from cmdb.ci c where c.id = x.ci_id and c.deleted_at is null)))),
    field as (
        select t.id, m.target,
               mapped_value(case when m.from_field is not null
                                 then t.payload #> string_to_array(m.from_field, '.') end,
                            m.transform, m.transform_arg) as v
        from todo t
        join maps m on m.record_type = t.record_type
        where t.mapped),
    by_record as (
        select f.id,
               (array_agg(f.v) filter (where f.target = 'class' and f.v is not null))[1] as class_v,
               (array_agg(f.v) filter (where f.target = 'name' and f.v is not null))[1] as name_v,
               (array_agg(f.v) filter (where f.target = 'lifecycle' and f.v is not null))[1] as lifecycle_v,
               (array_agg(f.v) filter (where f.target = 'organization' and f.v is not null))[1] as org_v,
               coalesce(jsonb_object_agg(substr(f.target, 6), f.v)
                            filter (where f.target like 'attr:%' and f.v is not null), '{}') as attrs,
               coalesce(jsonb_object_agg(substr(f.target, 12), f.v)
                            filter (where f.target like 'identifier:%' and f.v is not null), '{}') as idents
        from field f
        group by f.id),
    -- The fields of each record: from its mapping, or from Cairn's own field names (the identity mapping). It may
    -- create items only when its `name` or `identity` row says so.
    rec as (
        select t.id, t.decision, t.ci_id, t.version, t.may_create,
               nullif(btrim(case when t.mapped then coalesce(b.class_v #>> '{}', t.class_code)
                                 else t.payload ->> 'class' end), '') as class_code,
               nullif(btrim(case when t.mapped then b.name_v #>> '{}' else t.payload ->> 'name' end), '') as name,
               nullif(btrim(case when t.mapped then b.lifecycle_v #>> '{}' else t.payload ->> 'lifecycle' end), '')
                   as lifecycle,
               nullif(btrim(case when t.mapped then b.org_v #>> '{}' else t.payload ->> 'organization' end), '')
                   as org_text,
               case when t.mapped then coalesce(b.attrs, '{}')
                    when jsonb_typeof(t.payload -> 'attrs') = 'object' then jsonb_strip_nulls(t.payload -> 'attrs')
                    else '{}' end as attrs,
               case when t.mapped then coalesce(b.idents, '{}')
                    when jsonb_typeof(t.payload -> 'identifiers') = 'object' then t.payload -> 'identifiers'
                    else '{}' end as idents
        from todo t
        left join by_record b on b.id = t.id)
    select r.id, x.id, s.id, x.class_code, k.id, x.name, x.lifecycle, av.attrs, idf.list, x.org_text,
           case when x.org_text is null then case when r.own_records then own_org else s.org_id end end,
           case when x.org_text is null then 'default' else 'record' end,
           x.may_create, x.decision, x.ci_id, x.version,
           case when x.class_code is null then array['the record has no class']
                when k.id is null then array[format('unknown class "%s"', left(x.class_code, 100))]
                else '{}' end
           || case when x.lifecycle is not null and not exists (select 1 from cmdb.lifecycle_state l
                                                                where l.code = x.lifecycle)
                   then array[format('unknown lifecycle "%s"', left(x.lifecycle, 100))] else '{}' end
           || idf.errors || av.errors
    from rec x
    left join cmdb.ci_class k on k.code = x.class_code
    -- Identifiers: one value or a list of values per kind, normalized as cmdb.ci_identifier does.
    cross join lateral (
        select coalesce(jsonb_agg(jsonb_build_object('kind', e.kind, 'value', e.val,
                                                     'normalized', cmdb.normalize_identifier(ik.normalize, e.val))
                                  order by e.kind, e.val), '[]') as list,
               coalesce(array_agg(format('unknown identifier kind "%s"', left(e.kind, 100)))
                            filter (where ik.code is null), '{}')
               || coalesce(array_agg(format('%s "%s" is not valid', ik.label, left(e.val, 100)))
                               filter (where ik.code is not null
                                         and cmdb.normalize_identifier(ik.normalize, e.val) is null), '{}') as errors
        from (select i.key as kind, btrim(v.val) as val
              from jsonb_each(x.idents) i
              cross join lateral jsonb_array_elements_text(case jsonb_typeof(i.value) when 'array' then i.value
                                                                else jsonb_build_array(i.value) end) v(val)
              where btrim(v.val) <> '') e
        left join cmdb.identifier_kind ik on ik.code = e.kind) idf
    -- Attributes: text turned into the type of the attribute as in the CSV import, then checked as a write would.
    cross join lateral (
        select coalesce(jsonb_object_agg(a.key, coalesce(cv.v, a.value)), '{}') as attrs,
               coalesce(array_agg(format('class %s has no attribute "%s"', k.label, left(a.key, 100)))
                            filter (where k.id is not null and d.code is null), '{}')
               || coalesce(array_agg(format('the value of %s is not valid', d.label))
                               filter (where d.code is not null
                                         and not cmdb.attr_value_ok(d.data_type, d.enum_values, d.ref_class_id,
                                                                    coalesce(cv.v, a.value), d.lookup_list_id)),
                           '{}') as errors
        from jsonb_each(x.attrs) a
        left join cmdb.class_attr_effective d on d.class_id = k.id and d.code = a.key
        cross join lateral (
            select case when jsonb_typeof(a.value) = 'string' and d.data_type in ('int', 'decimal', 'bool', 'json')
                        then cmdb.csv_value(d.data_type, a.value #>> '{}', r.decimal_comma) end as v) cv) av;
    get diagnostics n = row_count;

    -- Owner rules, first that fits by priority: equals and prefix give the organization, org_path a name or a path.
    if exists (select 1 from org_rule where source_id = s.id) then
        with hit as (
            select distinct on (i.record_id) i.record_id, o.match, o.org_id, o.on_existing,
                   nullif(btrim(x.payload #>> string_to_array(o.from_field, '.')), '') as field
            from run_item i
            join source_record x on x.id = i.record_id
            join org_rule o on o.source_id = s.id
             and case o.match
                     when 'equals' then (x.payload #>> string_to_array(o.from_field, '.')) = o.value
                     when 'prefix' then starts_with(x.payload #>> string_to_array(o.from_field, '.'), o.value)
                     else nullif(btrim(x.payload #>> string_to_array(o.from_field, '.')), '') is not null end
            where i.run_id = r.id
            order by i.record_id, o.priority)
        update run_item i set
            org_id = h.org_id,
            org_text = case when h.match = 'org_path' then h.field end,
            org_from = 'rule',
            org_move = h.on_existing = 'move'
        from hit h
        where i.run_id = r.id and i.record_id = h.record_id;
    end if;

    -- A name or a path of an organization, as the `organization` column of the CSV import, among the organizations
    -- the source may read.
    if exists (select 1 from run_item where run_id = r.id and org_text is not null) then
        with recursive tree(id, name, path, shown) as (
            select o.id, o.name, lower(o.name), o.name
            from party.organization_info o
            where o.active
              and (o.parent_id is null
                   or not exists (select 1 from party.organization_info x where x.id = o.parent_id))
            union all
            select o.id, o.name, t.path || '/' || lower(o.name), t.shown || '/' || o.name
            from party.organization_info o join tree t on o.parent_id = t.id where o.active),
        asked as (
            select distinct i.org_text,
                   lower(array_to_string(array(select btrim(p) from unnest(string_to_array(i.org_text, '/')) p),
                                         '/')) as path
            from run_item i where i.run_id = r.id and i.org_text is not null),
        found as (
            select a.org_text,
                   (select array_agg(t.id) from tree t where t.path = a.path) as by_path,
                   (select array_agg(t.id) from tree t where lower(t.name) = lower(a.org_text)) as by_name
            from asked a)
        update run_item i set
            org_id = case when cardinality(f.by_path) = 1 then f.by_path[1]
                          when cardinality(f.by_name) = 1 then f.by_name[1] end,
            messages = i.messages || case
                when cardinality(f.by_path) = 1 or cardinality(f.by_name) = 1 then '{}'::text[]
                when cardinality(f.by_name) > 1 then array[format(
                    'several active organizations are named "%s": give its path from the root', left(i.org_text, 200))]
                else array[format('unknown organization "%s"', left(i.org_text, 200))] end
        from found f
        where i.run_id = r.id and i.org_text = f.org_text;
    end if;

    -- A file: the person needs the right to import the class, as in the CSV import. In an import by hand, the
    -- organization a row names is the owner of the item, also of an item that exists (as in the CSV import).
    if s.kind = 'file' then
        update run_item i set messages = i.messages || format('your roles do not allow importing items of class %s',
                                                              k.label)
        from (select c.id, c.label
              from cmdb.ci_class c
              where c.id in (select x.class_id from run_item x where x.run_id = r.id)
                and not rights.may(c.id, 'import')) k
        where i.run_id = r.id and i.class_id = k.id;
    end if;
    if r.own_records then
        update run_item set org_move = true
        where run_id = r.id and org_from = 'record' and org_id is not null;
    end if;

    -- Temporary row counts for the planner of the next steps; a scoped caller does not own the table: autovacuum
    -- does it later.
    if not rights.read_isolated() then
        analyze run_item;
    end if;
    update run set state = 'matching' where id = r.id and state = 'loaded';
    return jsonb_build_object('run_id', r.id, 'state', 'matching', 'items', n);
end $$;


-- 7. A file names its items by class and name ------------------------------------------------------------------------

-- Step 2c of the job, right after match_run (same transaction), for a run of a file source: a record that no
-- identification rule matched takes the live item of its class with its name (case ignored), among the items the run
-- may read, as the CSV import does. Several items: ambiguous. Two lines of the file on one item: both ambiguous. Runs as
-- the run's caller. For the import by hand, a new item without an owner is an error (several write grants, or none).
-- Safe to run again (match_run starts again from nothing). Returns the state and the count.
create function match_file(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    n bigint := 0;
begin
    if r.state <> 'matching' or not exists (select 1 from source s where s.id = r.source_id and s.kind = 'file') then
        return jsonb_build_object('run_id', r.id, 'state', r.state, 'by_name', 0);
    end if;
    with found as (
        select i.record_id, array_agg(c.id order by c.id) as ids
        from run_item i
        join cmdb.ci c on c.class_id = i.class_id and lower(c.name) = lower(i.name) and c.deleted_at is null
        where i.run_id = r.id and i.status is null and i.name is not null and cardinality(i.messages) = 0
        group by i.record_id)
    update run_item i set
        ci_id = case when cardinality(f.ids) = 1 then f.ids[1] end,
        candidates = f.ids[1:20],
        status = case when cardinality(f.ids) = 1 then 'matched' else 'ambiguous' end,
        matched_by = 'name',
        note = case when cardinality(f.ids) > 1
                    then format('%s items of this class have this name', cardinality(f.ids)) end
    from found f
    where i.run_id = r.id and i.record_id = f.record_id;
    get diagnostics n = row_count;
    with twice as (
        select x.ci_id from run_item x where x.run_id = r.id and x.status = 'matched'
        group by x.ci_id having count(*) > 1)
    update run_item i set ci_id = null, status = 'ambiguous', note = 'another line of the file names the same item'
    where i.run_id = r.id and i.status = 'matched' and i.matched_by = 'name'
      and i.ci_id in (select t.ci_id from twice t);
    -- An import by hand: a new item without an owner (prepare_run gave none) is an error, with the words of the CSV
    -- import: the person has several write grants and must choose, or none.
    if r.own_records then
        update run_item i set messages = i.messages || case
                when cardinality(rights.caller_write_grants()) = 0 then 'you have no write access to any organization'
                else 'you have write access to several organizations: choose the organization of the new item '
                     '(the column organization)' end
        where i.run_id = r.id and i.org_id is null and i.org_text is null and i.may_create
          and (i.status is null or i.status = 'new') and cardinality(i.messages) = 0;
    end if;
    return jsonb_build_object('run_id', r.id, 'state', r.state, 'by_name', n);
end $$;

-- Replaces recon.start_apply of migration 0037: the import by hand is not a source whose records can see an item (its
-- records are dropped when its run ends), so it never makes a run "blind"; a run of the import by hand finds no
-- missing records (the other records of the source are the files of other people, whatever the settings of the
-- source). Otherwise the same.
-- After the plan, in the same transaction (the job calls it right after plan_run):
-- 1. An item a sync deleted, seen again (match_deleted), is an update that restores it: it needs the right `delete`
--    on the class and write access to the item's organization.
-- 2. The records the run no longer sees get a work row with the action `missing` (or `retire`, `delete`): for a full
--    run, the records of its types it did not send; for another run of a source with `stale_after_hours`, the records
--    not seen for that long. A full run counts one more run without the record; when the count reaches the grace (a
--    stale record at once), the row says what the missing step will do (missing_policy). Retire and delete need the
--    rights of the source on the item (class right, write scope), else the row is an error.
-- 3. The counts of the plan, with the missing records.
-- 4. The safety stop, unless a person approved the run: the run waits at `planned` with every reason in
--    stop_reason, and nothing is written.
-- 5. Otherwise the counters of the records move (0 for the records the run sent, the new count for the missing ones)
--    and the run is cut into batches of p_size and becomes `applying`: first the items to write (create, update, or
--    unchanged but the source no longer gives a field it claimed), then the items that only get the claims of the
--    source, then the records whose relationships change or may change, then the missing records whose grace is over,
--    then the items seen again whose last_seen_at is older than a day (and that the source may change). Another run
--    that is applying makes it fail (unique_violation, index run_one_applying): the job tries again later. Runs as the
--    run's source. Returns the state and the batches.
create or replace function start_apply(p_run bigint, p_size int)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    s source;
    size int := greatest(1, least(coalesce(p_size, 1000), 10000));
    w int;
    c int;
    l int;
    m int;
    v int;
    by_action jsonb;
    v_counts jsonb;
    seen bigint;
    live bigint;
    known bigint;
    missing bigint;
    last_good bigint;
    stops text[] := '{}';
    blind boolean;
begin
    if r.state <> 'planned' then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;
    select * into s from source where id = r.source_id;

    -- 1. Items a sync deleted, seen again: restored by the update.
    update run_item i set
        action = case when k.allowed then 'update' else 'error' end,
        status = case when k.allowed then i.status else 'error' end,
        changes = case when k.allowed then coalesce(i.changes, '{}') || '{"deleted": [true, false]}'::jsonb
                       else i.changes end,
        messages = case when k.allowed then i.messages
                        else i.messages || 'the source may not restore this item: it needs the right to delete items '
                                           'of its class and write access to its organization'::text end
    from (select x.record_id,
                 rights.may(c.class_id, 'delete') and (rights.scope_all() or rights.may_write_org(c.org_id)) as allowed
          from run_item x
          join cmdb.ci c on c.id = x.ci_id
          where x.run_id = r.id and x.restore and x.action in ('update', 'unchanged')) k
    where i.run_id = r.id and i.record_id = k.record_id;

    -- 2. The records the run no longer sees.
    -- With read isolation, the run sees only the records of the sources whose organization it may write: when another
    -- source's records are hidden from it, it cannot know that no other source sees an item, and never retires or
    -- deletes one (its claims still go).
    blind := coalesce(current_setting('cairn.read_isolated', true), '') = 'on' and not rights.scope_all()
             and exists (select 1 from source o
                         where o.id <> s.id and o.kind <> 'manual' and o.code <> 'manual-import'
                           and not coalesce(o.org_id = any ((select rights.write_orgs())::uuid[]), false));
    delete from run_item where run_id = r.id and missing_runs is not null;
    insert into run_item (run_id, record_id, source_id, class_code, class_id, name, prev_ci_id, ci_id, action,
                          missing_runs, missing_policy, note)
    with gone as (
        select x.id, x.class_code, x.name, x.ci_id,
               case when r.is_full then x.missing_runs + 1 else x.missing_runs end as runs,
               not r.is_full or x.missing_runs + 1 >= s.missing_grace_runs as acts
        from source_record x
        where x.source_id = s.id and x.last_seen_run <> r.id and x.dropped_run is null and not r.own_records
          and case when r.is_full then cardinality(r.record_types) = 0 or x.record_type = any (r.record_types)
                   else s.stale_after_hours is not null
                        and x.last_seen_at < now() - make_interval(hours => s.stale_after_hours) end),
    judged as (
        select g.*, c.id as item, c.class_id,
               case when not g.acts then null
                    when s.on_missing = 'nothing' then 'nothing'
                    when c.id is not null and c.deleted_at is null
                         -- a sync created the item
                         and exists (select 1 from cmdb.ci_history h
                                     join cmdb.change_set_info k on k.id = h.change_set_id
                                     where h.ci_id = c.id and h.op = 'I' and k.origin = 'sync')
                         -- no other source still sees it: no live record, no claim of another source
                         and not exists (select 1 from source_record y
                                         where y.ci_id = c.id and y.id <> g.id and y.dropped_run is null
                                           and (y.source_id <> s.id or y.last_seen_run = r.id))
                         and not exists (select 1 from ci_attr_claim k join source o on o.id = k.source_id
                                         where k.ci_id = c.id and k.source_id <> s.id and o.kind <> 'manual')
                         and not (blind and s.on_missing in ('retire', 'delete'))
                    then s.on_missing
                    else 'claims' end as policy
        from gone g
        left join cmdb.ci c on c.id = g.ci_id)
    select r.id, j.id, s.id, j.class_code, j.class_id, j.name, j.ci_id, j.item,
           case j.policy when 'retire' then 'retire' when 'delete' then 'delete' else 'missing' end,
           j.runs, j.policy,
           case when j.policy is null
                    then format('not in this full run: %s of %s full runs without it before it counts as missing',
                                j.runs, s.missing_grace_runs)
                else concat(case when r.is_full then format('missing from %s full runs', j.runs)
                                 else format('not seen for more than %s hours', s.stale_after_hours) end,
                            ': the values of this source are removed',
                            case when j.item is null then ''
                                 else case j.policy
                                          when 'nothing' then '; the item stays as it is (this source does nothing)'
                                          when 'mark' then '; the item is marked as not seen by this source'
                                          when 'retire' then '; the item is retired'
                                          when 'delete' then '; the item is deleted (it can be restored)'
                                          else '; the item stays: a person made it, or another source still sees it'
                                               || case when blind and s.on_missing in ('retire', 'delete')
                                                       then ' (or may: the sources of other organizations are hidden '
                                                            'from this run)'
                                                       else '' end
                                      end end) end
    from judged j;

    -- Retire and delete need the rights of the source on the item, as any other write.
    update run_item i set action = 'error',
        messages = i.messages || case
            when not rights.may(i.class_id, case when i.missing_policy = 'retire' then 'update' else 'delete' end)
                then format('the roles of the source do not allow %s items of class %s',
                            case when i.missing_policy = 'retire' then 'retiring' else 'deleting' end, k.label)
            else 'the source has no write access to the organization of this item' end
    from cmdb.ci_class k, cmdb.ci c
    where i.run_id = r.id and i.missing_policy in ('retire', 'delete') and k.id = i.class_id and c.id = i.ci_id
      and (not rights.may(i.class_id, case when i.missing_policy = 'retire' then 'update' else 'delete' end)
           or not (rights.scope_all() or rights.may_write_org(c.org_id)));

    -- 3. The counts of the plan: every action, the missing records among them.
    select coalesce(jsonb_object_agg(x.action, x.n), '{}') into by_action
    from (select action, count(*) as n from run_item where run_id = r.id group by action) x;
    seen := coalesce((r.counts ->> 'records')::bigint, 0);
    select count(*) into missing from run_item where run_id = r.id and missing_runs is not null;
    v_counts := r.counts
                || jsonb_build_object('create', 0, 'update', 0, 'unchanged', 0, 'review', 0, 'error', 0, 'skip', 0,
                                      'retire', 0, 'delete', 0)
                || by_action
                || jsonb_build_object(
                       'unchanged', coalesce((by_action ->> 'unchanged')::bigint, 0) + seen
                                    - coalesce((r.counts ->> 'processed')::bigint, 0),
                       'missing', missing,
                       'gone', (select count(*) from run_item where run_id = r.id and missing_policy is not null));
    update run set counts = v_counts where id = r.id;

    -- 4. The safety stop.
    if r.approved_by is null then
        select count(*) filter (where x.first_seen_run <> r.id),
               count(*) filter (where not r.is_full or cardinality(r.record_types) = 0
                                      or x.record_type = any (r.record_types))
        into known, live
        from source_record x
        where x.source_id = s.id and x.dropped_run is null;
        select (g.counts ->> 'records')::bigint into last_good
        from run g
        where g.source_id = s.id and g.id < r.id and g.state = 'done' and g.is_full
        order by g.id desc
        limit 1;
        if not s.first_run_approved then
            stops := stops || 'the first run of a source waits for an administrator: approve or cancel it'::text;
        end if;
        if r.mode = 'review' then
            stops := stops || 'the run is in mode review: approve or cancel it'::text;
        end if;
        if seen = 0 then
            stops := stops || 'the run has no records'::text;
        end if;
        if s.stop_missing_pct is not null and missing > 0 and missing * 100 > s.stop_missing_pct * live then
            stops := stops || format('%s of %s records are missing, more than %s%%', missing, live,
                                     s.stop_missing_pct);
        end if;
        if r.is_full and s.stop_min_records_pct is not null and last_good > 0
           and seen * 100 < s.stop_min_records_pct * last_good then
            stops := stops || format('the run has %s records, fewer than %s%% of the %s records of the last full run',
                                     seen, s.stop_min_records_pct, last_good);
        end if;
        if s.stop_create_pct is not null
           and (v_counts ->> 'create')::bigint * 100 > s.stop_create_pct * greatest(known, 1) then
            stops := stops || format('%s items to create, more than %s%% of the %s records known before the run',
                                     v_counts ->> 'create', s.stop_create_pct, known);
        end if;
        if s.stop_update_pct is not null
           and (v_counts ->> 'update')::bigint * 100 > s.stop_update_pct * greatest(known, 1) then
            stops := stops || format('%s items to update, more than %s%% of the %s records known before the run',
                                     v_counts ->> 'update', s.stop_update_pct, known);
        end if;
        if cardinality(stops) > 0 then
            update run set stop_reason = left(array_to_string(stops, '; '), 2000) where id = r.id;
            return jsonb_build_object('run_id', r.id, 'state', 'planned', 'waits', true);
        end if;
    end if;

    -- 5. The records whose item may not be restored are errors, the counters of missing records move, then the
    --    batches.
    update source_record x set status = 'error', message = left(array_to_string(i.messages || i.note, '; '), 2000)
    from run_item i
    where i.run_id = r.id and i.restore and i.action = 'error' and x.id = i.record_id;
    update source_record x set missing_runs = 0
    where x.source_id = s.id and x.last_seen_run = r.id and x.missing_runs <> 0;
    update source_record x set missing_runs = i.missing_runs
    from run_item i
    where i.run_id = r.id and i.missing_runs is not null and x.id = i.record_id and x.missing_runs <> i.missing_runs;

    update run_item set batch = null, link_batch = null, result = null
    where run_id = r.id and (batch is not null or link_batch is not null or result is not null);

    -- 5.1 Items to write.
    with todo as (
        select i.record_id, row_number() over (order by i.record_id) - 1 as n
        from run_item i
        where i.run_id = r.id
          and (i.action in ('create', 'update')
               or (i.action = 'unchanged'
                   and exists (select 1 from ci_attr_claim x
                               where x.ci_id = i.ci_id and x.source_id = r.source_id
                                 and not exists (select 1 from claim_fields(i) f where f.attr = x.attr)))))
    update run_item i set batch = 1 + t.n / size
    from todo t
    where i.run_id = r.id and i.record_id = t.record_id;
    select coalesce(max(batch), 0) into w from run_item where run_id = r.id;

    -- 5.2 Items that only get claims.
    with todo as (
        select i.record_id, row_number() over (order by i.record_id) - 1 as n
        from run_item i
        where i.run_id = r.id and i.action = 'unchanged' and i.batch is null)
    update run_item i set batch = w + 1 + t.n / size
    from todo t
    where i.run_id = r.id and i.record_id = t.record_id;
    select coalesce(max(batch), w) - w into c from run_item where run_id = r.id;

    -- 5.3 Relationships: records that give links, or gave some before.
    with todo as (
        select i.record_id, row_number() over (order by i.record_id) - 1 as n
        from run_item i
        join source_record x on x.id = i.record_id
        where i.run_id = r.id and i.action in ('create', 'update', 'unchanged')
          and (jsonb_array_length(x.links) > 0
               or exists (select 1 from rel_claim k where k.source_id = r.source_id and k.record_id = i.record_id)))
    update run_item i set link_batch = w + c + 1 + t.n / size
    from todo t
    where i.run_id = r.id and i.record_id = t.record_id;
    select coalesce(max(link_batch), w + c) - w - c into l from run_item where run_id = r.id;

    -- 5.4 Missing records whose grace is over.
    with todo as (
        select i.record_id, row_number() over (order by i.record_id) - 1 as n
        from run_item i
        where i.run_id = r.id and i.missing_policy is not null and i.action in ('missing', 'retire', 'delete'))
    update run_item i set batch = w + c + l + 1 + t.n / size
    from todo t
    where i.run_id = r.id and i.record_id = t.record_id;
    select coalesce(max(batch), w + c + l) - w - c - l into m
    from run_item where run_id = r.id and missing_runs is not null;

    -- 5.5 Items seen again, not seen for a day: their last_seen_at moves (no version).
    delete from run_seen where run_id = r.id;
    insert into run_seen (run_id, source_id, ci_id, batch)
    select r.id, r.source_id, t.ci_id, w + c + l + m + 1 + ((row_number() over (order by t.ci_id) - 1) / size)::int
    from (select distinct x.ci_id
          from source_record x
          join cmdb.ci k on k.id = x.ci_id
          where x.source_id = r.source_id and x.last_seen_run = r.id and x.status = 'matched'
            and k.deleted_at is null and (k.last_seen_at is null or k.last_seen_at < now() - interval '1 day')
            and not exists (select 1 from run_item i
                            where i.run_id = r.id and i.record_id = x.id and i.action in ('create', 'update'))
            and rights.may(k.class_id, 'update') and rights.may_write_org(k.org_id)) t;
    select coalesce(max(batch), w + c + l + m) - w - c - l - m into v from run_seen where run_id = r.id;

    update run set
        state = 'applying', applied_batch = 0, heartbeat_at = now(), stop_reason = null,
        batches = jsonb_build_object('size', size, 'write', w, 'claims', c, 'links', l, 'missing', m, 'seen', v)
    where id = r.id;
    return jsonb_build_object('run_id', r.id, 'state', 'applying',
                              'batches', jsonb_build_object('write', w, 'claims', c, 'links', l, 'missing', m,
                                                            'seen', v));
end $$;

-- Replaces recon.apply_items of migration 0037: a run of the import by hand claims as `manual`, with the person who
-- sent the file as the actor; it removes no claim; it writes to the item only the fields its rows give, where an edit
-- by hand wins. Otherwise the same.
-- Write the items of the records p_ids of run r, as the source, in one statement per kind of write. With p_write: create
-- the new items, write the claims, write the winners of the claims to the items, add the identifiers. Without
-- (unchanged items): only the claims. First the item rows are locked, by id (ADR 0030); an item deleted since the plan
-- (or that the source can no longer see) is an error of its record. The source claims exactly the fields its record
-- gives: a field it no longer gives loses its claim. A field another claim wins (set by hand, or a source that ranks
-- before) keeps its value, and the record says so. Any refusal of a trigger stops the statement: apply_batch then
-- takes the records one by one.
create or replace function apply_items(r run, p_ids bigint[], p_write boolean)
returns void language plpgsql set search_path = recon, public as $$
declare
    s source;
    cs bigint := nullif(current_setting('cmdb.change_set_id', true), '')::bigint;
    changed uuid[] := '{}';
    idents uuid[] := '{}';
    items uuid[];
    one uuid;
    by_hand boolean := r.own_records;
    claimer smallint;
begin
    select * into s from source where id = r.source_id;
    -- An import by hand claims as `manual`, with the person who sent the file as the actor.
    if by_hand then
        select m.id into claimer from source m where m.kind = 'manual';
    else
        claimer := s.id;
    end if;
    perform 1 from cmdb.ci c
    where c.id in (select i.ci_id from run_item i
                   where i.run_id = r.id and i.record_id = any (p_ids) and i.ci_id is not null)
    order by c.id
    for update;

    -- Items a sync deleted when their record was missing, seen again (match_deleted): restored first, as the source
    -- (cmdb.restore_ci: the right `delete` on the class, the write scope, the uniqueness rules), with the
    -- relationships deleted with them. A refusal stops the statement, and the record is then an error of its own.
    if p_write then
        for one in
            select i.ci_id from run_item i
            where i.run_id = r.id and i.record_id = any (p_ids) and i.restore and i.result is null
            order by i.ci_id
        loop
            perform cmdb.restore_ci(one);
        end loop;
    end if;

    update run_item i set result = 'error',
        messages = i.messages || 'the item was deleted since the plan, or the source can no longer see it'::text
    where i.run_id = r.id and i.record_id = any (p_ids) and i.action <> 'create' and i.result is null
      and not exists (select 1 from cmdb.ci c where c.id = i.ci_id and c.deleted_at is null);

    if p_write then
        update run_item set ci_id = uuidv7()
        where run_id = r.id and record_id = any (p_ids) and action = 'create' and result is null;
        insert into cmdb.ci (id, class_id, name, lifecycle, attrs, org_id, last_seen_at)
        select i.ci_id, i.class_id, i.name, coalesce(i.lifecycle, 'planned'), i.attrs, i.org_id, now()
        from run_item i
        where i.run_id = r.id and i.record_id = any (p_ids) and i.action = 'create' and i.result is null
        order by i.record_id;
    end if;

    -- The claims of the source: exactly the fields the records give. An import by hand only adds or changes manual
    -- claims: a field its row does not give keeps the claim a person made before.
    with mine as (
        select i.ci_id, f.attr, f.value
        from run_item i
        cross join lateral claim_fields(i) f
        where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null),
    dropped as (
        delete from ci_attr_claim x
        using run_item i
        where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null
          and x.ci_id = i.ci_id and x.source_id = s.id and not by_hand
          and not exists (select 1 from mine m where m.ci_id = x.ci_id and m.attr = x.attr))
    insert into ci_attr_claim as t (ci_id, attr, source_id, value, observed_at, run_id, org_id, change_set_id, actor)
    select m.ci_id, m.attr, claimer, m.value, now(), r.id, c.org_id, cs, case when by_hand then r.started_by end
    from mine m
    join cmdb.ci c on c.id = m.ci_id
    on conflict (ci_id, attr, source_id) do update
    set value = excluded.value, observed_at = excluded.observed_at, run_id = excluded.run_id, org_id = excluded.org_id,
        change_set_id = excluded.change_set_id, actor = excluded.actor
    where t.value is distinct from excluded.value;

    if p_write then
        -- The winner of each field the sources may claim, where it differs from the item. A name, a lifecycle or an
        -- owner is never emptied; an attribute whose winner is empty is removed. The items are given as an array: a
        -- plain condition on ci_id goes into the view (its window is by item), a join would rank every claim. An
        -- import by hand writes only the fields its rows give, and only where an edit by hand wins: its change set
        -- is a person's (origin csv), and a field a source manages is refused to people (migration 0034).
        items := array(select i.ci_id from run_item i
                       where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null);
        with win as (
            select w.ci_id, jsonb_object_agg(w.attr, w.value) as v
            from claim_ranked w
            join cmdb.ci c on c.id = w.ci_id
            where w.ci_id = any (items) and w.place = 1
              and (w.attr in ('name', 'lifecycle', 'organization') or w.attr like 'attr:%')
              and (w.attr like 'attr:%' or w.value <> 'null'::jsonb)
              and w.value <> field_value(to_jsonb(c), w.attr)
              and (not by_hand
                   or (w.source_kind = 'manual'
                       and exists (select 1 from run_item i cross join lateral claim_fields(i) f
                                   where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null
                                     and i.ci_id = w.ci_id and f.attr = w.attr)))
            group by w.ci_id),
        written as (
            update cmdb.ci c set
                name = coalesce(w.v ->> 'name', c.name),
                lifecycle = coalesce(w.v ->> 'lifecycle', c.lifecycle),
                org_id = coalesce((w.v ->> 'organization')::uuid, c.org_id),
                attrs = (c.attrs - array(select substr(e.key, 6) from jsonb_each(w.v) e
                                         where e.key like 'attr:%' and e.value = 'null'::jsonb))
                        || coalesce((select jsonb_object_agg(substr(e.key, 6), e.value) from jsonb_each(w.v) e
                                     where e.key like 'attr:%' and e.value <> 'null'::jsonb), '{}'),
                last_seen_at = now()
            from win w
            where c.id = w.ci_id
            returning c.id)
        select coalesce(array_agg(x.id), '{}') into changed from written x;

        -- Identifiers add up: the ones the item does not have yet, with the code of the source.
        with added as (
            insert into cmdb.ci_identifier (ci_id, kind, value, source)
            select distinct on (i.ci_id, e.kind, e.normalized) i.ci_id, e.kind, e.value, s.code
            from run_item i
            cross join lateral jsonb_to_recordset(i.identifiers) as e(kind text, value text, normalized text)
            where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null and e.normalized is not null
              and not exists (select 1 from cmdb.ci_identifier y
                              where y.ci_id = i.ci_id and y.kind = e.kind and y.normalized = e.normalized)
            order by i.ci_id, e.kind, e.normalized
            returning ci_id)
        select coalesce(array_agg(distinct x.ci_id), '{}') into idents from added x;
    end if;

    update run_item i set result = case
            when i.action = 'create' and p_write then 'created'
            when i.ci_id = any (changed) or i.ci_id = any (idents) or (i.restore and p_write) then 'updated'
            else 'unchanged' end
    where i.run_id = r.id and i.record_id = any (p_ids) and i.result is null;

    -- A field the record gives that keeps another value: another claim wins. Said on the record.
    items := array(select i.ci_id from run_item i
                   where i.run_id = r.id and i.record_id = any (p_ids) and i.result in ('updated', 'unchanged'));
    update run_item i set note = left(concat_ws('; ', i.note, 'not changed, another claim wins: ' || k.fields), 2000)
    from (select m.record_id,
                 string_agg(format('%s (%s)', field_label(c.class_id, m.attr),
                                   case when w.source_kind = 'manual' then 'set by hand'
                                        else 'source ' || w.source_label end), ', ' order by m.attr) as fields
          from (select i2.record_id, i2.ci_id, f.attr, f.value
                from run_item i2
                cross join lateral claim_fields(i2) f
                where i2.run_id = r.id and i2.record_id = any (p_ids) and i2.result in ('updated', 'unchanged')) m
          join cmdb.ci c on c.id = m.ci_id
          join claim_ranked w on w.ci_id = m.ci_id and w.attr = m.attr and w.place = 1 and w.ci_id = any (items)
          where w.source_id <> claimer and m.value <> field_value(to_jsonb(c), m.attr)
          group by m.record_id) k
    where i.run_id = r.id and i.record_id = k.record_id;

    -- The records keep their item (the link of the next run) and what happened.
    update source_record x set
        status = case when i.result = 'error' then 'error' else 'matched' end,
        ci_id = i.ci_id,
        matched_by = case when i.action = 'create' and i.result = 'created' then 'created' else x.matched_by end,
        message = left(nullif(array_to_string(i.messages || i.note, '; '), ''), 2000),
        dropped_run = case when i.result = 'error' then x.dropped_run end
    from run_item i
    where i.run_id = r.id and i.record_id = any (p_ids) and x.id = i.record_id;
end $$;

-- 8. All or nothing ----------------------------------------------------------------------------------------------------

-- Apply every batch of run p_run (an `atomic` run, a file) and finish it, in this one transaction, opened by the job
-- as the run's caller. A record that waits for a person or has an error in the plan: nothing is written, the run
-- fails. A refusal of a trigger: everything is rolled back; then the same batches are applied record by record, to
-- find every refused record and its message, and rolled back too; the refused records keep their message, and the
-- run fails. Nothing of the run is written unless every record is. Returns the state.
create function apply_atomic(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    total int;
    bad bigint;
    refused jsonb := '[]';
    first_error text;
    done jsonb;
begin
    perform apply_lock();
    if r.state <> 'applying' then
        return jsonb_build_object('run_id', r.id, 'state', r.state);
    end if;
    if not r.atomic then
        raise exception 'run % is not applied all or nothing', r.id;
    end if;
    select count(*) into bad from run_item where run_id = r.id and action in ('error', 'review');
    if bad > 0 then
        update run set state = 'failed', ended_at = now(), heartbeat_at = now(),
            message = format('%s records have errors or wait for a person: nothing was written (all or nothing)', bad)
        where id = r.id;
        return jsonb_build_object('run_id', r.id, 'state', 'failed');
    end if;
    total := batch_total(r.batches);
    begin
        for b in r.applied_batch + 1 .. total loop
            perform apply_batch(r.id, b, false);
        end loop;
        done := finish_apply(r.id);
        return done;
    exception when sqlstate 'CMD01' or sqlstate 'CMD03' or sqlstate 'CMD05' or insufficient_privilege
                   or integrity_constraint_violation or data_exception then
        first_error := sqlerrm;
    end;
    -- Which records are refused: the same batches, record by record, then rolled back (RCN01 is only this signal).
    begin
        for b in r.applied_batch + 1 .. total loop
            perform apply_batch(r.id, b, true);
        end loop;
        select coalesce(jsonb_agg(jsonb_build_object('record', i.record_id, 'messages', to_jsonb(i.messages))), '[]')
        into refused
        from run_item i
        where i.run_id = r.id and cardinality(i.messages) > 0;
        raise exception 'roll back the search for refused records' using errcode = 'RCN01';
    exception when sqlstate 'RCN01' then
        null;
    end;
    update run_item i set result = 'error', messages = array(select jsonb_array_elements_text(f -> 'messages'))
    from jsonb_array_elements(refused) f
    where i.run_id = r.id and i.record_id = (f ->> 'record')::bigint;
    update run set state = 'failed', ended_at = now(), heartbeat_at = now(),
        message = left(case when jsonb_array_length(refused) > 0
                            then format('%s records were refused: nothing was written (all or nothing)',
                                        jsonb_array_length(refused))
                            else format('the run was refused (%s): nothing was written (all or nothing)',
                                        first_error) end, 2000)
    where id = r.id;
    return jsonb_build_object('run_id', r.id, 'state', 'failed', 'refused', jsonb_array_length(refused));
end $$;

-- 9. Approve and cancel ----------------------------------------------------------------------------------------------

-- A person approves a planned run (it waits: mode review, the first run of its source, the safety stop). The run goes
-- back to `loaded` and its job is added: it is planned again (data may have moved) and applied. Approving the first run
-- of a source marks the source (first_run_approved, in its history). A run of a file is approved by the person who
-- sent it (or as any run of its source, check_file_run). With p_atomic (a file of at most 20,000 records), it is applied
-- all or nothing, in one transaction. Returns the run; null when the caller may not read it (or it does not exist).
create function approve_run(p_run bigint, p_atomic boolean)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run;
    s source;
begin
    select * into r from run where id = p_run for update;
    if not found then
        return null;
    end if;
    select * into s from source where id = r.source_id;
    if r.header is not null then
        perform check_file_run(r, s, not s.first_run_approved);
    else
        perform check_run_manager(s, not s.first_run_approved);
    end if;
    if r.state <> 'planned' then
        raise exception 'the run is %: only a planned run can be approved', r.state using errcode = 'CMD01';
    end if;
    if p_atomic then
        if r.header is null then
            raise exception 'only the run of a file is applied all or nothing' using errcode = 'CMD01';
        end if;
        if (select count(*) from source_record x where x.source_id = r.source_id and x.last_seen_run = r.id) > 20000
        then
            raise exception 'all or nothing takes at most 20,000 records: apply the file in batches'
                using errcode = 'CMD01';
        end if;
    end if;
    update run set state = 'loaded', approved_by = current_actor(), approved_at = now(), stop_reason = null,
                   atomic = coalesce(p_atomic, false)
    where id = r.id;
    if not s.first_run_approved then
        update source set first_run_approved = true where id = s.id;
    end if;
    -- The job holds the run id only: jobs are read by every role (ADR 0017).
    insert into jobs.job (kind, payload, created_by)
    values ('recon.run', jsonb_build_object('run_id', r.id), current_actor());
    return run_json(r.id);
end $$;

-- Replaces recon.approve_run of migration 0035: approve_run(p_run, false). Otherwise the same.
create or replace function approve_run(p_run bigint)
returns jsonb language sql set search_path = recon, public as $$
    select approve_run(p_run, false)
$$;

-- Replaces recon.cancel_run of migration 0035: the run of a file may be cancelled by the person who sent it
-- (check_file_run). Otherwise the same.
-- A person gives up a run that is not finished. Nothing more of it is applied: a run that is applying stops after
-- the batch it writes, and what was applied stays (the next run takes its records again). The records of an open run
-- are dropped. Returns the run; null when the caller may not read it (or it does not exist).
create or replace function cancel_run(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run;
    s source;
begin
    select * into r from run where id = p_run for update;
    if not found then
        return null;
    end if;
    select * into s from source where id = r.source_id;
    if r.header is not null then
        perform check_file_run(r, s, false);
    else
        perform check_run_manager(s, false);
    end if;
    if r.state not in ('open', 'loaded', 'matching', 'planned', 'applying', 'held') then
        raise exception 'the run is %: it cannot be cancelled', r.state using errcode = 'CMD01';
    end if;
    delete from run_record where run_id = r.id;
    update run set
        state = 'cancelled', ended_at = now(), stop_reason = null,
        message = case when r.state = 'applying'
                       then format('cancelled by %s after %s of %s batches: what was applied stays', current_actor(),
                                   r.applied_batch, batch_total(r.batches))
                       else 'cancelled by ' || current_actor() end
    where id = r.id;
    return run_json(r.id);
end $$;

-- Replaces recon.check_silent_sources of migration 0037: the import by hand is never silent (people send files when
-- they need to). Otherwise the same.
-- The daily check (job `recon.check_silent`, run by the worker): a source that is on and has had no run applied for
-- `stale_after_hours` (24 hours when it has none) is silent since the end of its last run that was applied (or since it
-- was added). It is only noted in source_silence, for people: nothing is retired, marked or changed. A source that
-- runs again, or is turned off, is no longer silent. Returns the counts.
create or replace function check_silent_sources()
returns jsonb language sql set search_path = recon, public as $$
    with last_done as (
        select s.id,
               coalesce((select max(r.ended_at) from run r where r.source_id = s.id and r.state = 'done'),
                        s.created_at) as since,
               make_interval(hours => coalesce(s.stale_after_hours, 24)) as wait
        from source s
        where s.kind <> 'manual' and s.code <> 'manual-import' and s.enabled),
    silent as (
        select d.id, d.since from last_done d where d.since < now() - d.wait),
    cleared as (
        delete from source_silence x
        where not exists (select 1 from silent y where y.id = x.source_id)
        returning 1),
    noted as (
        insert into source_silence as t (source_id, since, checked_at)
        select y.id, y.since, now() from silent y
        on conflict (source_id) do update set since = excluded.since, checked_at = excluded.checked_at
        returning 1)
    select jsonb_build_object('silent', (select count(*) from noted), 'cleared', (select count(*) from cleared))
$$;

-- 10. What cairn_scoped may touch ------------------------------------------------------------------------------------

-- The mapping of a run: as its run. The runs of the import by hand, their records (staged and stored), work rows and
-- heartbeat items: also to the person who sent the file (like my_upload, written as a subquery that PostgreSQL
-- computes once per query, not once per row), since the import by hand has no organization.
-- A scoped caller takes the next mapping version when they map a file.
grant select, insert, delete on run_mapping to cairn_scoped;
grant usage on sequence mapping_version_seq to cairn_scoped;

alter table run_mapping enable row level security;
create policy run_mapping_scoped on run_mapping to cairn_scoped
    using (exists (select 1 from run r where r.id = run_mapping.run_id))
    with check (exists (select 1 from run r where r.id = run_mapping.run_id));

drop policy run_scoped on run;
create policy run_scoped on run to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = run.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
           or (run.own_records and run.run_as_subject = (select rights.caller_subject())))
    with check (exists (select 1 from source s
                        where s.id = run.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
                or (run.own_records and run.run_as_subject = (select rights.caller_subject())));

drop policy source_record_scoped on source_record;
create policy source_record_scoped on source_record to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = source_record.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
           or source_record.last_seen_run in (select r.id from run r
                                  where r.own_records and r.run_as_subject = (select rights.caller_subject())))
    with check (exists (select 1 from source s
                        where s.id = source_record.source_id
                          and s.org_id = any ((select rights.write_orgs())::uuid[]))
                or source_record.last_seen_run in (select r.id from run r
                                  where r.own_records and r.run_as_subject = (select rights.caller_subject())));

drop policy run_record_scoped on run_record;
create policy run_record_scoped on run_record to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = run_record.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
           or run_record.run_id in (select r.id from run r
                                  where r.own_records and r.run_as_subject = (select rights.caller_subject())))
    with check (exists (select 1 from source s
                        where s.id = run_record.source_id
                          and s.org_id = any ((select rights.write_orgs())::uuid[]))
                or run_record.run_id in (select r.id from run r
                                  where r.own_records and r.run_as_subject = (select rights.caller_subject())));

drop policy run_item_scoped on run_item;
create policy run_item_scoped on run_item to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = run_item.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
           or run_item.run_id in (select r.id from run r
                                  where r.own_records and r.run_as_subject = (select rights.caller_subject())))
    with check (exists (select 1 from source s
                        where s.id = run_item.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
                or run_item.run_id in (select r.id from run r
                                  where r.own_records and r.run_as_subject = (select rights.caller_subject())));

drop policy run_seen_scoped on run_seen;
create policy run_seen_scoped on run_seen to cairn_scoped
    using (exists (select 1 from source s
                   where s.id = run_seen.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
           or run_seen.run_id in (select r.id from run r
                                  where r.own_records and r.run_as_subject = (select rights.caller_subject())))
    with check (exists (select 1 from source s
                        where s.id = run_seen.source_id and s.org_id = any ((select rights.write_orgs())::uuid[]))
                or run_seen.run_id in (select r.id from run r
                                  where r.own_records and r.run_as_subject = (select rights.caller_subject())));
