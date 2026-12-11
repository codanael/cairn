-- Software inventory and CVEs, step 6: the NVD feed (roadmap 5.2, part 2, ADR 0044), in the schema `vuln`.
--
-- - The feed `nvd` (kind `nvd`): the CVE records of the NVD API 2.0 (pages of `{"vulnerabilities": [{"cve": ...}]}`),
--   in the mirror layout of ADR 0039 (folder `nvd`). It is off until an administrator turns it on, once the mirror job
--   fills the folder (`python -m cairn.vuln.mirror --feeds nvd`).
-- - `vuln.load_nvd(import, docs)`: loads a batch of CVE records (the `cve` objects), as one statement, like
--   `vuln.load_osv`: a record with the same hash, or older than the one loaded, writes nothing; a rejected CVE
--   (`vulnStatus` Rejected) is withdrawn and loses its statements. A record gives the vulnerability its summary (the
--   English description), dates, links and CVSS data, and one statement per CPE product (`vuln.affected` with
--   `cpe_vendor` and `cpe_product`) with its ranges in the scheme `generic` (`vuln.nvd_matches`).
-- - CVSS from NVD (`vuln.nvd_cvss`): a CVSS 3.x metric first, then 4.0, then 2.0; in each, the one of NVD itself
--   (`Primary`) before the one of the CVE numbering authority (`Secondary`). The 3.x score is computed from the vector
--   (`vuln.cvss3_base_score`); the 4.0 and 2.0 scores are the base score NVD gives. `vuln.vulnerability.cvss_feed`
--   says which feed wrote the CVSS data.
-- - Feeds that disagree on the record: NVD writes the summary, the dates and the links of a CVE (OSV no longer does
--   once NVD wrote them), and its CVSS data when it has some; while NVD has none, OSV keeps writing its own. An advisory
--   that only OSV knows keeps its own record. Statements stay per feed: a version is affected when any feed says so.
-- - Matching by CPE: a package with a CPE product (`vuln.package.cpe_vendor`, `cpe_product`) is also matched with the
--   statements of that product, in the scheme `generic`, and the match is less exact (`exact = false`). A package gets
--   a CPE product from an SBOM component that has a purl and a CPE (when the package has none yet), and a component
--   with a CPE but no purl that can be read becomes the package `pkg:cpe/<vendor>/<product>` (ecosystem `cpe`, its CPE
--   product set by a trigger).
-- - Items that are software: an item with an identifier of kind `purl` or `cpe` counts as a list of one package
--   (`vuln.ci_package`), with the version of the identifier, else the attribute `version` of the item. The matcher
--   keeps the table in step with the identifiers at each run (`vuln.sync_ci_packages`).
-- - The status filter `exact` of the CVE pages: only the exposures that are not less exact.
--
-- Replaces (each from its latest definition): vuln.load_list of migration 0043 (CPE of the components);
-- vuln.load_osv, vuln.trg_dirty_statements, vuln.trg_dirty_ranges, vuln.match_versions, vuln.update_exposures,
-- vuln.exposure_json and vuln.ci_vulnerabilities_json of migration 0046; vuln.run_match, vuln.vulnerabilities_json and
-- vuln.vulnerability_exposed_json of migration 0047; the check feed_kind_check of migration 0044.
--
-- Who reads (ADR 0017, docs/data-access.md rule 13): the NVD data goes to the global feed tables of migration 0044.
-- `ci_package` holds data of an organization: row level security with a policy for `cairn_scoped` on
-- `rights.read_orgs()`; only the worker writes it. A scoped caller may set the CPE product of a package that has none
-- (an SBOM upload), never change one. No function here is SECURITY DEFINER. No new extension.
--
-- Undo: turn the feed off; drop the functions vuln.load_nvd, vuln.nvd_*, vuln.cpe_purl, vuln.trg_package_cpe,
-- vuln.trg_dirty_package_cpe, vuln.sync_ci_packages and their triggers; drop the table vuln.ci_package, the index
-- package_cpe, the policy package_cpe and the grant of update on vuln.package; delete the statements, documents and
-- imports of the feed `nvd` and the feed; drop the columns vulnerability.cvss_feed and
-- affected_range.introduced_excluded; create the replaced functions again
-- from the migrations named above (and the check feed_kind_check without `nvd`). Packages of the ecosystem `cpe` and
-- the CPE products of packages can stay.

set local search_path = vuln, public;

-- 1. The feed ---------------------------------------------------------------------------------------------------------

alter table feed drop constraint feed_kind_check;
alter table feed add constraint feed_kind_check check (kind in ('osv', 'kev', 'epss', 'nvd'));

insert into feed (code, label, kind, path, enabled, sort_order) values
    ('nvd', 'NVD (NIST)', 'nvd', 'nvd', false, 5);

alter table vulnerability add column cvss_feed text references feed on delete set null;
comment on column vulnerability.cvss_feed is
    'The feed that wrote the CVSS vector, score and severity: NVD when it has a metric, else OSV';
update vulnerability set cvss_feed = record_feed where cvss_vector is not null and record_feed is not null;

-- NVD gives lower bounds that exclude their version (`versionStartExcluding`).
alter table affected_range add column introduced_excluded boolean not null default false;
comment on column affected_range.introduced_excluded is
    'The range starts after `introduced`, not with it (NVD `versionStartExcluding`)';

-- 2. Packages with a CPE product --------------------------------------------------------------------------------------

-- Matching looks up the packages of a CPE product.
create index package_cpe on package (cpe_vendor, cpe_product) where cpe_product is not null;

-- The purl of the package of a CPE name: `pkg:cpe/<vendor>/<product>@<version>` (no version when the CPE gives none,
-- `*` or `-`). Null when the text is not a CPE name, or its vendor or product is longer than 200 characters.
create function vuln.cpe_purl(p_cpe text) returns text
language sql immutable strict parallel safe as $$
    select 'pkg:cpe/' || vuln.percent_encode(x.vendor) || '/' || vuln.percent_encode(x.product)
           || coalesce('@' || vuln.percent_encode(x.version), '')
    from vuln.parse_cpe(p_cpe) x
    where x.product is not null and length(x.vendor) <= 200 and length(x.product) <= 200
$$;

-- A package of the ecosystem `cpe` is a CPE product: its namespace is the vendor, its name the product.
create function vuln.trg_package_cpe() returns trigger
language plpgsql as $$
begin
    if new.ecosystem = 'cpe' and new.namespace <> '' and strpos(new.namespace, '/') = 0
       and length(new.namespace) <= 200 and length(new.name) <= 200 then
        new.cpe_vendor := lower(new.namespace collate "C");
        new.cpe_product := lower(new.name collate "C");
    end if;
    return new;
end $$;

create trigger package_cpe before insert on package
for each row execute function vuln.trg_package_cpe();

-- A package that gets a CPE product (an SBOM) is matched again.
create function trg_dirty_package_cpe() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    insert into vuln.dirty (package_id)
    select n.id
    from changed n
    join old_rows o on o.id = n.id
    where (n.cpe_vendor, n.cpe_product) is distinct from (o.cpe_vendor, o.cpe_product);
    return null;
end $$;

create trigger package_cpe_dirty after update on package
referencing old table as old_rows new table as changed for each statement execute function trg_dirty_package_cpe();

-- A scoped caller (an SBOM upload) may give a package that has no CPE product one, vendor and product together;
-- never change or clear one.
grant update (cpe_vendor, cpe_product) on package to cairn_scoped;
create policy package_cpe on package for update to cairn_scoped
    using (cpe_vendor is null and cpe_product is null)
    with check (cpe_vendor is not null and cpe_product is not null);

-- 3. Items that are software ------------------------------------------------------------------------------------------

create table ci_package (
    ci_id              uuid not null references cmdb.ci on delete cascade,
    kind               text not null check (kind in ('purl', 'cpe')),
    identifier         text not null check (identifier <> '' and length(identifier) <= 500),
    package_id         bigint not null references package,
    package_version_id bigint references package_version,
    org_id             uuid not null,  -- the organization of the item; a party.organization_info
    primary key (ci_id, kind, identifier),
    check (package_version_id is null or package_id is not null)
);
comment on table ci_package is
    'An item that is itself software: the package (and version) of its purl or cpe identifier, a list of one';
comment on column ci_package.identifier is 'The identifier as it compares (cmdb.ci_identifier.normalized)';
comment on column ci_package.package_version_id is
    'The version of the identifier, else of the attribute `version` of the item; null when neither gives one';
create index ci_package_package on ci_package (package_id, package_version_id);
create index ci_package_version on ci_package (package_version_id);

alter table ci_package enable row level security;
grant select on ci_package to cairn_scoped;
create policy ci_package_read on ci_package for select to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[]));

-- Puts in ci_package the packages of the identifiers of kind `purl` and `cpe` of the items that are not deleted, as
-- the matcher (the owner) runs it at the start of each run: the packages and versions the estate does not have are
-- added, the rows that changed are replaced, and their items are noted in vuln.dirty, so that this run matches them.
-- The version is the one of the identifier, else the attribute `version` of the item (a text of 1 to 256
-- characters). An identifier that cannot be read is left out. Returns how many items changed.
create function sync_ci_packages()
returns int language plpgsql set search_path = vuln, public as $$
declare
    n int;
begin
    create temp table if not exists vuln_ci_ident (
        ci_id uuid, org_id uuid, kind text, identifier text, ecosystem text, namespace text, pname text,
        distro text, purl_base text, scheme text, pversion text, package_id bigint, package_version_id bigint)
        on commit drop;
    truncate vuln_ci_ident;
    insert into vuln_ci_ident (ci_id, org_id, kind, identifier, ecosystem, namespace, pname, distro, purl_base,
                               scheme, pversion)
    select i.ci_id, c.org_id, i.kind, i.normalized, x.ecosystem, x.namespace, x.name, x.distro, x.purl_base, x.scheme,
           case when x.version is not null then case when length(x.version) <= 256 then x.version end
                when jsonb_typeof(c.attrs -> 'version') = 'string'
                     and length(btrim(c.attrs ->> 'version')) between 1 and 256
                then btrim(c.attrs ->> 'version') end
    from cmdb.ci_identifier i
    join cmdb.ci c on c.id = i.ci_id and c.deleted_at is null
    cross join lateral parse_purl(case when i.kind = 'purl' then i.value else cpe_purl(i.normalized) end) x
    where i.kind in ('purl', 'cpe') and length(i.normalized) <= 500 and x.purl_base is not null;

    insert into package (ecosystem, namespace, name, distro, purl_base, scheme)
    select distinct on (t.purl_base) t.ecosystem, t.namespace, t.pname, t.distro, t.purl_base, t.scheme
    from vuln_ci_ident t
    order by t.purl_base
    on conflict do nothing;
    update vuln_ci_ident t set package_id = p.id from package p where p.purl_base = t.purl_base;
    insert into package_version (package_id, version, key_rev)
    select distinct t.package_id, t.pversion, 0::smallint
    from vuln_ci_ident t
    where t.pversion is not null
    on conflict (package_id, version) do nothing;
    update vuln_ci_ident t set package_version_id = v.id
    from package_version v
    where v.package_id = t.package_id and v.version = t.pversion;

    create temp table if not exists vuln_ci_changed (ci_id uuid) on commit drop;
    truncate vuln_ci_changed;
    -- Two statements: a row whose package or version changed is deleted first, then added again.
    with gone as (
        delete from ci_package p
        where not exists (select 1 from vuln_ci_ident t
                          where t.ci_id = p.ci_id and t.kind = p.kind and t.identifier = p.identifier
                            and t.package_id = p.package_id
                            and t.package_version_id is not distinct from p.package_version_id)
        returning p.ci_id)
    insert into vuln_ci_changed select g.ci_id from gone g;
    with added as (
        insert into ci_package as p (ci_id, kind, identifier, package_id, package_version_id, org_id)
        select t.ci_id, t.kind, t.identifier, t.package_id, t.package_version_id, t.org_id
        from vuln_ci_ident t
        on conflict (ci_id, kind, identifier) do update set org_id = excluded.org_id
        where p.org_id is distinct from excluded.org_id
        returning p.ci_id)
    insert into vuln_ci_changed select a.ci_id from added a;
    insert into dirty (ci_id) select distinct c.ci_id from vuln_ci_changed c;
    get diagnostics n = row_count;
    return n;
end $$;

-- 4. Reading NVD records ----------------------------------------------------------------------------------------------
--
-- These helpers never raise an error: a value they cannot read gives null (or no row). They do not set a search_path
-- (they are called once per record) and name every object with its schema.

-- A time of NVD: `2021-12-10T10:15:09.143`, in UTC when it gives no zone. Null for anything else.
create function vuln.nvd_ts(p text) returns timestamptz
language sql stable strict parallel safe as $$
    select vuln.ts_or_null(case when p ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,9})?)?$'
                                then p || 'Z' else p end)
$$;

-- The head of an NVD record (the `cve` object of the API 2.0): its CVE id, its last modified time, whether NVD
-- rejected it, and the sha256 of its JSON value. `problem` says in words why it cannot be loaded.
create function vuln.nvd_head(
    d jsonb, out doc_key text, out modified timestamptz, out withdrawn boolean, out hash bytea, out problem text)
language plpgsql stable parallel safe as $$
begin
    if jsonb_typeof(d) is distinct from 'object' then
        problem := 'the record is not a JSON object';
        return;
    end if;
    doc_key := vuln.vuln_code(vuln.text_or_null(d -> 'id'));
    if doc_key is null or doc_key not like 'CVE-%' then
        doc_key := null;
        problem := 'the record has no CVE id that can be read';
        return;
    end if;
    modified := vuln.nvd_ts(vuln.text_or_null(d -> 'lastModified'));
    if modified is null then
        problem := 'the record has no last modified time that can be read';
        return;
    end if;
    withdrawn := vuln.text_or_null(d -> 'vulnStatus') = 'Rejected';
    hash := sha256(convert_to(d::text, 'UTF8'));
end $$;

-- The summary of an NVD record: its first English description (else its first one), at most 4,000 characters.
create function vuln.nvd_summary(d jsonb) returns text
language sql immutable parallel safe as $$
    select left(s.v, 4000)
    from (select nullif(btrim(vuln.text_or_null(x.e -> 'value')), '') v, x.o,
                 vuln.text_or_null(x.e -> 'lang') = 'en' as en
          from jsonb_array_elements(vuln.array_or_empty(d -> 'descriptions')) with ordinality x(e, o)
          where x.o <= 50 and jsonb_typeof(x.e) = 'object') s
    where s.v is not null
    order by s.en desc nulls last, s.o
    limit 1
$$;

-- The reference links of an NVD record: at most 20, http or https, at most 2,000 characters each; the type is the
-- first tag NVD gives (`Vendor Advisory`, `Patch`).
create function vuln.nvd_links(d jsonb) returns jsonb
language sql immutable parallel safe as $$
    select coalesce(jsonb_agg(jsonb_build_object('type', l.t, 'url', l.u) order by l.o), '[]')
    from (select x.o, left(vuln.text_or_null(case when jsonb_typeof(x.e -> 'tags') = 'array' then x.e -> 'tags' -> 0
                                                end), 50) t,
                 vuln.text_or_null(x.e -> 'url') u
          from jsonb_array_elements(vuln.array_or_empty(d -> 'references')) with ordinality x(e, o)
          where x.o <= 1000 and jsonb_typeof(x.e) = 'object' and vuln.text_or_null(x.e -> 'url') ~ '^https?://[^ ]+$'
            and length(vuln.text_or_null(x.e -> 'url')) <= 2000
          order by x.o
          limit 20) l
$$;

-- The CVSS data of an NVD record (`metrics`): the vector, the base score and the severity of one metric. A CVSS 3.x
-- metric first (3.1 before 3.0), then 4.0, then 2.0; for the same version, the one of NVD itself (`type` Primary)
-- before the one of the CVE numbering authority (Secondary), then the first given. A 3.x score is computed from the
-- vector (vuln.cvss3_base_score: a vector it cannot read is left out) and its severity is the rating of that score;
-- a 4.0 or 2.0 score is the base score NVD gives (a number from 0 to 10), its severity the one NVD gives, else the
-- rating of the score. All null when the record has no metric that can be read.
create function vuln.nvd_cvss(d jsonb, out vector text, out score numeric, out severity text)
language sql immutable parallel safe as $$
    with m as (
        select k.grp, k.minor, x.o, x.e, vuln.text_or_null(x.e -> 'cvssData' -> 'vectorString') as vec,
               vuln.text_or_null(x.e -> 'type') = 'Primary' as primary_one,
               case when jsonb_typeof(x.e -> 'cvssData' -> 'baseScore') = 'number'
                    then (x.e -> 'cvssData' ->> 'baseScore')::numeric end as given,
               lower(coalesce(vuln.text_or_null(x.e -> 'cvssData' -> 'baseSeverity'),
                              vuln.text_or_null(x.e -> 'baseSeverity')) collate "C") as given_severity
        from (values ('cvssMetricV31', 1, 1), ('cvssMetricV30', 1, 2), ('cvssMetricV40', 2, 1),
                     ('cvssMetricV2', 3, 1)) k(name, grp, minor)
        cross join lateral jsonb_array_elements(
            vuln.array_or_empty(case when jsonb_typeof(d) = 'object' and jsonb_typeof(d -> 'metrics') = 'object'
                                     then d -> 'metrics' -> k.name end)) with ordinality x(e, o)
        where x.o <= 20 and jsonb_typeof(x.e) = 'object' and jsonb_typeof(x.e -> 'cvssData') = 'object'),
    scored as (
        select m.*,
               case when m.grp = 1 then vuln.cvss3_base_score(m.vec)
                    when m.given between 0 and 10 then round(m.given, 1) end as s
        from m
        where length(m.vec) <= 200
          and ((m.grp = 1 and m.vec ~ '^CVSS:3\.[01]/')
               or (m.grp = 2 and m.vec ~ '^CVSS:4\.0(/[A-Za-z]{1,3}:[A-Za-z])+$')
               or (m.grp = 3 and m.vec ~ '^(AV:[LAN]/AC:[HML]/Au:[MSN]/C:[NPC]/I:[NPC]/A:[NPC])(/[A-Za-z]{1,3}:[A-Za-z]{1,3})*$')))
    select s.vec, s.s,
           case when s.grp <> 1 and s.given_severity in ('critical', 'high', 'medium', 'low', 'none')
                then s.given_severity else vuln.cvss_severity(s.s) end
    from scored s
    where s.s is not null
    order by s.grp, s.primary_one desc nulls last, s.minor, s.o
    limit 1
$$;

-- What an NVD record says is affected: each `cpeMatch` of its `configurations` that is `vulnerable` (and not in a
-- node or configuration that is negated), as a CPE product and one interval of versions in the scheme `generic`:
-- - a CPE name with a version (`cpe:2.3:a:apache:log4j:2.14.1:...`): that version only (its update, `sp1`, is not
--   read: the safe side);
-- - else (`*`, `-`, or a version longer than 256 characters): from `versionStartIncluding`, or from after
--   `versionStartExcluding` (`introduced_excluded`), to before `versionEndExcluding`, or up to and with
--   `versionEndIncluding`; no bound given is every version.
-- The other parts of a configuration (the platform an application runs on, `vulnerable` false) are left out: a
-- match by CPE is less exact. A bound longer than 256 characters is left out (a wider interval). At most 200
-- configurations of 200 nodes, and 10,000 matches in all.
create function vuln.nvd_matches(d jsonb)
returns table (vendor text, product text, introduced text, introduced_excluded boolean, fixed text,
               last_affected text)
language sql immutable parallel safe as $$
    select distinct x.vendor, x.product,
           case when x.version is not null then x.version else coalesce(x.start_in, x.start_ex) end,
           x.version is null and x.start_in is null and x.start_ex is not null,
           case when x.version is null then x.end_ex end,
           case when x.version is not null then x.version when x.end_ex is null then x.end_in end
    from (
        select p.vendor, p.product,
               case when length(p.version) <= 256 then p.version end as version,
               b.start_in, b.start_ex, b.end_in, b.end_ex
        from jsonb_array_elements(vuln.array_or_empty(case when jsonb_typeof(d) = 'object'
                                                           then d -> 'configurations' end)) with ordinality c(c, co)
        cross join lateral jsonb_array_elements(vuln.array_or_empty(case when jsonb_typeof(c.c) = 'object'
                                                                         then c.c -> 'nodes' end))
            with ordinality n(n, no)
        cross join lateral jsonb_array_elements(vuln.array_or_empty(case when jsonb_typeof(n.n) = 'object'
                                                                         then n.n -> 'cpeMatch' end))
            with ordinality m(m, mo)
        cross join lateral vuln.parse_cpe(vuln.text_or_null(case when jsonb_typeof(m.m) = 'object'
                                                                 then m.m -> 'criteria' end)) p
        cross join lateral (
            select case when length(t.si) between 1 and 256 then t.si end as start_in,
                   case when length(t.se) between 1 and 256 then t.se end as start_ex,
                   case when length(t.ei) between 1 and 256 then t.ei end as end_in,
                   case when length(t.ee) between 1 and 256 then t.ee end as end_ex
            from (select vuln.text_or_null(m.m -> 'versionStartIncluding') si,
                         vuln.text_or_null(m.m -> 'versionStartExcluding') se,
                         vuln.text_or_null(m.m -> 'versionEndIncluding') ei,
                         vuln.text_or_null(m.m -> 'versionEndExcluding') ee) t) b
        where c.co <= 200 and n.no <= 200 and m.mo <= 10000
          and (c.c -> 'negate') is distinct from 'true'::jsonb and (n.n -> 'negate') is distinct from 'true'::jsonb
          and m.m -> 'vulnerable' = 'true'::jsonb
          and p.product is not null and length(p.vendor) <= 200 and length(p.product) <= 200
        order by c.co, n.no, m.mo
        limit 10000) x
$$;

-- 5. The NVD loader ---------------------------------------------------------------------------------------------------

-- Loads a batch of NVD records (a JSON array of `cve` objects of the API 2.0, at most a few thousand) for import
-- p_import, as one statement, the way vuln.load_osv loads OSV documents:
-- - a record that cannot be read (not an object, no CVE id, no last modified time) is counted as failed and noted;
-- - the same CVE twice in the batch: the last one counts;
-- - a record with the same hash as before, or older than the one loaded, is unchanged and writes nothing;
-- - else its vulnerability gets the summary, dates and links of the record (NVD writes them over what OSV wrote), and
--   its CVSS data when the record has a metric (vuln.nvd_cvss; else the CVSS data of OSV stay); its statements (one
--   per CPE product, with the intervals of vuln.nvd_matches) are replaced;
-- - a rejected record (vulnStatus `Rejected`) is withdrawn: it loses its statements, and a vulnerability that only
--   withdrawn documents name is marked withdrawn (and no longer when a document names it again). A rejected CVE that
--   Cairn does not know is not added.
-- Fields Cairn does not read are ignored. Returns the counts `{new, changed, unchanged, withdrawn, failed}`.
create function load_nvd(p_import bigint, p_docs jsonb)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    imp         feed_import := running_import(p_import);
    v_todo      jsonb;
    v_bad       jsonb;
    v_old       bigint[];
    n_same      int;
    n_new       int;
    n_changed   int;
    n_withdrawn int;
begin
    if jsonb_typeof(p_docs) is distinct from 'array' then
        raise exception 'a batch of documents is a JSON array' using errcode = 'CMD01';
    end if;

    -- 1. The head of each record, and what changed.
    with h as (
        select o.ord, o.d, x.doc_key, x.modified, x.withdrawn, x.hash, x.problem
        from jsonb_array_elements(p_docs) with ordinality o(d, ord)
        cross join lateral vuln.nvd_head(o.d) x
    ), good as (
        select distinct on (h.doc_key) h.* from h where h.problem is null order by h.doc_key, h.ord desc
    ), cls as (
        select g.*, f.doc_key is null as is_new, coalesce(f.withdrawn, false) as was_withdrawn,
               coalesce(f.hash = g.hash or f.modified > g.modified, false) as same
        from good g
        left join feed_doc f on f.feed = imp.feed and f.doc_key = g.doc_key
    )
    select (select coalesce(jsonb_agg(jsonb_build_object(
                       'key', coalesce(h.doc_key, left(vuln.text_or_null(case when jsonb_typeof(h.d) = 'object'
                                                                             then h.d -> 'id' end), 200)),
                       'problem', h.problem) order by h.ord), '[]')
            from h where h.problem is not null),
           (select coalesce(jsonb_agg(jsonb_build_object(
                       'doc_key', c.doc_key, 'doc', c.d, 'modified', c.modified, 'withdrawn', c.withdrawn,
                       'hash', encode(c.hash, 'hex'), 'is_new', c.is_new, 'was_withdrawn', c.was_withdrawn)), '[]')
            from cls c where not c.same),
           (select count(*) from cls where cls.same)
    into v_bad, v_todo, n_same;

    if jsonb_array_length(v_todo) > 0 then
        -- 2. The vulnerabilities these records named before.
        select coalesce(array_agg(distinct u.id), '{}') into v_old
        from jsonb_to_recordset(v_todo) t(doc_key text)
        join feed_doc f on f.feed = imp.feed and f.doc_key = t.doc_key
        cross join lateral unnest(f.vuln_ids) u(id);

        -- 3. The vulnerabilities of live records. NVD writes the record fields (a field the record does not give keeps
        -- its value), and the CVSS fields when it has a metric.
        insert into vulnerability as v (code, summary, published, modified, cvss_vector, cvss_score, severity, links,
                                        record_feed, cvss_feed)
        select t.doc_key, vuln.nvd_summary(t.doc), vuln.nvd_ts(vuln.text_or_null(t.doc -> 'published')), t.modified,
               s.vector, s.score, s.severity, vuln.nvd_links(t.doc), imp.feed,
               case when s.vector is not null then imp.feed end
        from jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb, modified timestamptz, withdrawn boolean)
        cross join lateral vuln.nvd_cvss(t.doc) s
        where not t.withdrawn
        on conflict (code) do update set
            summary = coalesce(excluded.summary, v.summary),
            published = coalesce(excluded.published, v.published),
            modified = excluded.modified,
            links = case when excluded.links = '[]' then v.links else excluded.links end,
            record_feed = excluded.record_feed,
            cvss_vector = coalesce(excluded.cvss_vector, v.cvss_vector),
            cvss_score = case when excluded.cvss_vector is not null then excluded.cvss_score else v.cvss_score end,
            severity = case when excluded.cvss_vector is not null then excluded.severity else v.severity end,
            cvss_feed = coalesce(excluded.cvss_feed, v.cvss_feed)
        where (v.summary, v.published, v.modified, v.links, v.record_feed, v.cvss_vector, v.cvss_score, v.severity,
               v.cvss_feed)
              is distinct from (coalesce(excluded.summary, v.summary), coalesce(excluded.published, v.published),
                                excluded.modified,
                                case when excluded.links = '[]' then v.links else excluded.links end,
                                excluded.record_feed, coalesce(excluded.cvss_vector, v.cvss_vector),
                                case when excluded.cvss_vector is not null then excluded.cvss_score
                                     else v.cvss_score end,
                                case when excluded.cvss_vector is not null then excluded.severity else v.severity end,
                                coalesce(excluded.cvss_feed, v.cvss_feed));

        -- 4. The documents. A rejected one keeps the vulnerabilities it named, so that they can be marked.
        insert into feed_doc as f (feed, doc_key, modified, hash, withdrawn, vuln_ids, import_id, seen_at)
        select imp.feed, t.doc_key, t.modified, decode(t.hash, 'hex'), t.withdrawn,
               array(select distinct u.id
                     from unnest(case when t.withdrawn then coalesce(o.vuln_ids, '{}') else '{}' end
                                 || coalesce((select array_agg(v.id) from vulnerability v where v.code = t.doc_key),
                                             '{}')) u(id)
                     order by u.id),
               p_import, now()
        from jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb, modified timestamptz, withdrawn boolean, hash text)
        left join feed_doc o on o.feed = imp.feed and o.doc_key = t.doc_key
        on conflict (feed, doc_key) do update set
            modified = excluded.modified, hash = excluded.hash, withdrawn = excluded.withdrawn,
            vuln_ids = excluded.vuln_ids, import_id = excluded.import_id, seen_at = excluded.seen_at;

        -- 5. The statements of these records are replaced: one per CPE product, with its intervals.
        delete from affected a
        using jsonb_to_recordset(v_todo) t(doc_key text)
        where a.feed = imp.feed and a.doc_key = t.doc_key;

        with matched as materialized (
            select t.doc_key, v.id as vuln_id, m.vendor, m.product, m.introduced, m.introduced_excluded, m.fixed,
                   m.last_affected
            from jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb, withdrawn boolean)
            join vulnerability v on v.code = t.doc_key
            cross join lateral vuln.nvd_matches(t.doc) m
            where not t.withdrawn),
        ins as (
            insert into affected (vuln_id, feed, doc_key, entry_no, scheme, cpe_vendor, cpe_product)
            select p.vuln_id, imp.feed, p.doc_key,
                   (row_number() over (partition by p.doc_key order by p.vendor, p.product))::int, 'generic',
                   p.vendor, p.product
            from (select distinct m.doc_key, m.vuln_id, m.vendor, m.product from matched m) p
            returning affected.id, affected.doc_key, affected.cpe_vendor, affected.cpe_product)
        insert into affected_range (affected_id, scheme, introduced, introduced_excluded, fixed, last_affected,
                                    key_rev, readable)
        select i.id, 'generic', m.introduced, m.introduced_excluded, m.fixed, m.last_affected, 0, false
        from ins i
        join matched m on m.doc_key = i.doc_key and m.vendor = i.cpe_vendor and m.product = i.cpe_product;

        -- 6. Withdrawn: named by withdrawn documents only.
        update vulnerability v set withdrawn = w.flag
        from (select u.id,
                     exists (select 1 from feed_doc f where f.vuln_ids @> array[u.id] and f.withdrawn)
                     and not exists (select 1 from feed_doc f where f.vuln_ids @> array[u.id] and not f.withdrawn) flag
              from (select unnest(v_old) id
                    union
                    select unnest(f.vuln_ids)
                    from feed_doc f
                    join jsonb_to_recordset(v_todo) t(doc_key text) on f.feed = imp.feed and f.doc_key = t.doc_key) u
             ) w
        where v.id = w.id and v.withdrawn is distinct from w.flag;
    end if;

    select count(*) filter (where t.withdrawn and not t.was_withdrawn),
           count(*) filter (where t.is_new and not t.withdrawn),
           count(*) filter (where not t.is_new and not (t.withdrawn and not t.was_withdrawn))
    into n_withdrawn, n_new, n_changed
    from jsonb_to_recordset(v_todo) t(is_new boolean, withdrawn boolean, was_withdrawn boolean);

    perform note_batch(p_import, n_new, n_changed, n_same, n_withdrawn, v_bad);
    return jsonb_build_object('new', n_new, 'changed', n_changed, 'unchanged', n_same, 'withdrawn', n_withdrawn,
                              'failed', jsonb_array_length(v_bad));
end $$;

-- 6. Matching by CPE --------------------------------------------------------------------------------------------------

-- The statements of the feeds that name package p_package: by its identity (ecosystem, namespace, name and distro),
-- and by its CPE product when it has one (the statements of NVD, whose `name` is null).
create function vuln.package_statements(p_package bigint) returns setof vuln.affected
language sql stable parallel safe as $$
    select a.*
    from vuln.package p
    join vuln.affected a on a.ecosystem = p.ecosystem and a.namespace = p.namespace and a.name = p.name
                        and a.distro = p.distro
    where p.id = p_package
    union all
    select a.*
    from vuln.package p
    join vuln.affected a on a.cpe_vendor = p.cpe_vendor and a.cpe_product = p.cpe_product and a.name is null
    where p.id = p_package and p.cpe_product is not null
$$;

-- What changed, versions, exposures and their reading, with the statements of CPE products: the functions replaced.

-- Replaces vuln.trg_dirty_statements of migration 0046: also the packages of the CPE product a statement names.
-- Statements of a feed added or removed: the packages of the estate they name.
create or replace function trg_dirty_statements() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    insert into vuln.dirty (package_id)
    select distinct p.id
    from changed a
    join vuln.package p on p.ecosystem = a.ecosystem and p.namespace = a.namespace and p.name = a.name
                       and p.distro = a.distro
    where a.name is not null
    union
    select p.id
    from (select distinct a.cpe_vendor, a.cpe_product from changed a where a.cpe_product is not null) a
    join vuln.package p on p.cpe_vendor = a.cpe_vendor and p.cpe_product = a.cpe_product;
    return null;
end $$;

-- Replaces vuln.trg_dirty_ranges of migration 0046: also the packages of the CPE product a statement names.
-- Ranges whose keys were computed again (vuln.refresh_range_keys): the packages of their statements.
create or replace function trg_dirty_ranges() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    insert into vuln.dirty (package_id)
    select p.id
    from (select distinct r.affected_id from changed r) r
    join vuln.affected a on a.id = r.affected_id
    join vuln.package p on p.ecosystem = a.ecosystem and p.namespace = a.namespace and p.name = a.name
                       and p.distro = a.distro
    union
    select p.id
    from (select distinct r.affected_id from changed r) r
    join vuln.affected a on a.id = r.affected_id and a.name is null
    join vuln.package p on p.cpe_vendor = a.cpe_vendor and p.cpe_product = a.cpe_product;
    return null;
end $$;

-- Replaces vuln.match_versions of migration 0046: a package with a CPE product is also matched with the statements
-- of that product (NVD), and such a match is less exact (`exact` false); a range whose `introduced` is excluded
-- (NVD `versionStartExcluding`) does not hold that version. Otherwise the same.
-- Matches every version of the packages in the work table vuln_todo_package with the statements of the feeds that
-- name the package (same ecosystem, namespace, name and distro), and replaces their rows in version_match. For each
-- version, statement and range: the key of the version in the scheme of the range (the stored key when it is the
-- scheme of the package); the version is in the range when its key is at or above `introduced`, below `fixed` and at
-- or below `last_affected` (above `introduced` when it is excluded). Per version, vulnerability and feed:
-- - `affected` when a range of an `affected` statement holds it;
-- - else `to_check` when an `affected` statement cannot say: the version has no key in the scheme of a range, a
--   range cannot be read, or the statement has no range at all. Never "safe";
-- - else `not_affected` when a `not_affected` statement holds it (or has no range: the whole package);
-- - else no row: the feed does not name this version.
-- `fixed_version` is the lowest `fixed` of the ranges that hold (or may hold) the version, in the scheme of the
-- package. Puts the versions whose answer changed in the work table vuln_changed_version. Returns how many.
create or replace function match_versions()
returns int language plpgsql set search_path = vuln, public as $$
declare
    n int;
begin
    truncate vuln_new_match;
    insert into vuln_new_match (package_version_id, vuln_id, feed, affected_id, result, exact, fixed_version,
                                fixed_key)
    with statement as (
        select p.id as package_id, p.scheme as pscheme, a.id as affected_id, a.vuln_id, a.feed, a.status,
               false as by_cpe
        from vuln_todo_package t
        join package p on p.id = t.package_id
        join affected a on a.ecosystem = p.ecosystem and a.namespace = p.namespace and a.name = p.name
                       and a.distro = p.distro
        union all
        select p.id, p.scheme, a.id, a.vuln_id, a.feed, a.status, true
        from vuln_todo_package t
        join package p on p.id = t.package_id and p.cpe_product is not null
        join affected a on a.cpe_vendor = p.cpe_vendor and a.cpe_product = p.cpe_product and a.name is null),
    per_range as (
        select v.id as package_version_id, s.vuln_id, s.feed, s.status, s.affected_id, s.pscheme, s.by_cpe,
               r.id as range_id,
               r.scheme, r.fixed, r.fixed_key,
               case when r.id is null or not r.readable or k.vk is null then null
                    else (r.introduced_key is null or k.vk > r.introduced_key
                          or (k.vk = r.introduced_key and not r.introduced_excluded))
                         and (r.fixed_key is null or k.vk < r.fixed_key)
                         and (r.last_key is null or k.vk <= r.last_key) end as hit
        from statement s
        join package_version v on v.package_id = s.package_id
        left join affected_range r on r.affected_id = s.affected_id
        cross join lateral (
            select case when r.scheme = s.pscheme then v.version_key else vuln.version_key(r.scheme, v.version) end
                       as vk) k),
    decided as (
        select g.package_version_id, g.vuln_id, g.feed,
               case when bool_or(g.status = 'affected' and g.hit) then 'affected'
                    when bool_or(g.status = 'affected' and g.hit is null) then 'to_check'
                    when bool_or(g.status = 'not_affected' and (g.hit or g.range_id is null)) then 'not_affected'
               end as result,
               coalesce(min(g.affected_id) filter (where g.status = 'affected' and g.hit),
                        min(g.affected_id) filter (where g.status = 'affected' and g.hit is null),
                        min(g.affected_id) filter (where g.status = 'not_affected')) as affected_id,
               bool_and(g.pscheme <> 'generic' and not g.by_cpe) as exact,
               (array_agg(g.fixed order by g.fixed_key)
                    filter (where g.status = 'affected' and g.hit is not false and g.fixed_key is not null
                              and g.scheme = g.pscheme))[1] as fixed_version,
               (array_agg(g.fixed_key order by g.fixed_key)
                    filter (where g.status = 'affected' and g.hit is not false and g.fixed_key is not null
                              and g.scheme = g.pscheme))[1] as fixed_key
        from per_range g
        group by g.package_version_id, g.vuln_id, g.feed)
    select d.package_version_id, d.vuln_id, d.feed, d.affected_id, d.result, d.exact, d.fixed_version, d.fixed_key
    from decided d
    where d.result is not null;

    -- The versions whose answer changes (a row added, removed, or another result, flag or fixed version).
    truncate vuln_changed_version;
    insert into vuln_changed_version (package_version_id)
    with old_rows as (
        select m.package_version_id, m.vuln_id, m.feed, m.result, m.exact, m.fixed_version
        from vuln_todo_package t
        join package_version v on v.package_id = t.package_id
        join version_match m on m.package_version_id = v.id),
    new_rows as (
        select n.package_version_id, n.vuln_id, n.feed, n.result, n.exact, n.fixed_version from vuln_new_match n),
    diff as (
        (select * from old_rows except select * from new_rows)
        union all
        (select * from new_rows except select * from old_rows))
    select distinct d.package_version_id from diff d;
    get diagnostics n = row_count;

    delete from version_match m
    using vuln_todo_package t, package_version v
    where v.package_id = t.package_id and m.package_version_id = v.id
      and not exists (select 1 from vuln_new_match n
                      where n.package_version_id = m.package_version_id and n.vuln_id = m.vuln_id
                        and n.feed = m.feed);
    insert into version_match as m (package_version_id, vuln_id, feed, affected_id, result, exact, fixed_version,
                                    fixed_key)
    select n.package_version_id, n.vuln_id, n.feed, n.affected_id, n.result, n.exact, n.fixed_version, n.fixed_key
    from vuln_new_match n
    on conflict (package_version_id, vuln_id, feed) do update set
        affected_id = excluded.affected_id, result = excluded.result, exact = excluded.exact,
        fixed_version = excluded.fixed_version, fixed_key = excluded.fixed_key, matched_at = now()
    where (m.affected_id, m.result, m.exact, m.fixed_version, m.fixed_key)
          is distinct from (excluded.affected_id, excluded.result, excluded.exact, excluded.fixed_version,
                            excluded.fixed_key);
    return n;
end $$;

-- Replaces vuln.update_exposures of migration 0046: an item is also exposed through the package of its purl or cpe
-- identifier (ci_package, a list of one), and a package with no version is `to_check` for the statements of its
-- CPE product too. Otherwise the same.
-- Opens and closes the exposures of the items in the work table vuln_todo_ci (`inventory`: the software of the item
-- changed in this run). An item has a vulnerability when a list that reaches it (list_ci) holds a version that a feed
-- says is `affected` or `to_check` (version_match), or holds the package with no version while a feed names the
-- package (`to_check`). Retired, disposed and deleted items have none. Then:
-- - an open exposure that is no longer wanted is closed, with its reason: `item_gone` (the item is retired, disposed
--   or deleted); `feed` (the software of the item did not change: the feed did); `fixed` (the item still has a
--   package the vulnerability names, in another version); `list_gone` (no list reaches the item any more, and it has
--   no purl or cpe identifier); else
--   `removed`;
-- - an open exposure that stays gets the flags and the organization of now;
-- - a wanted pair with no open exposure opens a new period.
-- Returns `{opened, closed, updated}`.
create or replace function update_exposures()
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    n_open int;
    n_closed int;
    n_updated int;
begin
    truncate vuln_want;
    insert into vuln_want (ci_id, vuln_id, org_id, to_check, exact)
    with live as (
        select t.ci_id, c.org_id
        from vuln_todo_ci t
        join cmdb.ci c on c.id = t.ci_id and c.deleted_at is null
        join cmdb.lifecycle_state s on s.code = c.lifecycle and not s.is_obsolete),
    reason as (
        select l.ci_id, m.vuln_id, m.result = 'to_check' as to_check, m.exact
        from live l
        join list_ci x on x.ci_id = l.ci_id
        join software_item i on i.list_id = x.list_id
        join version_match m on m.package_version_id = i.package_version_id
        where m.result in ('affected', 'to_check')
        union all
        select l.ci_id, m.vuln_id, m.result = 'to_check', m.exact
        from live l
        join ci_package x on x.ci_id = l.ci_id
        join version_match m on m.package_version_id = x.package_version_id
        where m.result in ('affected', 'to_check')
        union all
        select l.ci_id, a.vuln_id, true, p.scheme <> 'generic' and a.name is not null
        from live l
        join (select x.ci_id, i.package_id
              from list_ci x
              join software_item i on i.list_id = x.list_id and i.package_version_id is null and i.package_id is not null
              union all
              select x.ci_id, x.package_id from ci_package x where x.package_version_id is null) z on z.ci_id = l.ci_id
        join package p on p.id = z.package_id
        cross join lateral package_statements(p.id) a
        where a.status = 'affected')
    select r.ci_id, r.vuln_id, l.org_id, bool_and(r.to_check), bool_or(r.exact)
    from reason r
    join live l on l.ci_id = r.ci_id
    group by r.ci_id, r.vuln_id, l.org_id;
    analyze vuln_want;

    with closing as (
        select e.id,
               case when c.id is null or c.deleted_at is not null or s.is_obsolete then 'item_gone'
                    when not t.inventory then 'feed'
                    when exists (select 1
                                 from (select i.package_id
                                       from list_ci x
                                       join software_item i on i.list_id = x.list_id
                                       where x.ci_id = e.ci_id and i.package_id is not null
                                       union
                                       select x.package_id from ci_package x where x.ci_id = e.ci_id) k
                                 cross join lateral package_statements(k.package_id) a
                                 where a.vuln_id = e.vuln_id) then 'fixed'
                    when not exists (select 1 from list_ci x where x.ci_id = e.ci_id)
                         and not exists (select 1 from ci_package x where x.ci_id = e.ci_id) then 'list_gone'
                    else 'removed' end as reason
        from vuln_todo_ci t
        join exposure e on e.ci_id = t.ci_id and e.closed_at is null
        left join cmdb.ci c on c.id = e.ci_id
        left join cmdb.lifecycle_state s on s.code = c.lifecycle
        where not exists (select 1 from vuln_want w where w.ci_id = e.ci_id and w.vuln_id = e.vuln_id))
    update exposure e set closed_at = greatest(now(), e.opened_at), close_reason = k.reason
    from closing k
    where e.id = k.id;
    get diagnostics n_closed = row_count;

    update exposure e set to_check = w.to_check, exact = w.exact, org_id = w.org_id
    from vuln_want w
    where e.ci_id = w.ci_id and e.vuln_id = w.vuln_id and e.closed_at is null
      and (e.to_check, e.exact, e.org_id) is distinct from (w.to_check, w.exact, w.org_id);
    get diagnostics n_updated = row_count;

    insert into exposure (ci_id, vuln_id, org_id, to_check, exact)
    select w.ci_id, w.vuln_id, w.org_id, w.to_check, w.exact
    from vuln_want w
    on conflict (ci_id, vuln_id) where closed_at is null do nothing;  -- the open ones (partial unique index)
    get diagnostics n_open = row_count;
    return jsonb_build_object('opened', n_open, 'closed', n_closed, 'updated', n_updated);
end $$;

-- Replaces vuln.exposure_json of migration 0046: the reasons also name the package of a purl or cpe identifier of
-- the item (source `identifier`, no list), and the statements of the CPE product of a package with no version.
-- Otherwise the same.
-- An exposure as JSON, read as the caller: the vulnerability (with its EPSS score), the period, and, while it is open,
-- why: each version (or package with no version) of a list that reaches the item and that a feed names, with the
-- feed, the result and the first fixed version.
create or replace function exposure_json(e exposure)
returns jsonb language sql stable set search_path = vuln, public as $$
    select jsonb_build_object(
        'id', e.id, 'opened_at', e.opened_at, 'closed_at', e.closed_at, 'close_reason', e.close_reason,
        'to_check', e.to_check, 'exact', e.exact,
        'vulnerability', (
            select jsonb_build_object(
                'code', v.code, 'summary', v.summary, 'severity', v.severity, 'cvss_score', v.cvss_score,
                'cvss_vector', v.cvss_vector, 'published', v.published, 'withdrawn', v.withdrawn,
                'kev_added', v.kev_added, 'kev_due', v.kev_due, 'kev_ransomware', v.kev_ransomware,
                'epss_score', p.score, 'epss_percentile', p.percentile)
            from vulnerability v
            left join epss p on p.code = v.code
            where v.id = e.vuln_id),
        'reasons', case when e.closed_at is null then (
            select coalesce(jsonb_agg(jsonb_build_object(
                       'purl', r.purl_base, 'version', r.version, 'result', r.result, 'feed', r.feed,
                       'fixed_version', r.fixed_version, 'exact', r.exact, 'list_id', r.list_id,
                       'source', r.source, 'source_label', r.source_label)
                       order by r.purl_base, r.version_key nulls first, r.version, r.feed, r.list_id), '[]')
            from (
                select p.purl_base, pv.version, pv.version_key, m.result, m.feed, m.fixed_version, m.exact, x.list_id,
                       s.code as source, s.label as source_label
                from list_ci x
                join software_item i on i.list_id = x.list_id
                join package_version pv on pv.id = i.package_version_id
                join package p on p.id = pv.package_id
                join version_match m on m.package_version_id = pv.id and m.vuln_id = e.vuln_id
                join software_list l on l.id = x.list_id
                join recon.source s on s.id = l.source_id
                where x.ci_id = e.ci_id and m.result in ('affected', 'to_check')
                union all
                select p.purl_base, pv.version, pv.version_key, m.result, m.feed, m.fixed_version, m.exact, null,
                       'identifier', case x.kind when 'cpe' then 'CPE identifier of the item'
                                                 else 'Package URL identifier of the item' end
                from ci_package x
                join package_version pv on pv.id = x.package_version_id
                join package p on p.id = pv.package_id
                join version_match m on m.package_version_id = pv.id and m.vuln_id = e.vuln_id
                where x.ci_id = e.ci_id and m.result in ('affected', 'to_check')
                union all
                select distinct on (z.list_id, p.id, a.feed) p.purl_base, null, null, 'to_check', a.feed, null,
                       p.scheme <> 'generic' and a.name is not null, z.list_id, z.source, z.source_label
                from (select x.list_id, i.package_id, s.code as source, s.label as source_label
                      from list_ci x
                      join software_item i on i.list_id = x.list_id and i.package_version_id is null
                      join software_list l on l.id = x.list_id
                      join recon.source s on s.id = l.source_id
                      where x.ci_id = e.ci_id
                      union all
                      select null, x.package_id, 'identifier',
                             case x.kind when 'cpe' then 'CPE identifier of the item'
                                         else 'Package URL identifier of the item' end
                      from ci_package x
                      where x.ci_id = e.ci_id and x.package_version_id is null) z
                join package p on p.id = z.package_id
                cross join lateral package_statements(p.id) a
                where a.status = 'affected' and a.vuln_id = e.vuln_id) r) else '[]'::jsonb end)
$$;

-- Replaces vuln.ci_vulnerabilities_json of migration 0046: the date of the data of NVD too. Otherwise the same.
-- The vulnerabilities of item p_ci, as the caller reads them: its exposures (p_state: `open`, `closed` or `all`) and,
-- with p_dependencies, those of every item it depends on (cmdb.depends_on_set_full, the reviewed walk of the full
-- graph, joined to cmdb.ci as the caller: an item of another organization is only counted in `hidden_dependencies`,
-- never named, and its exposures are not read). Known exploited first, then by EPSS, CVSS, nearest item and id. With
-- the counts of open exposures and of those to check, and the date of the data of each feed. Null when the caller
-- may not read the item.
-- No JIT: the walk is estimated at 1,000 items, which made the planner compile this small read (0.5 s).
create or replace function ci_vulnerabilities_json(p_ci uuid, p_dependencies boolean, p_state text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
    with item as (
        select c.id from cmdb.ci c where c.id = p_ci),
    walk as materialized (
        select d.ci_id, d.depth
        from cmdb.depends_on_set_full(array[p_ci], 10) d
        where p_dependencies and exists (select 1 from item)),
    shown as (
        select i.id as ci_id, 0 as depth from item i
        union all
        select w.ci_id, w.depth from walk w join cmdb.ci c on c.id = w.ci_id),
    -- Item by item (lateral, kept apart by `offset 0`): the index exposure_ci, whatever the number of exposures.
    rows as (
        select x.e, s.depth, x.kev_added, x.epss, x.cvss_score
        from shown s
        cross join lateral (
            select e, v.kev_added, p.score as epss, v.cvss_score
            from exposure e
            join vulnerability v on v.id = e.vuln_id
            left join epss p on p.code = v.code
            where e.ci_id = s.ci_id and (p_state = 'all' or (p_state = 'open') = (e.closed_at is null))
            offset 0) x),
    page as (
        select r.* from rows r
        order by (r.e).closed_at is not null, r.kev_added is null, r.epss desc nulls last, r.cvss_score desc nulls last,
                 r.depth, (r.e).closed_at desc, (r.e).id
        limit p_limit offset p_offset)
    select case when exists (select 1 from item) then jsonb_build_object(
        'ci_id', p_ci, 'dependencies', p_dependencies, 'state', p_state,
        'hidden_dependencies', case when p_dependencies
                                    then (select count(*) from walk) - (select count(*) from shown where depth > 0)
                                    else 0 end,
        'open', (select count(*) from rows r where (r.e).closed_at is null),
        'to_check', (select count(*) from rows r where (r.e).closed_at is null and (r.e).to_check),
        'total', (select count(*) from rows), 'limit', p_limit, 'offset', p_offset,
        'feeds', (select coalesce(jsonb_agg(jsonb_build_object('code', f.code, 'label', f.label,
                                                               'data_date', f.data_date)
                                            order by f.sort_order, f.code), '[]')
                  from feed f where f.enabled and f.kind in ('osv', 'nvd')),
        'items', (select coalesce(jsonb_agg(exposure_json(g.e) || jsonb_build_object(
                      'depth', g.depth,
                      'ci', (select jsonb_build_object('id', c.id, 'name', c.name, 'class_code', k.code,
                                                       'class_label', k.label, 'organization_id', c.org_id,
                                                       'organization_name', party.organization_name(c.org_id),
                                                       'criticality', c.criticality)
                             from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id where c.id = (g.e).ci_id))
                      order by (g.e).closed_at is not null, g.kev_added is null, g.epss desc nulls last,
                               g.cvss_score desc nulls last, g.depth, (g.e).closed_at desc, (g.e).id), '[]')
                  from page g)) end
$$;

-- Replaces vuln.run_match of migration 0047: it first puts the packages of the purl and cpe identifiers of items in
-- ci_package (vuln.sync_ci_packages), and the items of ci_package are taken like the items of lists. Otherwise the
-- same.
-- The matcher (job vuln.match, run by the worker as the owner, in one transaction). One runs at a time (an advisory
-- lock of the transaction). It takes the rows of vuln.dirty, then:
-- 1. matches the versions of the dirty packages (vuln.match_versions); with p_full, of every package;
-- 2. updates the exposures (vuln.update_exposures) of the items whose software changed (dirty items, the items of
--    dirty lists), of the items that hold a version whose answer changed or a dirty package with no version, of the
--    items with an open exposure that are gone or moved to another organization, of the items with a list whose row
--    changed since the last run; with p_full, of every item with a list or an open exposure.
-- With p_full this is the weekly check: on tables that are right, every count but `packages` and `items` is 0.
-- Returns `{packages, versions_changed, items, opened, closed, updated}`.
create or replace function run_match(p_full boolean)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    n_versions int;
    n_packages int;
    n_items int;
    since timestamptz;
    done jsonb;
begin
    perform pg_advisory_xact_lock(7466340466911453186);  -- one matcher at a time ("vuln.match")
    create temp table if not exists vuln_taken (package_id bigint, ci_id uuid, list_id bigint) on commit drop;
    create temp table if not exists vuln_todo_package (package_id bigint primary key) on commit drop;
    create temp table if not exists vuln_todo_ci (ci_id uuid primary key, inventory boolean not null) on commit drop;
    create temp table if not exists vuln_new_match (
        package_version_id bigint, vuln_id bigint, feed text, affected_id bigint, result text, exact boolean,
        fixed_version text, fixed_key bytea) on commit drop;
    create temp table if not exists vuln_changed_version (package_version_id bigint primary key) on commit drop;
    create temp table if not exists vuln_want (
        ci_id uuid, vuln_id bigint, org_id uuid, to_check boolean, exact boolean, primary key (ci_id, vuln_id))
        on commit drop;
    truncate vuln_taken, vuln_todo_package, vuln_todo_ci;

    perform sync_ci_packages();  -- its changes go to dirty, taken now
    with taken as (delete from dirty returning package_id, ci_id, list_id)
    insert into vuln_taken select * from taken;

    insert into vuln_todo_package (package_id)
    select p.id from package p
    where p_full or p.id in (select t.package_id from vuln_taken t where t.package_id is not null)
    on conflict do nothing;
    get diagnostics n_packages = row_count;
    analyze vuln_todo_package;
    n_versions := match_versions();

    -- The items whose software changed.
    insert into vuln_todo_ci (ci_id, inventory)
    select t.ci_id, true from vuln_taken t where t.ci_id is not null
    union
    select x.ci_id, true from vuln_taken t join list_ci x on x.list_id = t.list_id
    on conflict do nothing;
    -- The items that hold a version whose answer changed, or a dirty package with no version.
    insert into vuln_todo_ci (ci_id, inventory)
    select distinct x.ci_id, false
    from vuln_changed_version v
    join software_item i on i.package_version_id = v.package_version_id
    join list_ci x on x.list_id = i.list_id
    union
    select distinct x.ci_id, false
    from vuln_todo_package t
    join software_item i on i.package_id = t.package_id and i.package_version_id is null
    join list_ci x on x.list_id = i.list_id
    union
    select x.ci_id, false
    from vuln_changed_version v
    join ci_package x on x.package_version_id = v.package_version_id
    union
    select x.ci_id, false
    from vuln_todo_package t
    join ci_package x on x.package_id = t.package_id and x.package_version_id is null
    on conflict do nothing;
    -- The items with an open exposure that are gone or moved; with p_full, every item with a list or an exposure.
    insert into vuln_todo_ci (ci_id, inventory)
    select distinct e.ci_id, false
    from exposure e
    left join cmdb.ci c on c.id = e.ci_id
    left join cmdb.lifecycle_state s on s.code = c.lifecycle
    where e.closed_at is null
      and (p_full or c.id is null or c.deleted_at is not null or s.is_obsolete or c.org_id <> e.org_id)
    on conflict do nothing;
    if p_full then
        insert into vuln_todo_ci (ci_id, inventory)
        select x.ci_id, false from list_ci x
        union
        select x.ci_id, false from ci_package x
        on conflict do nothing;
    else
        -- The items with a list whose row changed since the last run (with the margin): an item that comes back.
        select m.items_seen_at - interval '15 minutes' into since from match_mark m where m.id;
        insert into vuln_todo_ci (ci_id, inventory)
        select x.ci_id, false
        from (select l.ci_id from list_ci l union select p.ci_id from ci_package p) x
        join cmdb.ci c on c.id = x.ci_id
        where since is null or c.updated_at >= since
        on conflict do nothing;
    end if;
    update match_mark set items_seen_at = now() where id;
    select count(*) into n_items from vuln_todo_ci;
    analyze vuln_todo_ci;

    done := update_exposures();
    return jsonb_build_object('packages', n_packages, 'versions_changed', n_versions, 'items', n_items) || done;
end $$;

-- Replaces vuln.vulnerabilities_json of migration 0047: the status `exact` keeps only the exposures that are not less exact (not
-- only matches by CPE or in the scheme generic). Otherwise the same.
-- The vulnerabilities with an open exposure that the caller reads, ranked (ADR 0043, owner question 2):
-- 1. known exploited (in the CISA KEV list) first;
-- 2. then the highest business criticality reached: for each exposed item, the highest criticality among the items
--    its failure impacts, in the organizations the caller reads (ci_reach, through its policy), and the item itself;
-- 3. then the EPSS score, 4. the CVSS score, 5. the number of exposed items; then the code.
-- Each row has what explains its place (`kev_added`, `reach_criticality`, `service_criticality`, `epss_score`,
-- `cvss_score`, `items`), never a computed score.
-- Filters (each null for none): p_orgs, the organizations of the exposed items (already with their subtree);
-- p_severity; p_kev (only known exploited); p_criticality (a reach of at least this level); p_class (the class of the
-- exposed item, with its subclasses); p_status (`all`, `affected`: not to check, `to_check`); p_q (a part of the code,
-- of an alias or of the summary). The counts follow every filter. Exposures and items are read as the caller: an item
-- the caller may not read is not there, and its reach is not counted. No JIT: the plan is a few joins and one
-- aggregate, and compiling it took longer than running it.
create or replace function vulnerabilities_json(p_orgs uuid[], p_severity text, p_kev boolean, p_criticality text, p_class text,
                                     p_status text, p_q text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
    with open_exposure as materialized (
        select e.ci_id, e.vuln_id, e.to_check, c.criticality
        from exposure e
        join cmdb.ci c on c.id = e.ci_id and c.deleted_at is null
        where e.closed_at is null
          and (p_orgs is null or c.org_id = any (p_orgs))
          and (p_class is null or cmdb.class_under(c.class_id, p_class))
          and (coalesce(p_status, 'all') = 'all' or (p_status = 'exact' and e.exact)
               or (p_status in ('affected', 'to_check') and e.to_check = (p_status = 'to_check')))),
    -- The reach of each exposed item, in the organizations the caller reads (the policy of ci_reach), and the item
    -- itself (also before the worker computed its rows).
    item_reach as materialized (
        select i.ci_id,
               greatest(coalesce(max(r.crit_rank), 0), coalesce(cmdb.criticality_rank(i.criticality), 0)) as crit,
               coalesce(max(r.service_rank), 0) as service, min(r.computed_at) as computed_at
        from (select distinct o.ci_id, o.criticality from open_exposure o) i
        left join ci_reach r on r.ci_id = i.ci_id
        group by i.ci_id, i.criticality),
    by_vuln as (
        select o.vuln_id, count(*) as items, count(*) filter (where o.to_check) as to_check, max(i.crit) as crit,
               max(i.service) as service
        from open_exposure o
        join item_reach i on i.ci_id = o.ci_id
        group by o.vuln_id),
    ranked as materialized (
        select b.vuln_id, b.items, b.to_check, b.crit, b.service, v.code, v.summary, v.severity, v.cvss_score,
               v.published, v.withdrawn, v.kev_added, v.kev_due, v.kev_ransomware, p.score as epss,
               p.percentile as epss_percentile
        from by_vuln b
        join vulnerability v on v.id = b.vuln_id
        left join epss p on p.code = v.code
        where (p_severity is null or v.severity = p_severity)
          and (not coalesce(p_kev, false) or v.kev_added is not null)
          and (p_criticality is null or b.crit >= cmdb.criticality_rank(p_criticality))
          and (p_q is null or strpos(lower(v.code), lower(p_q)) > 0
               or strpos(lower(coalesce(v.summary, '')), lower(p_q)) > 0
               or exists (select 1 from vuln_alias a
                          where a.vuln_id = v.id and strpos(lower(a.alias), lower(p_q)) > 0))),
    page as (
        select r.* from ranked r
        order by r.kev_added is null, r.crit desc, r.epss desc nulls last, r.cvss_score desc nulls last, r.items desc,
                 r.code
        limit p_limit offset p_offset)
    select jsonb_build_object(
        'total', (select count(*) from ranked),
        'items_exposed', (select count(distinct o.ci_id) from open_exposure o
                          where o.vuln_id in (select r.vuln_id from ranked r)),
        'limit', p_limit, 'offset', p_offset,
        'reach_computed_at', (select min(i.computed_at) from item_reach i),
        'feeds', (select coalesce(jsonb_agg(jsonb_build_object('code', f.code, 'label', f.label,
                                                               'data_date', f.data_date)
                                            order by f.sort_order, f.code), '[]')
                  from feed f where f.enabled),
        'items', (select coalesce(jsonb_agg(jsonb_build_object(
                      'code', g.code, 'summary', g.summary, 'severity', g.severity, 'cvss_score', g.cvss_score,
                      'published', g.published, 'withdrawn', g.withdrawn, 'kev_added', g.kev_added,
                      'kev_due', g.kev_due, 'kev_ransomware', g.kev_ransomware, 'epss_score', g.epss,
                      'epss_percentile', g.epss_percentile, 'items', g.items, 'to_check', g.to_check,
                      'reach_criticality', reach_level(g.crit), 'service_criticality', reach_level(g.service))
                      order by g.kev_added is null, g.crit desc, g.epss desc nulls last, g.cvss_score desc nulls last,
                               g.items desc, g.code), '[]')
                  from page g))
$$;

-- Replaces vuln.vulnerability_exposed_json of migration 0047: the status `exact` keeps only the exposures that are not less exact (not
-- only matches by CPE or in the scheme generic). Otherwise the same.
-- The exposed items of one vulnerability (named by its code or an alias) that the caller reads, a page of them: each
-- open exposure with its item (class, organization, criticality, its first contact by role order: the owner when it
-- has one), the business criticality its failure reaches in the organizations the caller reads (ci_reach, and the item
-- itself), and why (vuln.exposure_json: the package, the version, the fixed version, the source). Highest reach
-- first, then the criticality of the item, the ones to check last, then the name. Filters as vulnerabilities_json
-- (null for none). Null when there is no such vulnerability.
create or replace function vulnerability_exposed_json(p_code text, p_orgs uuid[], p_class text, p_status text, p_limit int,
                                           p_offset int)
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
    with target as (
        select v.id, v.code from vulnerability v where v.id = vuln_by_code(p_code)),
    found as materialized (
        select e, c.id as ci_id, c.name, c.org_id, c.criticality, k.code as class_code, k.label as class_label,
               greatest((select max(r.crit_rank) from ci_reach r where r.ci_id = c.id),
                        coalesce(cmdb.criticality_rank(c.criticality), 0)) as crit,
               (select max(r.service_rank) from ci_reach r where r.ci_id = c.id) as service
        from target t
        join exposure e on e.vuln_id = t.id and e.closed_at is null
        join cmdb.ci c on c.id = e.ci_id and c.deleted_at is null
        join cmdb.ci_class k on k.id = c.class_id
        where (p_orgs is null or c.org_id = any (p_orgs))
          and (p_class is null or cmdb.class_under(c.class_id, p_class))
          and (coalesce(p_status, 'all') = 'all' or (p_status = 'exact' and e.exact)
               or (p_status in ('affected', 'to_check') and e.to_check = (p_status = 'to_check')))),
    page as (
        select f.* from found f
        order by f.crit desc, cmdb.criticality_rank(f.criticality) desc nulls last, (f.e).to_check, lower(f.name),
                 f.ci_id
        limit p_limit offset p_offset)
    select jsonb_build_object(
        'code', t.code, 'total', (select count(*) from found), 'limit', p_limit, 'offset', p_offset,
        'items', (select coalesce(jsonb_agg(
                      (exposure_json(g.e) - 'vulnerability') || jsonb_build_object(
                          'ci', jsonb_build_object(
                              'id', g.ci_id, 'name', g.name, 'class_code', g.class_code, 'class_label', g.class_label,
                              'organization_id', g.org_id, 'organization_name', party.organization_name(g.org_id),
                              'criticality', g.criticality),
                          'contact', (select jsonb_build_object('name', k.party_name, 'kind', k.party_kind,
                                                                'role', k.role, 'role_label', k.role_label)
                                      from party.ci_contact_info k
                                      where k.ci_id = g.ci_id
                                      order by k.sort_order, k.role, lower(k.party_name), k.party_id
                                      limit 1),
                          'reach_criticality', reach_level(g.crit),
                          'service_criticality', reach_level(g.service))
                      order by g.crit desc, cmdb.criticality_rank(g.criticality) desc nulls last, (g.e).to_check,
                               lower(g.name), g.ci_id), '[]')
                  from page g))
    from target t
$$;

-- 7. OSV after NVD ----------------------------------------------------------------------------------------------------

-- May an OSV document write fields that feed p_feed wrote: none wrote them yet, or an OSV feed did?
create function vuln.osv_writes(p_feed text) returns boolean
language sql stable parallel safe as $$
    select p_feed is null or exists (select 1 from vuln.feed k where k.code = p_feed and k.kind = 'osv')
$$;

-- Replaces vuln.load_osv of migration 0046: the record fields (summary, dates, links) are written while no other
-- kind of feed wrote them (as before), and the CVSS fields (vector, score, severity) while no other kind of feed
-- wrote those (vulnerability.cvss_feed): OSV gives the CVSS data of a CVE until NVD has a metric for it.
-- Otherwise the same.
-- Loads a batch of OSV documents (a JSON array, at most a few thousand) for import p_import, as one statement:
-- - a document that cannot be read (not an object, no id, no modified time) is counted as failed and noted;
-- - the same id twice in the batch: the last one counts;
-- - a document with the same hash as before, or older than the one loaded, is unchanged and writes nothing;
-- - else its vulnerabilities (vuln.osv_targets) get the summary, dates and links of the document (unless another kind
--   of feed wrote them: NVD), its severity, CVSS vector and score (unless another kind of feed wrote those), its aliases and its statements (`affected`, with
--   the intervals of vuln.osv_ranges) are replaced;
-- - a withdrawn document loses its aliases and statements; a vulnerability that only withdrawn documents name is
--   marked withdrawn (and no longer when a document names it again).
-- Fields Cairn does not read are ignored. Returns the counts `{new, changed, unchanged, withdrawn, failed}`.
create or replace function load_osv(p_import bigint, p_docs jsonb)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    imp         feed_import := running_import(p_import);
    v_todo      jsonb;
    v_bad       jsonb;
    v_old       bigint[];
    n_same      int;
    n_new       int;
    n_changed   int;
    n_withdrawn int;
begin
    if jsonb_typeof(p_docs) is distinct from 'array' then
        raise exception 'a batch of documents is a JSON array' using errcode = 'CMD01';
    end if;

    -- 1. The head of each document, and what changed.
    with h as (
        select o.ord, o.d, x.doc_key, x.modified, x.withdrawn, x.hash, x.problem
        from jsonb_array_elements(p_docs) with ordinality o(d, ord)
        cross join lateral vuln.osv_head(o.d) x
    ), good as (
        select distinct on (h.doc_key) h.* from h where h.problem is null order by h.doc_key, h.ord desc
    ), cls as (
        select g.*, f.doc_key is null as is_new, coalesce(f.withdrawn, false) as was_withdrawn,
               coalesce(f.hash = g.hash or f.modified > g.modified, false) as same
        from good g
        left join feed_doc f on f.feed = imp.feed and f.doc_key = g.doc_key
    )
    select (select coalesce(jsonb_agg(jsonb_build_object('key', h.doc_key, 'problem', h.problem) order by h.ord), '[]')
            from h where h.problem is not null),
           (select coalesce(jsonb_agg(jsonb_build_object(
                       'doc_key', c.doc_key, 'doc', c.d, 'modified', c.modified, 'withdrawn', c.withdrawn,
                       'hash', encode(c.hash, 'hex'), 'is_new', c.is_new, 'was_withdrawn', c.was_withdrawn)), '[]')
            from cls c where not c.same),
           (select count(*) from cls where cls.same)
    into v_bad, v_todo, n_same;

    if jsonb_array_length(v_todo) > 0 then
        -- 2. The vulnerabilities these documents named before.
        select coalesce(array_agg(distinct u.id), '{}') into v_old
        from jsonb_to_recordset(v_todo) t(doc_key text)
        join feed_doc f on f.feed = imp.feed and f.doc_key = t.doc_key
        cross join lateral unnest(f.vuln_ids) u(id);

        -- 3. The vulnerabilities live documents name. The record fields are written when no other kind of feed wrote
        -- them; a field the document does not give keeps its value. The CVSS score is the base score of the vector
        -- kept; the severity in words of the advisory, else the rating of that score.
        insert into vulnerability as v (code, summary, published, modified, cvss_vector, cvss_score, severity, links,
                                        record_feed, cvss_feed)
        select distinct on (c.code) c.code, vuln.osv_summary(t.doc),
               vuln.ts_or_null(vuln.text_or_null(t.doc -> 'published')), t.modified, s.vector, s.score,
               coalesce(vuln.osv_severity(t.doc), vuln.cvss_severity(s.score)), vuln.osv_links(t.doc), imp.feed,
               case when s.vector is not null then imp.feed end
        from jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb, modified timestamptz, withdrawn boolean)
        cross join lateral (select vuln.osv_vector(t.doc) as vector,
                                   vuln.cvss3_base_score(vuln.osv_vector(t.doc)) as score) s
        cross join lateral unnest(vuln.osv_targets(t.doc)) c(code)
        where not t.withdrawn
        order by c.code, t.modified desc, t.doc_key
        on conflict (code) do update set
            summary = case when vuln.osv_writes(v.record_feed) then coalesce(excluded.summary, v.summary)
                           else v.summary end,
            published = case when vuln.osv_writes(v.record_feed) then coalesce(excluded.published, v.published)
                             else v.published end,
            modified = case when vuln.osv_writes(v.record_feed) then excluded.modified else v.modified end,
            links = case when not vuln.osv_writes(v.record_feed) or excluded.links = '[]' then v.links
                         else excluded.links end,
            record_feed = case when vuln.osv_writes(v.record_feed) then excluded.record_feed else v.record_feed end,
            cvss_vector = case when vuln.osv_writes(v.cvss_feed) then coalesce(excluded.cvss_vector, v.cvss_vector)
                               else v.cvss_vector end,
            cvss_score = case when vuln.osv_writes(v.cvss_feed)
                              then vuln.cvss3_base_score(coalesce(excluded.cvss_vector, v.cvss_vector))
                              else v.cvss_score end,
            severity = case when vuln.osv_writes(v.cvss_feed) then coalesce(excluded.severity, v.severity)
                            else v.severity end,
            cvss_feed = case when vuln.osv_writes(v.cvss_feed) and coalesce(excluded.cvss_vector, v.cvss_vector) is not null
                             then coalesce(excluded.cvss_feed, v.cvss_feed) else v.cvss_feed end
        where (vuln.osv_writes(v.record_feed) or vuln.osv_writes(v.cvss_feed))
          and (v.summary, v.published, v.modified, v.links, v.record_feed, v.cvss_vector, v.cvss_score, v.severity,
               v.cvss_feed) is distinct from ((case when vuln.osv_writes(v.record_feed) then coalesce(excluded.summary, v.summary) else v.summary end),
                                  (case when vuln.osv_writes(v.record_feed) then coalesce(excluded.published, v.published) else v.published end),
                                  (case when vuln.osv_writes(v.record_feed) then excluded.modified else v.modified end),
                                  (case when not vuln.osv_writes(v.record_feed) or excluded.links = '[]' then v.links else excluded.links end),
                                  (case when vuln.osv_writes(v.record_feed) then excluded.record_feed else v.record_feed end),
                                  (case when vuln.osv_writes(v.cvss_feed) then coalesce(excluded.cvss_vector, v.cvss_vector) else v.cvss_vector end),
                                  (case when vuln.osv_writes(v.cvss_feed) then vuln.cvss3_base_score(coalesce(excluded.cvss_vector, v.cvss_vector)) else v.cvss_score end),
                                  (case when vuln.osv_writes(v.cvss_feed) then coalesce(excluded.severity, v.severity) else v.severity end),
                                  (case when vuln.osv_writes(v.cvss_feed) and coalesce(excluded.cvss_vector, v.cvss_vector) is not null then coalesce(excluded.cvss_feed, v.cvss_feed) else v.cvss_feed end));

        -- 4. The documents. A withdrawn one keeps the vulnerabilities it named, so that they can be marked.
        insert into feed_doc as f (feed, doc_key, modified, hash, withdrawn, vuln_ids, import_id, seen_at)
        select imp.feed, t.doc_key, t.modified, decode(t.hash, 'hex'), t.withdrawn,
               array(select distinct u.id
                     from unnest(case when t.withdrawn then coalesce(o.vuln_ids, '{}') else '{}' end
                                 || coalesce((select array_agg(v.id) from vulnerability v
                                              where v.code = any (vuln.osv_targets(t.doc))), '{}')) u(id)
                     order by u.id),
               p_import, now()
        from jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb, modified timestamptz, withdrawn boolean, hash text)
        left join feed_doc o on o.feed = imp.feed and o.doc_key = t.doc_key
        on conflict (feed, doc_key) do update set
            modified = excluded.modified, hash = excluded.hash, withdrawn = excluded.withdrawn,
            vuln_ids = excluded.vuln_ids, import_id = excluded.import_id, seen_at = excluded.seen_at;

        -- 5. The aliases and statements of these documents are replaced.
        delete from affected a
        using jsonb_to_recordset(v_todo) t(doc_key text)
        where a.feed = imp.feed and a.doc_key = t.doc_key;
        delete from vuln_alias a
        using jsonb_to_recordset(v_todo) t(doc_key text)
        where a.feed = imp.feed and a.doc_key = t.doc_key;

        insert into vuln_alias (alias, vuln_id, feed, doc_key)
        select distinct i.alias, v.id, imp.feed, t.doc_key
        from jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb, withdrawn boolean)
        cross join lateral unnest(vuln.osv_ids(t.doc)) i(alias)
        join vulnerability v on v.code = any (vuln.osv_targets(t.doc))
        where not t.withdrawn and i.alias <> v.code;

        with ins as (
            insert into affected (vuln_id, feed, doc_key, entry_no, ecosystem, namespace, name, distro, scheme)
            select v.id, imp.feed, t.doc_key, e.ord::int, p.ecosystem, p.namespace, p.name, p.distro, p.scheme
            from jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb, withdrawn boolean)
            join vulnerability v on v.code = any (vuln.osv_targets(t.doc))
            cross join lateral jsonb_array_elements(vuln.array_or_empty(t.doc -> 'affected')) with ordinality e(a, ord)
            cross join lateral vuln.osv_package(e.a) p
            where not t.withdrawn and e.ord <= 1000 and p.name is not null
            returning affected.id, affected.doc_key, affected.entry_no, affected.scheme
        )
        insert into affected_range (affected_id, scheme, introduced, fixed, last_affected, key_rev, readable)
        select i.id, r.scheme, r.introduced, r.fixed, r.last_affected, 0, false
        from ins i
        join jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb) on t.doc_key = i.doc_key
        cross join lateral vuln.osv_ranges(t.doc -> 'affected' -> (i.entry_no - 1), i.scheme) r;

        -- 6. Withdrawn: named by withdrawn documents only.
        update vulnerability v set withdrawn = w.flag
        from (select u.id,
                     exists (select 1 from feed_doc f where f.vuln_ids @> array[u.id] and f.withdrawn)
                     and not exists (select 1 from feed_doc f where f.vuln_ids @> array[u.id] and not f.withdrawn) flag
              from (select unnest(v_old) id
                    union
                    select unnest(f.vuln_ids)
                    from feed_doc f
                    join jsonb_to_recordset(v_todo) t(doc_key text) on f.feed = imp.feed and f.doc_key = t.doc_key) u
             ) w
        where v.id = w.id and v.withdrawn is distinct from w.flag;
    end if;

    select count(*) filter (where t.withdrawn and not t.was_withdrawn),
           count(*) filter (where t.is_new and not t.withdrawn),
           count(*) filter (where not t.is_new and not (t.withdrawn and not t.was_withdrawn))
    into n_withdrawn, n_new, n_changed
    from jsonb_to_recordset(v_todo) t(is_new boolean, withdrawn boolean, was_withdrawn boolean);

    perform note_batch(p_import, n_new, n_changed, n_same, n_withdrawn, v_bad);
    return jsonb_build_object('new', n_new, 'changed', n_changed, 'unchanged', n_same, 'withdrawn', n_withdrawn,
                              'failed', jsonb_array_length(v_bad));
end $$;

-- 8. SBOM components with a CPE ---------------------------------------------------------------------------------------

-- Replaces vuln.load_list of migration 0043: a component with a CPE name and no purl that can be read is the package
-- of its CPE product (vuln.cpe_purl: `pkg:cpe/<vendor>/<product>`), so it is identified and matched by CPE; a
-- package that has no CPE product gets the one of a component that has a purl and a CPE. Otherwise the same.
-- Load document p_doc (kind `sbom` or `packages`) as the list of source p_source for one subject: the item p_ci, or the
-- artifact with the hash p_hash of kind p_hash_kind. p_record and p_run are the record of recon that holds the
-- document and its run; p_org the owner of the list. Runs as the caller (row level security, the grants of
-- cairn_scoped).
-- - The same document as the list holds (sha256 of the JSON value): nothing changes but the items the list reaches.
-- - Else every component of the SBOM (also nested ones, under `components`, `metadata.component.components`, at most
--   32 levels and 50,000 components) is read: its purl (vuln.parse_purl; the version of the component when the purl
--   has none), name, version, CPE, scope, `bom-ref` and first location. A component whose purl can be read is
--   identified: its package and version are added when the estate does not have them yet. A component without a purl
--   but with a CPE name is the package of its CPE product. A component with neither is kept by name and version,
--   counted as not identified, and never matched. The same package version twice in a
--   document is one item. `direct`: the main component (`metadata.component`) depends on it in `dependencies`.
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
    -- A component with a CPE name and no purl that can be read: the package of its CPE product, in the version of the
    -- CPE, else of the component.
    update vuln_load t set (ecosystem, namespace, pname, distro, purl_base, scheme, pversion) = (
        select x.ecosystem, x.namespace, x.name, x.distro, x.purl_base, x.scheme,
               case when length(coalesce(x.version, t.version)) <= 256 then coalesce(x.version, t.version) end
        from parse_purl(cpe_purl(t.cpe)) x)
    where t.purl_base is null and t.cpe is not null and cpe_purl(t.cpe) is not null;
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
    -- A package that has no CPE product gets the one of the first component with a purl and a CPE name (never changed
    -- after: the policy package_cpe).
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
