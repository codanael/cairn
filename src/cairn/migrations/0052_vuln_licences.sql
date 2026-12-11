-- Software inventory and CVEs, step 10: licences (roadmap 5.4, part 2, ADR 0048), in the schemas `cmdb` and `vuln`.
--
-- Two small things, and no licence policy (owner question 8 of the phase 5 design):
--
-- - **A class pack for licence contracts** (ADR 0026 pattern, data only but one check): the class `software_licence`
--   (publisher, kind, metric, quantity, start and end dates, contract reference), two lookup lists, the relationship
--   type `licensed_for` ("covers" / "is covered by licence") from a licence to the items it covers, with no impact,
--   and a product model rule (the software product the licence is for, ADR 0021). A licence is a CI, so it has an
--   owner organization, contacts, documents, history and row level security like any other. No key or secret is
--   stored: the contract reference is the number of a contract or an order. No compliance count is made. One trigger
--   (`ci_4_licence`) refuses an end before the start and a quantity below 1 (CMD01).
-- - **The licences of SBOM components.** The loader keeps, per component of a CycloneDX SBOM, what its `licenses`
--   say (an SPDX id, else an SPDX expression, else a licence name; at most 20, each cut at 200 characters) in the new
--   column `vuln.software_item.licences`. They are tenant data: they follow their list and its policies. The Software
--   page shows the licences of a package as the union of what the lists the caller reads say, and filters by licence
--   (`vuln.licence_matches`: a licence equal to the text, or an SPDX id inside an expression, case not counted);
--   `vuln.licences_json` lists the licences seen, for the filter. The design said "on the package": the package row is
--   global, so a licence written there by one unit would show to every other unit (ADR 0048).
-- - The SBOMs loaded before this migration get their licences here: each list of kind `sbom` whose record still holds
--   the same document (same sha256) and that names `licenses` is loaded again from it, as the owner. Only the
--   licences of its items change; the time and the person of the delivery are kept.
--
-- Replaces (each from its latest definition): vuln.load_list of migration 0049; vuln.ci_software_json and
-- vuln.versions_json of migration 0043. vuln.packages_json of migration 0043 gets a new parameter (p_licence): it is
-- dropped and made again.
--
-- No function here is SECURITY DEFINER: everything runs as the caller. No new extension. No new table.
--
-- Undo: drop the functions vuln.licences_json, vuln.licence_matches and vuln.licences_ok, make vuln.packages_json,
-- vuln.ci_software_json, vuln.versions_json and vuln.load_list again from the migrations named above, drop the column
-- vuln.software_item.licences; delete the items of class `software_licence` (and so their links), then the trigger
-- ci_4_licence and its function, the product model rules, the rules, the relationship type, the attributes, the class
-- and the two lists (unless an administrator made them before).

-- 1. The codes must be free ------------------------------------------------------------------------------------------

set local search_path = cmdb, public;

do $$
begin
    if exists (select 1 from cmdb.ci_class where code = 'software_licence') then
        raise exception 'the class software_licence exists already (cmdb.ci_class), maybe made by an administrator; '
                        'this migration adds it. Delete it (possible while it has no items), then run the migration '
                        'again';
    end if;
    if exists (select 1 from cmdb.rel_type where code = 'licensed_for') then
        raise exception 'the relationship type licensed_for exists already (cmdb.rel_type), maybe made by an '
                        'administrator; this migration adds it. Delete it (possible while it has no links), then run '
                        'the migration again';
    end if;
end $$;

alter table ci_class disable trigger ci_class_9_history;
alter table attr_def disable trigger attr_def_9_history;
alter table rel_type disable trigger rel_type_9_history;
alter table rel_rule disable trigger rel_rule_9_history;

-- 2. Lookup lists ----------------------------------------------------------------------------------------------------

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('licence_kind', 'Licence kind', 'Kinds of software licence contracts')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('subscription', 'Subscription', 10), ('perpetual', 'Perpetual', 20),
             ('support', 'Support and maintenance', 30), ('enterprise_agreement', 'Enterprise agreement', 40),
             ('other', 'Other', 90)) as v(code, label, sort_order)
cross join list;

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('licence_metric', 'Licence metric', 'What a software licence counts')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('named_user', 'Named user', 10), ('concurrent_user', 'Concurrent user', 20), ('device', 'Device', 30),
             ('core', 'Processor core', 40), ('socket', 'Processor socket', 50),
             ('server', 'Server or instance', 60), ('site', 'Site', 70), ('other', 'Other', 90))
     as v(code, label, sort_order)
cross join list;

-- 3. Class and attributes --------------------------------------------------------------------------------------------

insert into ci_class (code, label, parent_id, is_abstract, description)
select 'software_licence', 'Software licence', id, false,
       'A licence contract for software: publisher, kind, quantity and dates. Never a licence key'
from ci_class where code = 'ci';

insert into attr_def (class_id, code, label, data_type, lookup_list_id, help_text)
select c.id, v.code, v.label, v.data_type, l.id, v.help_text
from (values
    ('publisher', 'Publisher', 'string', null::text, 'The company that sells the licence, for example Microsoft'),
    ('licence_kind', 'Kind', 'lookup', 'licence_kind', null::text),
    ('licence_metric', 'Metric', 'lookup', 'licence_metric', 'What the quantity counts'),
    ('licence_quantity', 'Quantity', 'int', null,
     'How many units of the metric the contract gives. Empty when the contract does not count'),
    ('licence_start', 'Start', 'date', null, null),
    ('licence_end', 'End', 'date', null, 'Empty when the licence does not end'),
    ('contract_ref', 'Contract reference', 'string', null,
     'The number of the contract or the order. Never a licence key: Cairn stores no key or secret')
) as v(code, label, data_type, list, help_text)
join ci_class c on c.code = 'software_licence'
left join catalog.lookup_list l on l.code = v.list;

-- 4. Relationship type and rules -------------------------------------------------------------------------------------

-- From the licence to the items it covers. No impact: a licence does not fail with an item, and an item does not fail
-- with its licence in the graph.
insert into rel_type (code, forward_label, reverse_label, is_containment, is_symmetric, impact_flows) values
    ('licensed_for', 'covers', 'is covered by licence', false, false, 'none');

insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, null
from (values ('host'), ('end_user_device'), ('application'), ('application_instance'), ('database_instance'),
             ('software'), ('container_platform'), ('network_device'), ('storage_device')) as v(target)
join rel_type t on t.code = 'licensed_for'
join ci_class s on s.code = 'software_licence'
join ci_class g on g.code = v.target;

-- 5. Product models --------------------------------------------------------------------------------------------------

-- The product a licence is for: a software or an operating system model (ADR 0021).
insert into catalog.class_model_rule (class_id, field, kind)
select k.id, 'product_model', v.kind
from (values ('software'), ('os')) as v(kind)
cross join ci_class k
where k.code = 'software_licence';

alter table ci_class enable trigger ci_class_9_history;
alter table attr_def enable trigger attr_def_9_history;
alter table rel_type enable trigger rel_type_9_history;
alter table rel_rule enable trigger rel_rule_9_history;

-- 6. One check -------------------------------------------------------------------------------------------------------

-- A licence ends on or after its start, and counts at least one unit. Runs after ci_1_validate (name order), which
-- refuses a value that is not of its type, so the values are dates and whole numbers here. Only the attributes of
-- this pack: the codes are its own.
create function trg_ci_licence() returns trigger language plpgsql set search_path = cmdb, public as $$
begin
    if jsonb_typeof(new.attrs -> 'licence_start') = 'string' and jsonb_typeof(new.attrs -> 'licence_end') = 'string'
       and (new.attrs ->> 'licence_end')::date < (new.attrs ->> 'licence_start')::date then
        raise exception 'the end of the licence (%) is before its start (%)',
            new.attrs ->> 'licence_end', new.attrs ->> 'licence_start' using errcode = 'CMD01';
    end if;
    if jsonb_typeof(new.attrs -> 'licence_quantity') = 'number'
       and (new.attrs ->> 'licence_quantity')::numeric < 1 then
        raise exception 'the quantity of a licence is at least 1; leave it empty when the contract does not count'
            using errcode = 'CMD01';
    end if;
    return new;
end $$;
create trigger ci_4_licence before insert or update of attrs on ci
    for each row
    when (new.attrs ?| array['licence_start', 'licence_end', 'licence_quantity'])
    execute function trg_ci_licence();

-- 7. Licences of the components of an SBOM ---------------------------------------------------------------------------

set local search_path = vuln, public;

-- Each licence is a text of 1 to 200 characters.
create function licences_ok(p text[])
returns boolean language sql immutable parallel safe as $$
    select coalesce(bool_and(l is not null and length(l) between 1 and 200), true) from unnest(p) l
$$;

alter table software_item add column licences text[]
    check (licences is null or (cardinality(licences) between 1 and 20 and vuln.licences_ok(licences)));
comment on column software_item.licences is
    'What the SBOM says of the licences of the component: SPDX ids, SPDX expressions or licence names, as given '
    '(at most 20); null when it says nothing';

-- Does one of p_licences name p_licence: equal to it, or an SPDX id inside an expression (`MIT` in
-- `MIT OR Apache-2.0`)? Case does not count. Blank text and the operators of an expression (`OR`, `AND`, `WITH`) name
-- no licence.
create function licence_matches(p_licences text[], p_licence text)
returns boolean language sql immutable parallel safe as $$
    select exists (select 1 from unnest(p_licences) l
                   where lower(btrim(p_licence)) not in ('', 'or', 'and', 'with')
                     and (lower(l) = lower(btrim(p_licence))
                          or lower(btrim(p_licence)) = any (regexp_split_to_array(lower(l), '[[:space:]()]+'))))
$$;

-- Replaces vuln.load_list of migration 0049: each component gives its item the licences of its `licenses` (an SPDX id,
-- else an SPDX expression, else a licence name; at most 20 per component, each cut at 200 characters; the union of
-- the components of the item, at most 20). Otherwise the same.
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
-- - The items of the list are replaced: what the new document no longer has goes, what is new comes, the rest stays.
-- Raises CMD01 with a plain message for a document that cannot be loaded. Returns `{list_id, result}` (result:
-- created, replaced or unchanged).
create or replace function load_list(p_source smallint, p_record bigint, p_run bigint, p_kind text, p_doc jsonb, p_ci uuid,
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
        insert into vuln_load (n, depth, purl, name, version, cpe, ref, scope, location, licences)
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

-- 8. Reading ----------------------------------------------------------------------------------------------------------

-- Replaces vuln.ci_software_json of migration 0043: each component gives its licences (`licences`, null when the SBOM
-- says nothing). Otherwise the same.
-- The software of item p_ci, as the caller reads it: the lists that reach it (its own, and those of an artifact it
-- holds), and a page of their items (p_q: a part of the package URL or of the name), identified first, by package and
-- version. Null when the caller may not read the item.
create or replace function ci_software_json(p_ci uuid, p_q text, p_limit int, p_offset int)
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
               i.licences, p.purl_base, p.ecosystem, p.namespace, p.name as pname, v.version as pversion,
               v.version_key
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
                      'location', g.location, 'licences', to_jsonb(g.licences))
                      order by g.purl_base is null, g.purl_base, g.version_key nulls last, g.pversion, g.name,
                               g.version, g.list_id), '[]')
                  from page g)) end
$$;

-- Replaces vuln.packages_json of migration 0043, with one more parameter (so it is dropped first): p_licence keeps the
-- packages whose components, on the lists the caller reads, name that licence (vuln.licence_matches); each package
-- gives its licences (`licences`: what those lists say, at most 50, in order). Otherwise the same.
-- The packages of the estate that the caller sees on at least one item: with the number of their versions and of the
-- items that have them (live items the caller reads). p_q: a part of the package URL; p_ecosystem: one purl type.
-- No package that no list the caller reads holds is listed (ADR 0038).
drop function packages_json(text, text, int, int);
create function packages_json(p_q text, p_ecosystem text, p_licence text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = vuln, public as $$
    with seen as (
        select i.package_id, i.package_version_id, x.ci_id, i.licences
        from software_item i
        join list_ci x on x.list_id = i.list_id
        join cmdb.ci c on c.id = x.ci_id and c.deleted_at is null
        where i.package_id is not null),
    licence as (
        select s.package_id, (array_agg(distinct l order by l))[1:50] as licences
        from seen s
        cross join unnest(s.licences) l
        group by s.package_id),
    found as (
        select p, count(distinct s.package_version_id) as versions, count(distinct s.ci_id) as items
        from seen s
        join package p on p.id = s.package_id
        where (p_q is null or strpos(lower(p.purl_base), lower(p_q)) > 0)
          and (p_ecosystem is null or p.ecosystem = p_ecosystem)
          and (p_licence is null
               or s.package_id in (select n.package_id from licence n where licence_matches(n.licences, p_licence)))
        group by p.id),
    page as (
        select f.* from found f
        order by (f.p).ecosystem, (f.p).namespace, (f.p).name, (f.p).distro
        limit p_limit offset p_offset)
    select jsonb_build_object(
        'total', (select count(*) from found), 'limit', p_limit, 'offset', p_offset,
        'items', (select coalesce(jsonb_agg(package_json(g.p) || jsonb_build_object(
                                                'versions', g.versions, 'items', g.items,
                                                'licences', coalesce(to_jsonb(n.licences), '[]'))
                                            order by (g.p).ecosystem, (g.p).namespace, (g.p).name, (g.p).distro),
                                   '[]')
                  from page g
                  left join licence n on n.package_id = (g.p).id))
$$;

-- Replaces vuln.versions_json of migration 0043: the package, and each version, give the licences the lists the caller
-- reads name for them (`licences`, at most 50, in order). Otherwise the same.
-- The versions of the package of purl p_purl (its version, qualifiers and subpath do not count) that the caller sees
-- on items, in the order of the scheme of the package (a version it cannot read last, marked `to_check`), each with
-- the number of items. Null when the caller sees the package on no item.
create or replace function versions_json(p_purl text)
returns jsonb language sql stable set search_path = vuln, public as $$
    with pk as (
        select p from package p where p.purl_base = (select x.purl_base from parse_purl(p_purl) x)),
    seen as (
        select i.package_version_id, x.ci_id, i.licences
        from pk
        join software_item i on i.package_id = (pk.p).id
        join list_ci x on x.list_id = i.list_id
        join cmdb.ci c on c.id = x.ci_id and c.deleted_at is null),
    by_version as (
        select v.version, v.version_key, count(distinct s.ci_id) as items,
               (array_agg(distinct l order by l) filter (where l is not null))[1:50] as licences
        from seen s
        join package_version v on v.id = s.package_version_id
        left join lateral unnest(s.licences) l on true
        group by v.id)
    select jsonb_build_object(
        'package', package_json(pk.p),
        'items', (select count(distinct s.ci_id) from seen s),
        'no_version_items', (select count(distinct s.ci_id) from seen s where s.package_version_id is null),
        'licences', (select coalesce(to_jsonb((array_agg(distinct l order by l))[1:50]), '[]')
                     from seen s cross join unnest(s.licences) l),
        'versions', (select coalesce(jsonb_agg(jsonb_build_object('version', b.version,
                                                                  'to_check', b.version_key is null,
                                                                  'items', b.items,
                                                                  'licences', coalesce(to_jsonb(b.licences), '[]'))
                                               order by b.version_key nulls last, b.version), '[]')
                     from by_version b))
    from pk
    where exists (select 1 from seen)
$$;

-- The licences the lists the caller reads name, with how many packages and live items (that the caller reads) have a
-- component with each; most packages first, at most 500. For the filter of the Software page.
create function licences_json()
returns jsonb language sql stable set search_path = vuln, public as $$
    with seen as (
        select i.package_id, x.ci_id, l
        from software_item i
        join list_ci x on x.list_id = i.list_id
        join cmdb.ci c on c.id = x.ci_id and c.deleted_at is null
        cross join unnest(i.licences) l
        where i.package_id is not null and i.licences is not null),
    per as (
        select s.l as licence, count(distinct s.package_id) as packages, count(distinct s.ci_id) as items
        from seen s
        group by s.l)
    select jsonb_build_object(
        'total', (select count(*) from per),
        'items', (select coalesce(jsonb_agg(jsonb_build_object('licence', z.licence, 'packages', z.packages,
                                                               'items', z.items)
                                            order by z.packages desc, z.licence), '[]')
                  from (select * from per order by packages desc, licence limit 500) z))
$$;

-- 9. The SBOMs loaded before this migration -------------------------------------------------------------------------

-- Each list of kind `sbom` whose record still holds the same document (the payload of an upload, or the `bom` of a
-- pushed record) and that names `licenses` is loaded again from it, as the owner: its doc_hash is cleared so that
-- vuln.load_list reads it again. Only the licences of its items change (the same document gives the same items); the
-- time, the person and the change set of the delivery are put back.
do $$
declare
    l record;
begin
    for l in
        select x.id, x.source_id, x.record_id, x.run_id, x.subject_ci_id, x.subject_hash_kind, x.subject_hash,
               x.org_id, x.received_at, x.received_by, x.change_set_id,
               case when sha256(convert_to(r.payload::text, 'UTF8')) = x.doc_hash then r.payload
                    when sha256(convert_to((r.payload -> 'bom')::text, 'UTF8')) = x.doc_hash then r.payload -> 'bom'
               end as doc
        from vuln.software_list x
        join recon.source_record r on r.id = x.record_id
        where x.kind = 'sbom' and strpos(r.payload::text, '"licenses"') > 0
        order by x.id
    loop
        continue when l.doc is null;
        -- A list that cannot be loaded again (a document the loader now refuses, a check that fails) never stops the
        -- migration: it stays as it was, without licences, and gets them with its next delivery.
        begin
            update vuln.software_list set doc_hash = ''::bytea where id = l.id;
            perform vuln.load_list(l.source_id, l.record_id, l.run_id, 'sbom', l.doc, l.subject_ci_id,
                                   l.subject_hash_kind, l.subject_hash, l.org_id);
            update vuln.software_list
            set received_at = l.received_at, received_by = l.received_by, change_set_id = l.change_set_id
            where id = l.id;
        exception when others then
            raise warning 'the licences of software list % were not loaded: %', l.id, sqlerrm;
        end;
    end loop;
end $$;
