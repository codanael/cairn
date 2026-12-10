-- Software inventory and CVEs, step 2: software lists and the SBOM upload (roadmap 5.1, part 2, ADR 0038), in the
-- schemas `vuln` and `recon`.
--
-- - `vuln.software_list`: what one source says is inside or on one subject: an item (a host, an application, an
--   image), or an artifact known by its hash (`image_digest`, `file_sha256`). Unique per source and subject: a new
--   delivery replaces the list of the same source for the same subject; the same document again changes nothing. The
--   raw document is the payload of a record of recon (`record_id`): it is not stored twice.
-- - `vuln.software_item`: one row per package version (or, for a component without a purl, per name and version) of
--   a list. Packages and versions are the global rows of migration 0042 (`vuln.add_packages` rules, the same purl
--   normal form).
-- - `vuln.list_ci`: the items a list applies to: its subject item, or every live item that holds its hash as an
--   identifier (so one SBOM of an image reaches every item that has the image digest).
-- - Identifier kinds `purl`, `cpe` and `file_sha256` (data, ADR 0024).
-- - `vuln.upload_sbom(ci, document)`: the upload by hand of a CycloneDX SBOM (JSON, 1.4 to 1.6) on an item, as a run of
--   the seeded source `sbom-upload` (recon.add_upload), in one statement. Who may: a person who may update the item
--   (class right `update` and write access to its organization), checked here (CMD03).
-- - Records of the types `sbom` and `packages` (recon.software_types) of push and connector sources are not items:
--   recon.prepare_run leaves them out, and once a run may apply (after the safety stop and the approvals, as for items
--   and for people), the job `recon.run` sends them one by one to `vuln.load_record` (recon.load_software_batch), as
--   the source. A software record never creates an item: a subject no item holds waits in the review queue. A record
--   missing from full runs (after the grace of the source) removes its list.
-- - Read functions for the API: the software of an item, the packages of the estate, the versions of a package and the
--   installs of a package (with "below version").
--
-- Who reads (ADR 0017, docs/data-access.md rule 13): `software_list`, `software_item` and `list_ci` hold data of an
-- organization: row level security with a policy for `cairn_scoped` on `rights.read_orgs()`. A list is also readable
-- through a `list_ci` row the caller may read (an image SBOM of another unit that reaches the caller's item). The items
-- of a list follow their list. Packages and versions stay global rows (every role reads them, as
-- catalog.product_model): the loader runs as the caller and must find the row another unit added, so that one
-- package stays one row. A row only says "somebody has this version"; no API lists a package or a version that no
-- list the caller may read holds, and every count is a count of items the caller reads (joined to cmdb.ci as the
-- caller). See ADR 0038.
--
-- Replaces (each from its latest definition): recon.trg_source_rules, recon.trg_run_rules, recon.start_apply and
-- recon.check_silent_sources of migration 0038; recon.prepare_run of migration 0040; the check source_check1 of
-- migration 0038. Only the lines that name the import by hand (`manual-import`) or the party types change.
--
-- No function here is SECURITY DEFINER: everything runs as the caller. No new extension.
--
-- Undo: drop the functions vuln.upload_sbom, vuln.load_record, vuln.load_list, vuln.remove_lists, vuln.list_targets,
-- vuln.refresh_list_ci, vuln.document_problem, vuln.array_or_empty, vuln.text_or_null, vuln.current_actor,
-- vuln.list_json, vuln.ci_software_json, vuln.packages_json, vuln.versions_json, vuln.installs_json, recon.add_upload,
-- recon.record_seen,
-- recon.software_types, recon.software_pending and recon.load_software_batch; drop the tables vuln.list_ci,
-- vuln.software_item and vuln.software_list; drop the policies and grants of vuln.package and vuln.package_version
-- given here; delete the identifier kinds purl, cpe and file_sha256 (when no item holds one); delete the runs and
-- records of the source `sbom-upload` and the source; create the replaced functions and the check again from the
-- migrations named above.

-- 1. Identifier kinds ---------------------------------------------------------------------------------------------

insert into cmdb.identifier_kind (code, label, normalize, description, sort_order) values
    ('file_sha256', 'File SHA-256', 'lower', 'SHA-256 of a file the item is: a jar, a war, a binary', 90),
    ('purl', 'Package URL', 'exact',
     'Package URL of the software product the item is,'
     || ' for example pkg:maven/org.apache.logging.log4j/log4j-core@2.17.1',
     110),
    ('cpe', 'CPE name', 'lower', 'CPE name of the product the item is, for example cpe:2.3:a:apache:http_server:2.4.62',
     120);

-- 2. The source of SBOM uploads ------------------------------------------------------------------------------------

set local search_path = recon, public;

-- The import by hand and the SBOM upload have no owner organization: each person sends into the organizations they
-- may write.
alter table source drop constraint source_check1;
alter table source add constraint source_check1
    check (kind = 'manual' or code in ('manual-import', 'sbom-upload') or org_id is not null);

-- Replaces recon.trg_source_rules of migration 0038: the SBOM upload (`sbom-upload`) has no owner organization either.
-- Otherwise the same.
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
    elsif new.code in ('manual-import', 'sbom-upload') then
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

-- The SBOM upload: each file a person sends on an item is its own run, with one record of the type `sbom` whose
-- payload is the document. It writes as the person (their roles and subject). Its first run needs no administrator.
insert into source (code, label, kind, roles, first_run_approved, stop_missing_pct, stop_min_records_pct)
values ('sbom-upload', 'SBOM upload', 'file', '{importer}', true, null, null);

-- Replaces recon.trg_run_rules of migration 0038: a run of the SBOM upload holds its own record of the type `sbom`.
-- Otherwise the same.
-- A run of the import by hand holds its own records, and only such a run does: it comes from a file.
create or replace function trg_run_rules()
returns trigger language plpgsql set search_path = recon, public as $$
declare
    v_code text := (select s.code from source s where s.id = new.source_id);
begin
    if v_code = 'manual-import' then
        if not new.own_records then
            raise exception 'the import by hand takes CSV files only (POST /sources/manual-import/files)'
                using errcode = 'CMD01';
        end if;
    elsif v_code = 'sbom-upload' then
        if not new.own_records or new.record_types <> '{sbom}' then
            raise exception 'the SBOM upload takes CycloneDX files on an item only (POST /cis/{ci_id}/sbom)'
                using errcode = 'CMD01';
        end if;
    elsif new.own_records then
        raise exception 'only the import by hand holds the records of each run apart' using errcode = 'CMD01';
    end if;
    return new;
end $$;

-- Replaces recon.check_silent_sources of migration 0038: the SBOM upload is never silent (people send files when they
-- have one). Otherwise the same.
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
        where s.kind <> 'manual' and s.code not in ('manual-import', 'sbom-upload') and s.enabled),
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

-- The record types that are software lists, not items: the vuln module writes them (vuln.load_record).
create function software_types()
returns text[] language sql immutable set search_path = recon, public as $$
    select array['sbom', 'packages']
$$;

-- Published for the vuln module: was record p_record seen by run p_run (and not dropped)?
create function record_seen(p_record bigint, p_run bigint)
returns boolean language sql stable set search_path = recon, public as $$
    select exists (select 1 from source_record x
                   where x.id = p_record and x.last_seen_run = p_run and x.dropped_run is null)
$$;

-- Published for the vuln module: one file a person sends, as a run of source p_code that is done at once and holds one
-- record of type p_type (key `<run>:<p_key>`) with the payload p_payload. The run writes as the caller (their roles
-- and subject, the change set of the transaction), like a file of the import by hand: the caller reads it afterwards
-- (row level security, `own_records`). Returns `{run_id, record_id, source_id}`; null for an unknown source.
create function add_upload(p_code text, p_type text, p_key text, p_payload jsonb)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    s source;
    new_run bigint;
    new_record bigint;
begin
    select * into s from source where code = p_code;
    if not found then
        return null;
    end if;
    if not s.enabled then
        raise exception 'the source % is turned off', s.label using errcode = 'CMD01';
    end if;
    insert into run (source_id, state, is_full, record_types, mode, run_as_subject, run_as_roles, started_by,
                     change_set_id, own_records, expected, received, counts, loaded_at, ended_at)
    values (s.id, 'done', false, array[p_type], 'auto', change_subject(), coalesce(rights.current_roles(), s.roles),
            current_actor(), nullif(current_setting('cmdb.change_set_id', true), '')::bigint, true,
            jsonb_build_object(p_type, 1), jsonb_build_object(p_type, 1), jsonb_build_object('records', 1),
            now(), now())
    returning id into new_run;
    insert into source_record (source_id, record_type, external_key, payload, links, payload_hash, first_seen_run,
                               last_seen_run, last_changed_run, status, processed_run, processed_at)
    values (s.id, p_type, left(format('%s:%s', new_run, p_key), 500), p_payload, '[]',
            sha256(convert_to(jsonb_build_array(p_payload, '[]'::jsonb)::text, 'UTF8')), new_run, new_run, new_run,
            'matched', new_run, now())
    returning id into new_record;
    return jsonb_build_object('run_id', new_run, 'record_id', new_record, 'source_id', s.id);
end $$;

-- Replaces recon.prepare_run of migration 0040: the records of software lists (software_types) are left out too: the
-- vuln module writes them (load_software_batch). Otherwise the same.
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
          and not x.record_type = any (party_types() || software_types())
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

-- Replaces recon.start_apply of migration 0038: the SBOM upload, which has no organization either, does not make a run
-- blind (its records never name an item). Otherwise the same.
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
                         where o.id <> s.id and o.kind <> 'manual'
                           and o.code not in ('manual-import', 'sbom-upload')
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

-- 3. Software lists ---------------------------------------------------------------------------------------------------

set local search_path = vuln, public;

create table software_list (
    id                 bigint generated always as identity primary key,
    source_id          smallint not null references recon.source,
    record_id          bigint not null references recon.source_record,
    run_id             bigint not null references recon.run,
    kind               text not null check (kind in ('sbom', 'packages')),
    subject_ci_id      uuid references cmdb.ci on delete cascade,
    subject_hash_kind  text check (subject_hash_kind in ('image_digest', 'file_sha256')),
    subject_hash       text check (subject_hash <> '' and length(subject_hash) <= 200),
    org_id             uuid not null,  -- a party.organization_info; no foreign key across modules (ADR 0003)
    subject_name       text check (length(subject_name) <= 1000),
    subject_version    text check (length(subject_version) <= 256),
    format             text check (format = 'CycloneDX'),
    spec_version       text check (spec_version in ('1.4', '1.5', '1.6')),
    serial             text check (length(serial) <= 200),
    doc_hash           bytea not null,
    item_count         int not null check (item_count between 0 and 50000),
    unidentified_count int not null check (unidentified_count between 0 and item_count),
    received_at        timestamptz not null default now(),
    received_by        text not null,
    change_set_id      bigint,  -- a cmdb.change_set_info; no foreign key across modules (ADR 0003)
    check ((subject_ci_id is null) <> (subject_hash is null)),
    check ((subject_hash is null) = (subject_hash_kind is null))
);
comment on table software_list is
    'What one source says is inside or on one subject (an item, or an artifact by its hash): an SBOM, a package list';
comment on column software_list.record_id is 'The raw record of recon whose payload is the document (not stored twice)';
comment on column software_list.org_id is 'The owner: the organization of the subject item, else of the source';
comment on column software_list.doc_hash is 'sha256 of the document: the same document again changes nothing';
comment on column software_list.item_count is 'Components (an SBOM) or package URLs (a package list) given';
comment on column software_list.unidentified_count is 'Of them, without a package URL that can be read: never matched';

-- A new delivery of a source for the same subject replaces its list.
create unique index software_list_ci on software_list (source_id, subject_ci_id) where subject_ci_id is not null;
create unique index software_list_hash on software_list (source_id, subject_hash_kind, subject_hash)
    where subject_hash is not null;
create index software_list_record on software_list (record_id);

create table software_item (
    list_id            bigint not null references software_list on delete cascade,
    item_key           text not null,
    package_id         bigint references package,
    package_version_id bigint references package_version,
    name               text check (length(name) <= 1000),
    version            text check (length(version) <= 256),
    cpe                text check (length(cpe) <= 1000),
    direct             boolean,
    scope              text check (scope in ('required', 'optional', 'excluded')),
    location           text check (length(location) <= 1000),
    primary key (list_id, item_key),
    check (package_id is not null or name is not null),
    check (package_version_id is null or package_id is not null)
);
comment on table software_item is
    'A package version of a list; for a component without a package URL, its name and version (not identified)';
comment on column software_item.item_key is
    'v<version id>, p<package id> (a package with no version), or n<hash of name and version> (not identified)';
comment on column software_item.direct is
    'The main component depends on it directly (the dependencies of the SBOM); null when the SBOM does not say';
comment on column software_item.location is 'Where it is, when the source says (a jar inside a war)';

create index software_item_package on software_item (package_id, package_version_id);
create index software_item_version on software_item (package_version_id);

create table list_ci (
    list_id bigint not null references software_list on delete cascade,
    ci_id   uuid not null references cmdb.ci on delete cascade,
    org_id  uuid not null,  -- the organization of the item when the list reached it
    via     text not null check (via in ('subject', 'identifier', 'record_link')),
    primary key (list_id, ci_id)
);
comment on table list_ci is 'The items a list applies to: its subject item, or the items that hold its hash';
create index list_ci_ci on list_ci (ci_id);

-- 4. Loading a list ---------------------------------------------------------------------------------------------------

-- A JSON array, or an empty one for anything else (a missing or broken field of an SBOM is not an error).
create function array_or_empty(p jsonb)
returns jsonb language sql immutable parallel safe as $$
    select case when jsonb_typeof(p) = 'array' then p else '[]'::jsonb end
$$;

-- The text of a JSON string, null for anything else.
create function text_or_null(p jsonb)
returns text language sql immutable parallel safe as $$
    select case when jsonb_typeof(p) = 'string' then p #>> '{}' end
$$;

-- The actor of the change set of the transaction (as recon.current_actor).
create function current_actor()
returns text language sql stable set search_path = vuln, public as $$
    select coalesce((select c.actor from cmdb.change_set_info c
                     where c.id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint), current_user)
$$;

-- What is wrong with a document of kind p_kind, in words; null when it can be loaded. An SBOM is a CycloneDX document
-- (JSON) of version 1.4, 1.5 or 1.6; a package list is `{"packages": [purl, ...]}`. At most 50,000 package URLs.
-- Nested components are counted by vuln.load_list.
create function document_problem(p_kind text, p_doc jsonb)
returns text language sql immutable parallel safe as $$
    select case
        when p_kind = 'sbom' and (jsonb_typeof(p_doc) is distinct from 'object'
                                  or vuln.text_or_null(p_doc -> 'bomFormat') is distinct from 'CycloneDX')
            then 'the file is not a CycloneDX SBOM in JSON'
        when p_kind = 'sbom' and vuln.text_or_null(p_doc -> 'specVersion') not in ('1.4', '1.5', '1.6')
            then 'the SBOM is CycloneDX '
                || coalesce(left(vuln.text_or_null(p_doc -> 'specVersion'), 20), 'of no version')
                 || ': Cairn reads the versions 1.4, 1.5 and 1.6'
        when p_kind = 'sbom' and vuln.text_or_null(p_doc -> 'specVersion') is null
            then 'the SBOM gives no specVersion: Cairn reads the versions 1.4, 1.5 and 1.6'
        when p_kind = 'sbom' and p_doc ? 'components' and jsonb_typeof(p_doc -> 'components') <> 'array'
            then 'the components of the SBOM are not a list'
        when p_kind = 'packages' and jsonb_typeof(p_doc -> 'packages') is distinct from 'array'
            then 'a package list gives "packages": a list of package URLs'
        when p_kind = 'packages' and jsonb_array_length(p_doc -> 'packages') > 50000
            then 'the package list has more than 50,000 package URLs'
        when p_kind not in ('sbom', 'packages') then 'unknown kind of software list'
    end
$$;

-- The items list p_list applies to, as the caller reads them: its live subject item, or every live item that holds its
-- hash as an identifier (cmdb.ci_identifier, the same normal form).
create function list_targets(p_list bigint)
returns table (ci_id uuid, org_id uuid, via text) language sql stable set search_path = vuln, public as $$
    select c.id, c.org_id, 'subject'
    from software_list l
    join cmdb.ci c on c.id = l.subject_ci_id and c.deleted_at is null
    where l.id = p_list
    union
    select c.id, c.org_id, 'identifier'
    from software_list l
    join cmdb.ci_identifier i on i.kind = l.subject_hash_kind and i.normalized = l.subject_hash
    join cmdb.ci c on c.id = i.ci_id and c.deleted_at is null
    where l.id = p_list
$$;

-- Puts the items of list p_list (vuln.list_targets) in list_ci again: an item that got the hash since the last
-- delivery gets the list, a deleted item loses it, a moved item gets its new organization.
create function refresh_list_ci(p_list bigint)
returns void language plpgsql set search_path = vuln, public as $$
begin
    delete from list_ci x
    where x.list_id = p_list and not exists (select 1 from list_targets(p_list) t where t.ci_id = x.ci_id);
    insert into list_ci (list_id, ci_id, org_id, via)
    select p_list, t.ci_id, t.org_id, t.via from list_targets(p_list) t
    on conflict (list_id, ci_id) do update set org_id = excluded.org_id, via = excluded.via
    where (list_ci.org_id, list_ci.via) is distinct from (excluded.org_id, excluded.via);
end $$;

-- Load document p_doc (kind `sbom` or `packages`) as the list of source p_source for one subject: the item p_ci, or the
-- artifact with the hash p_hash of kind p_hash_kind. p_record and p_run are the record of recon that holds the
-- document and its run; p_org the owner of the list. Runs as the caller (row level security, the grants of
-- cairn_scoped).
-- - The same document as the list holds (sha256 of the JSON value): nothing changes but the items the list reaches.
-- - Else every component of the SBOM (also nested ones, under `components`, `metadata.component.components`, at most
--   32 levels and 50,000 components) is read: its purl (vuln.parse_purl; the version of the component when the purl
--   has none), name, version, CPE, scope, `bom-ref` and first location. A component whose purl can be read is
--   identified: its package and version are added when the estate does not have them yet. A component without a purl
--   is kept by name and version, counted as not identified, and never matched. The same package version twice in a
--   document is one item. `direct`: the main component (`metadata.component`) depends on it in `dependencies`.
-- - The items of the list are replaced: what the new document no longer has goes, what is new comes, the rest stays.
-- Raises CMD01 with a plain message for a document that cannot be loaded. Returns `{list_id, result}` (result:
-- created, replaced or unchanged).
create function load_list(p_source smallint, p_record bigint, p_run bigint, p_kind text, p_doc jsonb, p_ci uuid,
                          p_hash_kind text, p_hash text, p_org uuid)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    l software_list;
    v_hash bytea := sha256(convert_to(p_doc::text, 'UTF8'));
    problem text := document_problem(p_kind, p_doc);
    total int;
    unknown int;
    deepest int;
    main_ref text;
    has_deps boolean := false;
    direct_refs text[] := '{}';
    v_result text;
begin
    if problem is not null then
        raise exception '%', problem using errcode = 'CMD01';
    end if;
    select * into l from software_list x
    where x.source_id = p_source
      and (x.subject_ci_id = p_ci or (x.subject_hash_kind = p_hash_kind and x.subject_hash = p_hash))
    for update;
    if l.id is not null and l.doc_hash = v_hash and l.kind = p_kind then
        perform refresh_list_ci(l.id);
        return jsonb_build_object('list_id', l.id, 'result', 'unchanged');
    end if;

    -- 1. The components (or package URLs) of the document.
    if to_regclass('pg_temp.vuln_load') is null then
        create temp table vuln_load (
            n                  bigint primary key,
            depth              int not null,
            purl               text,
            name               text,
            version            text,
            cpe                text,
            ref                text,
            scope              text,
            location           text,
            ecosystem          text,
            namespace          text,
            pname              text,
            distro             text,
            purl_base          text,
            scheme             text,
            pversion           text,
            package_id         bigint,
            package_version_id bigint,
            item_key           text
        ) on commit drop;
    end if;
    delete from vuln_load;
    if p_kind = 'sbom' then
        insert into vuln_load (n, depth, purl, name, version, cpe, ref, scope, location)
        with recursive comp(c, depth) as (
            select e.value, 1
            from jsonb_array_elements(vuln.array_or_empty(p_doc -> 'components')
                                      || vuln.array_or_empty(p_doc #> '{metadata,component,components}')) e
            union all
            select e.value, comp.depth + 1
            from comp
            cross join lateral jsonb_array_elements(vuln.array_or_empty(comp.c -> 'components')) e
            where comp.depth <= 32 and jsonb_typeof(comp.c) = 'object')
        select row_number() over (), comp.depth, vuln.text_or_null(comp.c -> 'purl'),
               left(nullif(btrim(vuln.text_or_null(comp.c -> 'name')), ''), 1000),
               case when length(btrim(vuln.text_or_null(comp.c -> 'version'))) between 1 and 256
                    then btrim(vuln.text_or_null(comp.c -> 'version')) end,
               case when length(vuln.text_or_null(comp.c -> 'cpe')) <= 1000 then vuln.text_or_null(comp.c -> 'cpe') end,
               left(vuln.text_or_null(comp.c -> 'bom-ref'), 1000),
               case when vuln.text_or_null(comp.c -> 'scope') in ('required', 'optional', 'excluded')
                    then vuln.text_or_null(comp.c -> 'scope') end,
               left(vuln.text_or_null(comp.c #> '{evidence,occurrences,0,location}'), 1000)
        from comp
        where jsonb_typeof(comp.c) = 'object';
    else
        insert into vuln_load (n, depth, purl)
        select e.ordinality, 1, vuln.text_or_null(e.value)
        from jsonb_array_elements(p_doc -> 'packages') with ordinality e;
    end if;
    select count(*), coalesce(max(depth), 0) into total, deepest from vuln_load;
    if deepest > 32 then
        raise exception 'the components of the SBOM are nested more than 32 levels deep' using errcode = 'CMD01';
    end if;
    if total > 50000 then
        raise exception 'the SBOM has more than 50,000 components' using errcode = 'CMD01';
    end if;

    -- 2. Package URLs, in the normal form of vuln.parse_purl. A version longer than 256 characters is not kept.
    update vuln_load t set (ecosystem, namespace, pname, distro, purl_base, scheme, pversion) = (
        select x.ecosystem, x.namespace, x.name, x.distro, x.purl_base, x.scheme,
               case when length(coalesce(x.version, t.version)) <= 256 then coalesce(x.version, t.version) end
        from parse_purl(t.purl) x)
    where t.purl is not null;
    select count(*) into unknown from vuln_load where purl_base is null;

    -- 3. Packages and versions the estate does not have yet (as vuln.add_packages). Each step is its own statement: the
    --    second one sees the rows another transaction added in between.
    insert into package (ecosystem, namespace, name, distro, purl_base, scheme)
    select distinct on (t.purl_base) t.ecosystem, t.namespace, t.pname, t.distro, t.purl_base, t.scheme
    from vuln_load t
    where t.purl_base is not null
    order by t.purl_base
    on conflict do nothing;
    update vuln_load t set package_id = p.id from package p where p.purl_base = t.purl_base;
    insert into package_version (package_id, version, key_rev)
    select distinct t.package_id, t.pversion, 0::smallint
    from vuln_load t
    where t.package_id is not null and t.pversion is not null
    on conflict (package_id, version) do nothing;
    update vuln_load t set package_version_id = v.id
    from package_version v
    where v.package_id = t.package_id and v.version = t.pversion;
    update vuln_load set item_key = case
        when package_version_id is not null then 'v' || package_version_id
        when package_id is not null then 'p' || package_id
        when name is not null then 'n' || md5(jsonb_build_array(name, version)::text) end;

    -- 4. Direct dependencies: what the main component depends on, when the SBOM says.
    main_ref := vuln.text_or_null(p_doc #> '{metadata,component,bom-ref}');
    if p_kind = 'sbom' and main_ref is not null then
        select count(*) > 0, coalesce(array_agg(distinct vuln.text_or_null(d.value))
            filter (where vuln.text_or_null(d.value) is not null),
                                      '{}')
        into has_deps, direct_refs
        from jsonb_array_elements(vuln.array_or_empty(p_doc -> 'dependencies')) e
        left join lateral jsonb_array_elements(vuln.array_or_empty(e.value -> 'dependsOn')) d on true
        where jsonb_typeof(e.value) = 'object' and vuln.text_or_null(e.value -> 'ref') = main_ref;
    end if;

    -- 5. The list, then its items.
    if l.id is null then
        insert into software_list (source_id, record_id, run_id, kind, subject_ci_id, subject_hash_kind, subject_hash,
                                   org_id, subject_name, subject_version, format, spec_version, serial, doc_hash,
                                   item_count, unidentified_count, received_by, change_set_id)
        values (p_source, p_record, p_run, p_kind, p_ci, p_hash_kind, p_hash, p_org,
                left(vuln.text_or_null(p_doc #> '{metadata,component,name}'), 1000),
                case when length(vuln.text_or_null(p_doc #> '{metadata,component,version}')) <= 256
                     then vuln.text_or_null(p_doc #> '{metadata,component,version}') end,
                case when p_kind = 'sbom' then 'CycloneDX' end,
                case when p_kind = 'sbom' then vuln.text_or_null(p_doc -> 'specVersion') end,
                case when length(vuln.text_or_null(p_doc -> 'serialNumber')) <= 200
                    then vuln.text_or_null(p_doc -> 'serialNumber') end,
                v_hash, total, unknown, current_actor(),
                nullif(current_setting('cmdb.change_set_id', true), '')::bigint)
        returning * into l;
        v_result := 'created';
    else
        update software_list set
            record_id = p_record, run_id = p_run, kind = p_kind, org_id = p_org,
            subject_name = left(vuln.text_or_null(p_doc #> '{metadata,component,name}'), 1000),
            subject_version = case when length(vuln.text_or_null(p_doc #> '{metadata,component,version}')) <= 256
                                   then vuln.text_or_null(p_doc #> '{metadata,component,version}') end,
            format = case when p_kind = 'sbom' then 'CycloneDX' end,
            spec_version = case when p_kind = 'sbom' then vuln.text_or_null(p_doc -> 'specVersion') end,
            serial = case when length(vuln.text_or_null(p_doc -> 'serialNumber')) <= 200
                          then vuln.text_or_null(p_doc -> 'serialNumber') end,
            doc_hash = v_hash, item_count = total, unidentified_count = unknown, received_at = now(),
            received_by = current_actor(),
            change_set_id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint
        where id = l.id;
        v_result := 'replaced';
    end if;
    delete from software_item i
    where i.list_id = l.id and not exists (select 1 from vuln_load t where t.item_key = i.item_key);
    insert into software_item (list_id, item_key, package_id, package_version_id, name, version, cpe, direct, scope,
                               location)
    select l.id, t.item_key, min(t.package_id), min(t.package_version_id),
           case when min(t.package_id) is null then min(t.name) end,
           case when min(t.package_id) is null then min(t.version) end,
           min(t.cpe),
           case when has_deps then bool_or(coalesce(t.ref = any (direct_refs), false)) end,
           case when bool_or(t.scope = 'required') then 'required'
                when bool_or(t.scope = 'optional') then 'optional'
                when bool_or(t.scope = 'excluded') then 'excluded' end,
           min(t.location)
    from vuln_load t
    where t.item_key is not null
    group by t.item_key
    on conflict (list_id, item_key) do update set
        cpe = excluded.cpe, direct = excluded.direct, scope = excluded.scope, location = excluded.location
    where (software_item.cpe, software_item.direct, software_item.scope, software_item.location)
          is distinct from (excluded.cpe, excluded.direct, excluded.scope, excluded.location);
    perform refresh_list_ci(l.id);
    return jsonb_build_object('list_id', l.id, 'result', v_result);
end $$;

-- Removes the lists of the records p_records (records a source no longer sends, or that a person chose to ignore).
-- Returns how many.
create function remove_lists(p_records bigint[])
returns int language sql set search_path = vuln, public as $$
    with gone as (delete from software_list where record_id = any (p_records) returning 1)
    select count(*)::int from gone
$$;

-- Published for the recon module: load the software record p (`{record_id, source_id, run_id, type, payload,
-- decision, ci_id, org_id}`) of a push or connector source, as the source. The payload of a record of type `sbom` is
-- `{"subject": ..., "bom": <CycloneDX document>}`, of type `packages` `{"subject": ..., "packages": [purl, ...]}`.
-- The subject is `{"identifiers": {"<kind>": "<value>" or [values]}}` (the one live item, among those the source
-- reads, that holds one of them), or `{"image_digest": "sha256:..."}` or `{"file_sha256": "..."}` (an artifact: the
-- list reaches every item that holds it). A person's decision `link` gives the item; `ignore` removes the list. A
-- software record never creates an item: no item or several items leave the record unmatched or ambiguous, in the
-- review queue (an artifact list is still kept, and reaches the items that get its hash later). On a subject item, the
-- source needs the right to update items of its class and write access to its organization.
-- Returns `{status, result, message, list_id, candidates}`: status for the record (matched, unmatched, ambiguous,
-- suppressed, error), result for the counts of the run (created, replaced, unchanged, unmatched, ambiguous, ignored,
-- error).
create function load_record(p jsonb)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    v_type text := p ->> 'type';
    v_payload jsonb := p -> 'payload';
    v_subject jsonb := p -> 'payload' -> 'subject';
    v_ci uuid;
    v_kind text;
    v_hash text;
    v_org uuid := (p ->> 'org_id')::uuid;
    v_cands uuid[];
    v_bad text;
    c_class smallint;
    c_org uuid;
    c_gone timestamptz;
    done jsonb;
begin
    if p ->> 'decision' = 'ignore' then
        perform remove_lists(array[(p ->> 'record_id')::bigint]);
        return jsonb_build_object('status', 'suppressed', 'result', 'ignored');
    end if;
    if p ->> 'decision' = 'link' and p ->> 'ci_id' is not null then
        v_ci := (p ->> 'ci_id')::uuid;
    elsif jsonb_typeof(v_subject) is distinct from 'object' then
        return jsonb_build_object('status', 'error', 'result', 'error', 'message',
            'the record has no subject: give "identifiers" of the item, or "image_digest" or "file_sha256"');
    elsif v_subject ? 'image_digest' or v_subject ? 'file_sha256' then
        v_kind := case when v_subject ? 'image_digest' then 'image_digest' else 'file_sha256' end;
        select cmdb.normalize_identifier(k.normalize, vuln.text_or_null(v_subject -> v_kind)) into v_hash
        from cmdb.identifier_kind k where k.code = v_kind;
        if v_hash is null
           or (v_kind = 'image_digest' and v_hash !~ '^[a-z0-9]+([.+_-][a-z0-9]+)*:[0-9a-f]{32,128}$')
           or (v_kind = 'file_sha256' and v_hash !~ '^[0-9a-f]{64}$') then
            return jsonb_build_object('status', 'error', 'result', 'error', 'message',
                                      format('the %s of the subject is not valid', v_kind));
        end if;
    elsif jsonb_typeof(v_subject -> 'identifiers') = 'object' then
        with given as (
            select i.key as kind, btrim(v.val) as val
            from jsonb_each(v_subject -> 'identifiers') i
            cross join lateral jsonb_array_elements_text(case jsonb_typeof(i.value) when 'array' then i.value
                                                              else jsonb_build_array(i.value) end) v(val)
            where btrim(v.val) <> '')
        select format('unknown identifier kind "%s"', left(g.kind, 100)) into v_bad
        from given g
        where not exists (select 1 from cmdb.identifier_kind k where k.code = g.kind)
        limit 1;
        if v_bad is not null then
            return jsonb_build_object('status', 'error', 'result', 'error', 'message', v_bad);
        end if;
        with given as (
            select i.key as kind, btrim(v.val) as val
            from jsonb_each(v_subject -> 'identifiers') i
            cross join lateral jsonb_array_elements_text(case jsonb_typeof(i.value) when 'array' then i.value
                                                              else jsonb_build_array(i.value) end) v(val)
            where btrim(v.val) <> '')
        select array_agg(distinct c.id) into v_cands
        from given g
        join cmdb.identifier_kind k on k.code = g.kind
        join cmdb.ci_identifier i on i.kind = g.kind and i.normalized = cmdb.normalize_identifier(k.normalize, g.val)
        join cmdb.ci c on c.id = i.ci_id and c.deleted_at is null;
        if v_cands is null then
            return jsonb_build_object('status', 'unmatched', 'result', 'unmatched', 'message',
                'no item holds the identifiers of the subject; a software list never creates an item');
        elsif cardinality(v_cands) > 1 then
            return jsonb_build_object('status', 'ambiguous', 'result', 'ambiguous', 'candidates', to_jsonb(v_cands),
                'message', format('%s items hold the identifiers of the subject', cardinality(v_cands)));
        end if;
        v_ci := v_cands[1];
    else
        return jsonb_build_object('status', 'error', 'result', 'error', 'message',
            'the subject gives "identifiers" of the item, or "image_digest" or "file_sha256"');
    end if;

    if v_ci is not null then
        select c.class_id, c.org_id, c.deleted_at into c_class, c_org, c_gone from cmdb.ci c where c.id = v_ci;
        if c_class is null or c_gone is not null then
            return jsonb_build_object('status', 'unmatched', 'result', 'unmatched', 'message',
                                      'the item of the record is deleted or unknown');
        end if;
        if not rights.may(c_class, 'update') or not (rights.scope_all() or rights.may_write_org(c_org)) then
            return jsonb_build_object('status', 'error', 'result', 'error', 'candidates', jsonb_build_array(v_ci),
                'message', 'the source may not change this item: it needs the right to update items of its class '
                           'and write access to its organization');
        end if;
        v_org := c_org;
    end if;

    -- One list per source and subject: another record of the source, seen by this run, that already gives the list of
    -- this subject keeps it (no list goes back and forth between two records).
    if exists (select 1 from software_list l
               where l.source_id = (p ->> 'source_id')::smallint and l.record_id <> (p ->> 'record_id')::bigint
                 and (l.subject_ci_id = v_ci or (l.subject_hash_kind = v_kind and l.subject_hash = v_hash))
                 and recon.record_seen(l.record_id, (p ->> 'run_id')::bigint)) then
        return jsonb_build_object('status', 'ambiguous', 'result', 'ambiguous',
                                  'candidates', case when v_ci is not null then jsonb_build_array(v_ci) end,
                                  'message', 'another record of this source gives the software list of this subject');
    end if;
    begin
        done := load_list((p ->> 'source_id')::smallint, (p ->> 'record_id')::bigint, (p ->> 'run_id')::bigint, v_type,
                          case when v_type = 'sbom' then v_payload -> 'bom' else v_payload end, v_ci, v_kind, v_hash,
                          v_org);
    exception when sqlstate 'CMD01' or sqlstate 'CMD03' or insufficient_privilege or check_violation then
        return jsonb_build_object('status', 'error', 'result', 'error',
                                  'message', left('the list cannot be loaded: ' || sqlerrm, 2000));
    end;
    if v_ci is null and not exists (select 1 from list_ci x where x.list_id = (done ->> 'list_id')::bigint) then
        return jsonb_build_object('status', 'unmatched', 'result', done ->> 'result', 'list_id', done -> 'list_id',
            'message', format('no item holds this %s yet: the list is kept, and reaches the items that get it',
                              replace(v_kind, '_', ' ')));
    end if;
    return jsonb_build_object('status', 'matched', 'result', done ->> 'result', 'list_id', done -> 'list_id',
                              'candidates', case when v_ci is not null then jsonb_build_array(v_ci) end);
end $$;

-- The SBOM upload by hand: document p_doc (CycloneDX JSON, 1.4 to 1.6) is the list of the source `sbom-upload` for item
-- p_ci, as a run of that source (recon.add_upload), written as the caller. The caller needs the right to update items
-- of its class and write access to its organization (CMD03); a deleted item takes no SBOM (CMD01). The same document
-- as the list of the item holds changes nothing (no run). Returns the list (vuln.list_json) with `changed`; null when
-- the caller may not read the item (or there is none).
create function upload_sbom(p_ci uuid, p_doc jsonb)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    c_class smallint;
    c_org uuid;
    c_gone timestamptz;
    v_source smallint := (select s.id from recon.source s where s.code = 'sbom-upload');
    l software_list;
    problem text := document_problem('sbom', p_doc);
    up jsonb;
    done jsonb;
begin
    select c.class_id, c.org_id, c.deleted_at into c_class, c_org, c_gone from cmdb.ci c where c.id = p_ci
    for no key update;  -- two uploads on one item wait for each other (one list per source and item)
    if c_class is null then
        return null;
    end if;
    perform rights.check_right(c_class, 'update');
    if not rights.may_write_org(c_org) then
        raise exception 'you have no write access to the organization of this item' using errcode = 'CMD03';
    end if;
    if c_gone is not null then
        raise exception 'the item is deleted: it takes no SBOM' using errcode = 'CMD01';
    end if;
    if problem is not null then
        raise exception '%', problem using errcode = 'CMD01';
    end if;
    select * into l from software_list x where x.source_id = v_source and x.subject_ci_id = p_ci;
    if l.id is not null and l.doc_hash = sha256(convert_to(p_doc::text, 'UTF8')) then
        return list_json(l.id) || jsonb_build_object('changed', false);
    end if;
    up := recon.add_upload('sbom-upload', 'sbom', p_ci::text, p_doc);
    done := load_list(v_source, (up ->> 'record_id')::bigint, (up ->> 'run_id')::bigint, 'sbom', p_doc, p_ci, null,
                      null, c_org);
    return list_json((done ->> 'list_id')::bigint) || jsonb_build_object('changed', true);
end $$;

-- 5. Reading ----------------------------------------------------------------------------------------------------------

-- A list as JSON: its source, subject, document and counts.
create function list_json(p_list bigint)
returns jsonb language sql stable set search_path = vuln, public as $$
    select jsonb_build_object(
        'id', l.id, 'kind', l.kind, 'source', s.code, 'source_label', s.label, 'run_id', l.run_id,
        'subject_ci_id', l.subject_ci_id, 'subject_hash_kind', l.subject_hash_kind, 'subject_hash', l.subject_hash,
        'subject_name', l.subject_name, 'subject_version', l.subject_version, 'format', l.format,
        'spec_version', l.spec_version, 'serial', l.serial, 'item_count', l.item_count,
        'identified_count', l.item_count - l.unidentified_count, 'unidentified_count', l.unidentified_count,
        'received_at', l.received_at, 'received_by', l.received_by)
    from software_list l
    join recon.source s on s.id = l.source_id
    where l.id = p_list
$$;

-- A package as JSON.
create function package_json(p package)
returns jsonb language sql immutable set search_path = vuln, public as $$
    select jsonb_build_object('purl', p.purl_base, 'ecosystem', p.ecosystem, 'namespace', p.namespace,
                              'name', p.name, 'distro', p.distro, 'scheme', p.scheme)
$$;

-- The software of item p_ci, as the caller reads it: the lists that reach it (its own, and those of an artifact it
-- holds), and a page of their items (p_q: a part of the package URL or of the name), identified first, by package and
-- version. Null when the caller may not read the item.
create function ci_software_json(p_ci uuid, p_q text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = vuln, public as $$
    with item as (
        select c.id from cmdb.ci c where c.id = p_ci),
    lists as (
        select l.id
        from list_ci x
        join software_list l on l.id = x.list_id
        where x.ci_id = p_ci and exists (select 1 from item)),
    rows as (
        select i.list_id, i.package_id, i.package_version_id, i.name, i.version, i.direct, i.scope, i.location,
               p.purl_base, p.ecosystem, p.namespace, p.name as pname, v.version as pversion, v.version_key
        from lists s
        join software_item i on i.list_id = s.id
        left join package p on p.id = i.package_id
        left join package_version v on v.id = i.package_version_id
        where p_q is null
           or strpos(lower(coalesce(p.purl_base, i.name)), lower(p_q)) > 0
           or strpos(lower(coalesce(p.name, i.name)), lower(p_q)) > 0),
    page as (
        select r.*
        from rows r
        order by r.purl_base is null, r.purl_base, r.version_key nulls last, r.pversion, r.name, r.version, r.list_id
        limit p_limit offset p_offset)
    select case when exists (select 1 from item) then jsonb_build_object(
        'ci_id', p_ci,
        'lists', (select coalesce(jsonb_agg(list_json(s.id) order by s.id), '[]') from lists s),
        'total', (select count(*) from rows),
        'limit', p_limit, 'offset', p_offset,
        'items', (select coalesce(jsonb_agg(jsonb_build_object(
                      'list_id', g.list_id, 'identified', g.package_id is not null, 'purl', g.purl_base,
                      'ecosystem', g.ecosystem, 'namespace', g.namespace, 'name', coalesce(g.pname, g.name),
                      'version', coalesce(g.pversion, g.version), 'direct', g.direct, 'scope', g.scope,
                      'location', g.location)
                      order by g.purl_base is null, g.purl_base, g.version_key nulls last, g.pversion, g.name,
                               g.version, g.list_id), '[]')
                  from page g)) end
$$;

-- The packages of the estate that the caller sees on at least one item: with the number of their versions and of the
-- items that have them (live items the caller reads). p_q: a part of the package URL; p_ecosystem: one purl type.
-- No package that no list the caller reads holds is listed (ADR 0038).
create function packages_json(p_q text, p_ecosystem text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = vuln, public as $$
    with seen as (
        select i.package_id, i.package_version_id, x.ci_id
        from software_item i
        join list_ci x on x.list_id = i.list_id
        join cmdb.ci c on c.id = x.ci_id and c.deleted_at is null
        where i.package_id is not null),
    found as (
        select p, count(distinct s.package_version_id) as versions, count(distinct s.ci_id) as items
        from seen s
        join package p on p.id = s.package_id
        where (p_q is null or strpos(lower(p.purl_base), lower(p_q)) > 0)
          and (p_ecosystem is null or p.ecosystem = p_ecosystem)
        group by p.id),
    page as (
        select f.* from found f
        order by (f.p).ecosystem, (f.p).namespace, (f.p).name, (f.p).distro
        limit p_limit offset p_offset)
    select jsonb_build_object(
        'total', (select count(*) from found), 'limit', p_limit, 'offset', p_offset,
        'items', (select coalesce(jsonb_agg(package_json(g.p) || jsonb_build_object('versions', g.versions,
                                                                                      'items', g.items)
                                            order by (g.p).ecosystem, (g.p).namespace, (g.p).name, (g.p).distro),
                                   '[]')
                  from page g))
$$;

-- The versions of the package of purl p_purl (its version, qualifiers and subpath do not count) that the caller sees
-- on items, in the order of the scheme of the package (a version it cannot read last, marked `to_check`), each with
-- the number of items. Null when the caller sees the package on no item.
create function versions_json(p_purl text)
returns jsonb language sql stable set search_path = vuln, public as $$
    with pk as (
        select p from package p where p.purl_base = (select x.purl_base from parse_purl(p_purl) x)),
    seen as (
        select i.package_version_id, x.ci_id
        from pk
        join software_item i on i.package_id = (pk.p).id
        join list_ci x on x.list_id = i.list_id
        join cmdb.ci c on c.id = x.ci_id and c.deleted_at is null),
    by_version as (
        select v.version, v.version_key, count(distinct s.ci_id) as items
        from seen s
        join package_version v on v.id = s.package_version_id
        group by v.id)
    select jsonb_build_object(
        'package', package_json(pk.p),
        'items', (select count(distinct s.ci_id) from seen s),
        'no_version_items', (select count(distinct s.ci_id) from seen s where s.package_version_id is null),
        'versions', (select coalesce(jsonb_agg(jsonb_build_object('version', b.version,
            'to_check', b.version_key is null,
                                                                  'items', b.items)
                                               order by b.version_key nulls last, b.version), '[]')
                     from by_version b))
    from pk
    where exists (select 1 from seen)
$$;

-- The items that have the package of purl p_purl, as the caller reads them (live items, joined as the caller), with
-- the version, the source and the list. p_below: only the versions lower than it in the scheme of the package; a
-- version that cannot be compared (no key, or no version) is listed too, marked `to_check`: it is never taken as safe.
-- Without p_below, the version of the purl (if any) must be the version of the item. A p_below the scheme cannot read
-- is refused (CMD01). Null when the caller sees the package on no item.
create function installs_json(p_purl text, p_below text, p_limit int, p_offset int)
returns jsonb language plpgsql stable set search_path = vuln, public as $$
declare
    pk package;
    x record;
    below_key bytea;
    found jsonb;
begin
    select * into x from parse_purl(p_purl);
    select * into pk from package p where p.purl_base = x.purl_base;
    -- A package no item the caller reads has is unknown, before `below` is read: the answer never tells that another
    -- unit has it.
    if pk.id is null
       or not exists (select 1 from software_item i
                      join list_ci y on y.list_id = i.list_id
                      join cmdb.ci c on c.id = y.ci_id and c.deleted_at is null
                      where i.package_id = pk.id) then
        return null;
    end if;
    if p_below is not null then
        below_key := version_key(pk.scheme, btrim(p_below));
        if below_key is null then
            raise exception 'the version "%" cannot be read as a % version', left(p_below, 100), pk.scheme
                using errcode = 'CMD01';
        end if;
    end if;
    with rows as (
        select c.id, c.name, k.code as class_code, k.label as class_label, c.org_id, c.criticality,
               v.version, v.version_key, i.list_id, i.direct, s.code as source, s.label as source_label,
               p_below is not null and v.version_key is null as to_check
        from software_item i
        join list_ci y on y.list_id = i.list_id
        join cmdb.ci c on c.id = y.ci_id and c.deleted_at is null
        join cmdb.ci_class k on k.id = c.class_id
        join software_list l on l.id = i.list_id
        join recon.source s on s.id = l.source_id
        left join package_version v on v.id = i.package_version_id
        where i.package_id = pk.id
          and (below_key is null or v.version_key is null or v.version_key < below_key)
          and (p_below is not null or x.version is null or v.version = x.version)),
    page as (
        select r.* from rows r
        order by r.name, r.id, r.version_key nulls first, r.version, r.list_id
        limit p_limit offset p_offset)
    select jsonb_build_object(
        'package', package_json(pk), 'below', p_below,
        'version', case when p_below is null then x.version end,
        'total', (select count(*) from rows), 'limit', p_limit, 'offset', p_offset,
        'items', (select coalesce(jsonb_agg(jsonb_build_object(
                      'ci', jsonb_build_object('id', g.id, 'name', g.name, 'class_code', g.class_code,
                                               'class_label', g.class_label, 'organization_id', g.org_id,
                                               'organization_name', party.organization_name(g.org_id),
                                               'criticality', g.criticality),
                      'version', g.version, 'to_check', g.to_check, 'list_id', g.list_id, 'direct', g.direct,
                      'source', g.source, 'source_label', g.source_label)
                      order by g.name, g.id, g.version_key nulls first, g.version, g.list_id), '[]')
                  from page g))
    into found;
    return found;
end $$;

-- 6. Who reads and writes ------------------------------------------------------------------------------------------

-- Packages and versions: global rows, as catalog.product_model (ADR 0038). Every role reads them and adds new ones
-- (the loader runs as the caller); nobody but the owner changes or deletes them. The API lists only those that a list
-- the caller reads holds.
grant select, insert on package, package_version to cairn_scoped;
grant usage on sequence package_id_seq, package_version_id_seq to cairn_scoped;
create policy package_read on package for select to cairn_scoped using (true);
create policy package_add on package for insert to cairn_scoped with check (true);
create policy package_version_read on package_version for select to cairn_scoped using (true);
create policy package_version_add on package_version for insert to cairn_scoped with check (true);

-- Lists: of an organization in the read scope, or reaching an item the caller reads (an artifact list of another
-- organization, through list_ci). Written only in the write scope. Their items follow the list.
-- A row of list_ci is readable in the read scope, or when the caller reads its item now: list_ci.org_id is the owner
-- of the item when the list reached it, so an item that moved to the caller's unit brings its software with it (and
-- the next upload on it finds and replaces its list).
grant select, insert, update, delete on software_list, software_item, list_ci to cairn_scoped;
grant usage on sequence software_list_id_seq to cairn_scoped;

alter table list_ci enable row level security;
create policy list_ci_scoped on list_ci to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[])
           or exists (select 1 from cmdb.ci c where c.id = list_ci.ci_id))
    with check (org_id = any ((select rights.read_orgs())::uuid[]));

alter table software_list enable row level security;
create policy software_list_scoped on software_list to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[])
           or exists (select 1 from list_ci x where x.list_id = software_list.id))
    with check (org_id = any ((select rights.write_orgs())::uuid[]));

alter table software_item enable row level security;
create policy software_item_scoped on software_item to cairn_scoped
    using (exists (select 1 from software_list l where l.id = software_item.list_id))
    with check (exists (select 1 from software_list l
                        where l.id = software_item.list_id
                          and l.org_id = any ((select rights.write_orgs())::uuid[])));

-- 7. Records of software lists in a run --------------------------------------------------------------------------

set local search_path = recon, public;

-- Has the applying run p_run software records left to load: records it saw that this run has not loaded yet, or
-- missing records whose grace is over and that the source does not keep (policy `nothing`)? Read by the worker before
-- each record, so a run with no software opens no change set.
create function software_pending(p_run bigint)
returns boolean language sql stable set search_path = recon, public as $$
    select exists (select 1 from run r
                   join source_record x on x.source_id = r.source_id and x.last_seen_run = r.id
                   where r.id = p_run and r.state = 'applying' and x.record_type = any (software_types())
                     and x.processed_run is distinct from r.id)
        or exists (select 1 from run r
                   join run_item i on i.run_id = r.id
                   join source_record x on x.id = i.record_id
                   where r.id = p_run and r.state = 'applying' and x.record_type = any (software_types())
                     and i.missing_policy is not null and i.missing_policy <> 'nothing' and i.result is null)
$$;

-- Load the next software record of the applying run p_run with vuln.load_record, as the source (the job opens a change
-- set of origin `sync`): one record a call (an SBOM may have 50,000 components), every record the run saw once a run
-- (a list of an artifact reaches the items that got its hash since). When none is left, the lists of the missing
-- records whose grace is over go (vuln.remove_lists), in one call; the missing step then marks the records `gone`.
-- Each record keeps its status (matched, unmatched, ambiguous, suppressed, error), its message and its candidates; the
-- run counts them (software_created, software_replaced, software_unchanged, software_unmatched, software_ambiguous,
-- software_ignored, software_error, software_removed). Safe to run again. Returns `{run_id, state, loaded}`.
create function load_software_batch(p_run bigint)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    r run := job_run(p_run);
    s source;
    x source_record;
    done jsonb;
    gone bigint[];
    n int;
begin
    if r.state <> 'applying' then
        return jsonb_build_object('run_id', r.id, 'state', r.state, 'loaded', 0);
    end if;
    select * into s from source where id = r.source_id;
    select * into x from source_record y
    where y.source_id = s.id and y.last_seen_run = r.id and y.record_type = any (software_types())
      and y.processed_run is distinct from r.id
    order by y.id
    limit 1;
    if x.id is not null then
        done := vuln.load_record(jsonb_build_object(
            'record_id', x.id, 'source_id', s.id, 'run_id', r.id, 'type', x.record_type, 'payload', x.payload,
            'decision', x.decision, 'ci_id', case when x.decision = 'link' then x.ci_id end, 'org_id', s.org_id));
        update source_record set
            status = done ->> 'status',
            message = left(done ->> 'message', 2000),
            candidates = array(
                select e::uuid from jsonb_array_elements_text(vuln.array_or_empty(done -> 'candidates')) e),
            processed_run = r.id,
            processed_at = now(),
            dropped_run = null
        where id = x.id;
        update run set counts = counts || jsonb_build_object(
            'software_' || (done ->> 'result'),
            coalesce((counts ->> ('software_' || (done ->> 'result')))::bigint, 0) + 1)
        where id = r.id;
        return jsonb_build_object('run_id', r.id, 'state', r.state, 'loaded', 1);
    end if;

    gone := array(select i.record_id
                  from run_item i
                  join source_record y on y.id = i.record_id
                  where i.run_id = r.id and y.record_type = any (software_types())
                    and i.missing_policy is not null and i.missing_policy <> 'nothing' and i.result is null);
    if cardinality(gone) = 0 then
        return jsonb_build_object('run_id', r.id, 'state', r.state, 'loaded', 0);
    end if;
    n := vuln.remove_lists(gone);
    update run_item set result = 'gone' where run_id = r.id and record_id = any (gone);
    update run set counts = counts || jsonb_build_object(
        'software_removed', coalesce((counts ->> 'software_removed')::bigint, 0) + n)
    where id = r.id;
    return jsonb_build_object('run_id', r.id, 'state', r.state, 'loaded', cardinality(gone));
end $$;
