-- Phase 9, step 1 (part 3): CycloneDX 1.7 (ADR 0038, brief docs/briefs/p9s1-cyclonedx.md).
--
-- Trivy 0.77.0 writes CycloneDX 1.7. Cairn read 1.4 to 1.6.
-- - `vuln.sbom_versions()`: the versions Cairn reads, in one place. A next version (1.8) is one new definition of
--   this function. The check on `vuln.software_list.spec_version` and `vuln.document_problem` use it.
-- - `vuln.sbom_versions_text()`: the same list in words, for the messages.
-- - `vuln.document_problem` (of migration 0043) says the versions from the function.
-- - `vuln.load_list` (of migration 0052) does not read a component with `isExternal: true` (new in 1.7; a file of 1.4
--   to 1.6 is read as before), nor the components nested in it, except one that says `isExternal: false` itself. It
--   counts what it left out in `vuln.software_list.external_count` (new column; 0 for a list loaded before).
--   `versionRange` (new in 1.7) is never read: the loader reads `version` only. The entries of `licenses` were already
--   read one by one (at most 20, each cut at 200 characters), so a list that mixes names and expressions works.
-- - `vuln.list_json` (of migration 0043) gives `external_count`.
-- A list loaded before this migration keeps its rows: nothing is reloaded.
--
-- Undo: make vuln.document_problem, vuln.load_list and vuln.list_json again from migrations 0043 and 0052, drop the
-- column vuln.software_list.external_count, put the old check back
-- (`spec_version in ('1.4', '1.5', '1.6')`; lists of 1.7 must go first) and drop vuln.sbom_versions_text and vuln.sbom_versions.

set local search_path = vuln, public;

create function sbom_versions()
returns text[] language sql immutable parallel safe as $$
    select array['1.4', '1.5', '1.6', '1.7']
$$;
comment on function sbom_versions() is 'The CycloneDX versions Cairn reads (the Python reader has the same list)';

-- The same, in words: `1.4, 1.5, 1.6 and 1.7`.
create function sbom_versions_text()
returns text language sql immutable parallel safe as $$
    select array_to_string(v[1:cardinality(v) - 1], ', ') || ' and ' || v[cardinality(v)]
    from (select vuln.sbom_versions() as v) x
$$;

alter table software_list drop constraint software_list_spec_version_check;
alter table software_list add constraint software_list_spec_version_check
    check (spec_version = any (vuln.sbom_versions()));

alter table software_list add column external_count int not null default 0 check (external_count >= 0);
comment on column software_list.external_count is
    'Components of the SBOM (nested ones too) left out because they are external (CycloneDX 1.7): not part of the software';

-- Replaces vuln.list_json of migration 0043: gives `external_count`. Otherwise the same.
create or replace function list_json(p_list bigint)
returns jsonb language sql stable set search_path = vuln, public as $$
    select jsonb_build_object(
        'id', l.id, 'kind', l.kind, 'source', s.code, 'source_label', s.label, 'run_id', l.run_id,
        'subject_ci_id', l.subject_ci_id, 'subject_hash_kind', l.subject_hash_kind, 'subject_hash', l.subject_hash,
        'subject_name', l.subject_name, 'subject_version', l.subject_version, 'format', l.format,
        'spec_version', l.spec_version, 'serial', l.serial, 'item_count', l.item_count,
        'identified_count', l.item_count - l.unidentified_count, 'unidentified_count', l.unidentified_count,
        'external_count', l.external_count, 'received_at', l.received_at, 'received_by', l.received_by)
    from software_list l
    join recon.source s on s.id = l.source_id
    where l.id = p_list
$$;

-- Replaces vuln.document_problem of migration 0043: the versions come from vuln.sbom_versions(). Otherwise the same.
-- What is wrong with a document of kind p_kind, in words; null when it can be loaded. An SBOM is a CycloneDX document
-- (JSON) of a version of vuln.sbom_versions(); a package list is `{"packages": [purl, ...]}`. At most 50,000 package
-- URLs. Nested components are counted by vuln.load_list.
create or replace function document_problem(p_kind text, p_doc jsonb)
returns text language sql immutable parallel safe as $$
    select case
        when p_kind = 'sbom' and (jsonb_typeof(p_doc) is distinct from 'object'
                                  or vuln.text_or_null(p_doc -> 'bomFormat') is distinct from 'CycloneDX')
            then 'the file is not a CycloneDX SBOM in JSON'
        when p_kind = 'sbom' and not (vuln.text_or_null(p_doc -> 'specVersion') = any (vuln.sbom_versions()))
            then 'the SBOM is CycloneDX '
                || coalesce(left(vuln.text_or_null(p_doc -> 'specVersion'), 20), 'of no version')
                || ': Cairn reads the versions ' || vuln.sbom_versions_text()
        when p_kind = 'sbom' and vuln.text_or_null(p_doc -> 'specVersion') is null
            then 'the SBOM gives no specVersion: Cairn reads the versions ' || vuln.sbom_versions_text()
        when p_kind = 'sbom' and p_doc ? 'components' and jsonb_typeof(p_doc -> 'components') <> 'array'
            then 'the components of the SBOM are not a list'
        when p_kind = 'packages' and jsonb_typeof(p_doc -> 'packages') is distinct from 'array'
            then 'a package list gives "packages": a list of package URLs'
        when p_kind = 'packages' and jsonb_array_length(p_doc -> 'packages') > 50000
            then 'the package list has more than 50,000 package URLs'
        when p_kind not in ('sbom', 'packages') then 'unknown kind of software list'
    end
$$;

-- Replaces vuln.load_list of migration 0052: external components are not read (see above). Otherwise the same.
-- Load document p_doc (kind `sbom` or `packages`) as the list of source p_source for one subject: the item p_ci, or the
-- artifact with the hash p_hash of kind p_hash_kind. p_record and p_run are the record of recon that holds the
-- document and its run; p_org the owner of the list. Runs as the caller (row level security, the grants of
-- cairn_scoped).
-- - The same document as the list holds (sha256 of the JSON value): nothing changes but the items the list reaches.
-- - Else every component of the SBOM (also nested ones, under `components`, `metadata.component.components`, at most
--   32 levels and 50,000 components) is read: its purl (vuln.parse_purl; the version of the component when the purl
--   has none), name, version, CPE, scope, `bom-ref`, first location and licences. A component whose purl can be read
--   is identified: its package and version are added when the estate does not have them yet. A component without a
--   purl but with a CPE name is the package of its CPE product. A component with neither is kept by name and version,
--   counted as not identified, and never matched. A component with a purl and a CPE name also gets the package of
--   its CPE product (`pkg:cpe/<vendor>/<product>`), in the version of the CPE name, else of the component. The same
--   package version twice in a document is one item. `direct`: the main component (`metadata.component`) depends on
--   it in `dependencies`.
--   CycloneDX 1.7 only: a component with `isExternal: true` is not read, nor the components nested in it (the
--   environment gives it: it is not installed software and gives no exposure). This nested rule is a choice of Cairn
--   (ADR 0038). A nested component with its own `isExternal` that is not `true` (`false`, or not a boolean) is read.
--   The number left out is kept in `external_count`. `versionRange` is never read (only `version`).
--   The entries of `licenses` are read one by one, names and expressions mixed.
-- - The items of the list are replaced: what the new document no longer has goes, what is new comes, the rest stays.
-- Raises CMD01 with a plain message for a document that cannot be loaded. Returns `{list_id, result}` (result:
-- created, replaced or unchanged).
create or replace function load_list(p_source smallint, p_record bigint, p_run bigint, p_kind text, p_doc jsonb, p_ci uuid,
                          p_hash_kind text, p_hash text, p_org uuid)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    l software_list;
    v_17 boolean := vuln.text_or_null(p_doc -> 'specVersion') = '1.7';
    v_hash bytea := sha256(convert_to(p_doc::text, 'UTF8'));
    problem text := document_problem(p_kind, p_doc);
    total int;
    unknown int;
    v_external int := 0;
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
            n                      bigint primary key,
            depth                  int not null,
            purl                   text,
            name                   text,
            version                text,
            cpe                    text,
            ref                    text,
            scope                  text,
            location               text,
            licences               text[],
            ecosystem              text,
            namespace              text,
            pname                  text,
            distro                 text,
            purl_base              text,
            scheme                 text,
            external               boolean not null default false,
            pversion               text,
            package_id             bigint,
            package_version_id     bigint,
            item_key               text,
            c_ecosystem            text,
            c_namespace            text,
            c_name                 text,
            c_distro               text,
            c_purl_base            text,
            c_scheme               text,
            c_version              text,
            cpe_package_id         bigint,
            cpe_package_version_id bigint
        ) on commit drop;
    end if;
    delete from vuln_load;
    if p_kind = 'sbom' then
        insert into vuln_load (n, depth, external, purl, name, version, cpe, ref, scope, location, licences)
        with recursive comp(c, depth, external) as (
            select e.value, 1, v_17 and coalesce(e.value -> 'isExternal' = 'true'::jsonb, false)
            from jsonb_array_elements(vuln.array_or_empty(p_doc -> 'components')
                                      || vuln.array_or_empty(p_doc #> '{metadata,component,components}')) e
            union all
            select e.value, comp.depth + 1,
                   case when e.value -> 'isExternal' is null then comp.external
                        else v_17 and e.value -> 'isExternal' = 'true'::jsonb end
            from comp
            cross join lateral jsonb_array_elements(vuln.array_or_empty(comp.c -> 'components')) e
            where comp.depth <= 32 and jsonb_typeof(comp.c) = 'object')
        select row_number() over (), comp.depth, comp.external, vuln.text_or_null(comp.c -> 'purl'),
               left(nullif(btrim(vuln.text_or_null(comp.c -> 'name')), ''), 1000),
               case when length(btrim(vuln.text_or_null(comp.c -> 'version'))) between 1 and 256
                    then btrim(vuln.text_or_null(comp.c -> 'version')) end,
               case when length(vuln.text_or_null(comp.c -> 'cpe')) <= 1000 then vuln.text_or_null(comp.c -> 'cpe') end,
               left(vuln.text_or_null(comp.c -> 'bom-ref'), 1000),
               case when vuln.text_or_null(comp.c -> 'scope') in ('required', 'optional', 'excluded')
                    then vuln.text_or_null(comp.c -> 'scope') end,
               left(vuln.text_or_null(comp.c #> '{evidence,occurrences,0,location}'), 1000),
               (select array_agg(distinct y.licence order by y.licence)
                from (select left(coalesce(nullif(btrim(vuln.text_or_null(e.value #> '{license,id}')), ''),
                                           nullif(btrim(vuln.text_or_null(e.value -> 'expression')), ''),
                                           nullif(btrim(vuln.text_or_null(e.value #> '{license,name}')), '')),
                                  200) as licence
                      from jsonb_array_elements(vuln.array_or_empty(comp.c -> 'licenses')) e
                      where jsonb_typeof(e.value) = 'object'
                      limit 20) y
                where y.licence is not null)
        from comp
        where jsonb_typeof(comp.c) = 'object';
    else
        insert into vuln_load (n, depth, purl)
        select e.ordinality, 1, vuln.text_or_null(e.value)
        from jsonb_array_elements(p_doc -> 'packages') with ordinality e;
    end if;
    select count(*) filter (where external) into v_external from vuln_load;
    delete from vuln_load where external;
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
    -- A component with a CPE name and no purl that can be read: the package of its CPE product, in the version of the
    -- CPE, else of the component.
    update vuln_load t set (ecosystem, namespace, pname, distro, purl_base, scheme, pversion) = (
        select x.ecosystem, x.namespace, x.name, x.distro, x.purl_base, x.scheme,
               case when length(coalesce(x.version, t.version)) <= 256 then coalesce(x.version, t.version) end
        from parse_purl(cpe_purl(t.cpe)) x)
    where t.purl_base is null and t.cpe is not null and cpe_purl(t.cpe) is not null;
    select count(*) into unknown from vuln_load where purl_base is null;
    -- A component with a purl and a CPE name: the package of its CPE product too, in the version of the CPE name, else
    -- of the component.
    update vuln_load t set (c_ecosystem, c_namespace, c_name, c_distro, c_purl_base, c_scheme, c_version) = (
        select x.ecosystem, x.namespace, x.name, x.distro, x.purl_base, x.scheme,
               case when length(coalesce(x.version, t.pversion)) <= 256 then coalesce(x.version, t.pversion) end
        from parse_purl(cpe_purl(t.cpe)) x)
    where t.purl_base is not null and t.ecosystem <> 'cpe' and t.cpe is not null and cpe_purl(t.cpe) is not null;

    -- 3. Packages and versions the estate does not have yet (as vuln.add_packages). Each step is its own statement: the
    --    second one sees the rows another transaction added in between.
    insert into package (ecosystem, namespace, name, distro, purl_base, scheme)
    select distinct on (u.purl_base) u.ecosystem, u.namespace, u.pname, u.distro, u.purl_base, u.scheme
    from (select t.ecosystem, t.namespace, t.pname, t.distro, t.purl_base, t.scheme
          from vuln_load t
          where t.purl_base is not null
          union all
          select t.c_ecosystem, t.c_namespace, t.c_name, t.c_distro, t.c_purl_base, t.c_scheme
          from vuln_load t
          where t.c_purl_base is not null) u
    order by u.purl_base
    on conflict do nothing;
    update vuln_load t set package_id = p.id from package p where p.purl_base = t.purl_base;
    update vuln_load t set cpe_package_id = p.id from package p where p.purl_base = t.c_purl_base;
    insert into package_version (package_id, version, key_rev)
    select distinct u.package_id, u.version, 0::smallint
    from (select t.package_id, t.pversion as version from vuln_load t
          where t.package_id is not null and t.pversion is not null
          union all
          select t.cpe_package_id, t.c_version from vuln_load t
          where t.cpe_package_id is not null and t.c_version is not null) u
    on conflict (package_id, version) do nothing;
    update vuln_load t set package_version_id = v.id
    from package_version v
    where v.package_id = t.package_id and v.version = t.pversion;
    update vuln_load t set cpe_package_version_id = v.id
    from package_version v
    where v.package_id = t.cpe_package_id and v.version = t.c_version;
    -- A package that has no CPE product gets the one of the first component with a purl and a CPE name, for people
    -- only: it is never matched (ADR 0045). Never changed after (the policy package_cpe).
    update package p set cpe_vendor = c.vendor, cpe_product = c.product
    from (select distinct on (t.package_id) t.package_id, x.vendor, x.product
          from vuln_load t
          cross join lateral parse_cpe(t.cpe) x
          where t.package_id is not null and t.purl is not null and t.cpe is not null and x.product is not null
            and length(x.vendor) <= 200 and length(x.product) <= 200
          order by t.package_id, t.n) c
    where p.id = c.package_id and p.cpe_vendor is null;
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
                                   item_count, unidentified_count, external_count, received_by, change_set_id)
        values (p_source, p_record, p_run, p_kind, p_ci, p_hash_kind, p_hash, p_org,
                left(vuln.text_or_null(p_doc #> '{metadata,component,name}'), 1000),
                case when length(vuln.text_or_null(p_doc #> '{metadata,component,version}')) <= 256
                     then vuln.text_or_null(p_doc #> '{metadata,component,version}') end,
                case when p_kind = 'sbom' then 'CycloneDX' end,
                case when p_kind = 'sbom' then vuln.text_or_null(p_doc -> 'specVersion') end,
                case when length(vuln.text_or_null(p_doc -> 'serialNumber')) <= 200
                    then vuln.text_or_null(p_doc -> 'serialNumber') end,
                v_hash, total, unknown, v_external, current_actor(),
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
            doc_hash = v_hash, item_count = total, unidentified_count = unknown, external_count = v_external,
            received_at = now(),
            received_by = current_actor(),
            change_set_id = nullif(current_setting('cmdb.change_set_id', true), '')::bigint
        where id = l.id;
        v_result := 'replaced';
    end if;
    delete from software_item i
    where i.list_id = l.id and not exists (select 1 from vuln_load t where t.item_key = i.item_key);
    -- The package of the CPE name: of the first component of the item that has one (package and version together).
    insert into software_item (list_id, item_key, package_id, package_version_id, name, version, cpe, direct, scope,
                               location, cpe_package_id, cpe_package_version_id, licences)
    select l.id, t.item_key, min(t.package_id), min(t.package_version_id),
           case when min(t.package_id) is null then min(t.name) end,
           case when min(t.package_id) is null then min(t.version) end,
           min(t.cpe),
           case when has_deps then bool_or(coalesce(t.ref = any (direct_refs), false)) end,
           case when bool_or(t.scope = 'required') then 'required'
                when bool_or(t.scope = 'optional') then 'optional'
                when bool_or(t.scope = 'excluded') then 'excluded' end,
           min(t.location),
           (array_agg(t.cpe_package_id order by t.n) filter (where t.cpe_package_id is not null))[1],
           (array_agg(t.cpe_package_version_id order by t.n) filter (where t.cpe_package_id is not null))[1],
           g.licences
    from vuln_load t
    left join (select z.item_key, (array_agg(distinct x.licence order by x.licence))[1:20] as licences
               from vuln_load z
               cross join unnest(z.licences) x(licence)
               where z.item_key is not null
               group by z.item_key) g on g.item_key = t.item_key
    where t.item_key is not null
    group by t.item_key, g.licences
    on conflict (list_id, item_key) do update set
        cpe = excluded.cpe, direct = excluded.direct, scope = excluded.scope, location = excluded.location,
        cpe_package_id = excluded.cpe_package_id, cpe_package_version_id = excluded.cpe_package_version_id,
        licences = excluded.licences
    where (software_item.cpe, software_item.direct, software_item.scope, software_item.location,
           software_item.cpe_package_id, software_item.cpe_package_version_id, software_item.licences)
          is distinct from (excluded.cpe, excluded.direct, excluded.scope, excluded.location,
                            excluded.cpe_package_id, excluded.cpe_package_version_id, excluded.licences);
    perform refresh_list_ci(l.id);
    return jsonb_build_object('list_id', l.id, 'result', v_result);
end $$;
