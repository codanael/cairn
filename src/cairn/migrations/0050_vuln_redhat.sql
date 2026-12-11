-- Software inventory and CVEs, step 8: the Red Hat CSAF VEX feed and the rule "only the vendor feed counts for its
-- packages" (roadmap 5.2, part 3, ADR 0046), in the schema `vuln`.
--
-- - The feed `redhat-vex` (kind `redhat`): the CSAF VEX documents of Red Hat (one per CVE), in the mirror layout of
--   ADR 0039 (folder `redhat-vex`: zips of documents). It is off until an administrator turns it on, once the mirror
--   job fills the folder (`python -m cairn.vuln.mirror --feeds redhat-vex`). Its option `streams` names the product
--   streams to load (default `rhel-8`, `rhel-9`, `rhel-10`); the statements of other streams are not loaded.
-- - `vuln.load_redhat(import, docs)`: loads a batch of documents, as one statement, like `vuln.load_nvd`. The product
--   tree of a document is read (`vuln.redhat_products`, `vuln.redhat_relationships`): each product status names a
--   component (an rpm, by its purl) of a product (a product stream, by its CPE name, `vuln.redhat_stream`). Per
--   vulnerability, rpm name and stream, one statement (`vuln.affected`, ecosystem `rpm`, `distro` the stream, scheme
--   `rpm`): `fixed` gives a range "before the fixed version" (with its epoch), `known_affected` a range with no end,
--   `under_investigation` (alone) a statement with no range ("to check"), `known_not_affected` (alone) a statement
--   `not_affected`. The architecture is not kept: one statement per rpm name, not per architecture.
-- - `vuln.patch`, `vuln.patch_fix`: the advisories (RHSA, RHBA, RHEA) that deliver a fixed version, from the
--   remediations `vendor_fix` of the documents, linked to the statements and fixed versions they deliver.
-- - The record of a CVE (summary, dates, links, CVSS) comes from Red Hat only while no other kind of feed wrote it;
--   OSV and NVD write over it (vuln.osv_writes now also lets OSV write over Red Hat).
-- - Only the vendor feed counts for its packages (ADR 0006): for an rpm of the namespace `redhat`
--   (`vuln.vendor_kind`), only the statements of the Red Hat feed are matched, and the CPE name of an SBOM component
--   that is such an rpm is not matched (NVD ranges are wrong where Red Hat backports fixes). The Red Hat statements
--   name a product stream; a package names its stream with the purl qualifier `distro`, read by
--   `vuln.package_stream` (`rhel-9.4`, `redhat-9.4`, `el9` are the stream `rhel-9`). A Red Hat rpm with no `distro`
--   is matched with the statements of the stream its release names (`.el9`), else of every stream: the safe side.
-- - RPM versions with no epoch: a version that gives no epoch (`3.0.7-24.el9`, as `rpm -qa` writes it by default)
--   takes the epoch of the bound it is compared with (`1:3.0.7-27.el9`), as rpm tools do when the epoch is unknown.
--
-- Replaces (each from its latest definition): vuln.package_statements, vuln.trg_dirty_statements,
-- vuln.trg_dirty_ranges, vuln.match_versions, vuln.update_exposures and vuln.exposure_json of migration 0049;
-- vuln.osv_writes of migration 0048; the check feed_kind_check of migration 0048.
--
-- Who reads (ADR 0017, docs/data-access.md rule 13): the Red Hat data goes to the global feed tables of migration
-- 0044; `patch` and `patch_fix` are global public data too: row level security with an open read policy for
-- `cairn_scoped`, only the worker writes. No function here is SECURITY DEFINER. No new extension.
--
-- Undo: turn the feed off; delete the statements, documents and imports of the feed `redhat-vex` and the feed; drop
-- the tables vuln.patch_fix and vuln.patch; drop the functions vuln.load_redhat, vuln.redhat_*, vuln.vendor_kind,
-- vuln.package_stream, vuln.stream_holds, vuln.feed_counts, vuln.rpm_epoch, vuln.rpm_release_stream; create the
-- replaced functions again from the migrations named above (and the check feed_kind_check without `redhat`); then run
-- a full match (`{"full": true}`).

set local search_path = vuln, public;

-- 1. The feed ---------------------------------------------------------------------------------------------------------

alter table feed drop constraint feed_kind_check;
alter table feed add constraint feed_kind_check check (kind in ('osv', 'kev', 'epss', 'nvd', 'redhat'));

insert into feed (code, label, kind, path, enabled, sort_order, options) values
    ('redhat-vex', 'Red Hat CSAF VEX', 'redhat', 'redhat-vex', false, 70,
     '{"streams": ["rhel-8", "rhel-9", "rhel-10"]}');

comment on column feed.options is
    'Options of the feed. redhat-vex: `streams`, the product streams to load (`rhel-9`, `rhel-9.2-eus`, ...); after a '
    'change, the files of the feed are applied again once vuln.feed_file forgets them';

-- 2. Advisories that deliver fixes ------------------------------------------------------------------------------------

create table patch (
    id       bigint generated always as identity primary key,
    feed     text not null references feed on delete cascade,
    code     text not null check (code ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$'),
    title    text check (length(title) <= 500),
    released timestamptz,
    url      text check (url ~ '^https://[^ ]+$' and length(url) <= 2000),
    unique (feed, code)
);
comment on table patch is 'A vendor advisory that delivers fixed versions (RHSA-2024:1234 of Red Hat)';
comment on column patch.title is 'The title of the advisory, when the feed gives one (Red Hat VEX gives none)';

create table patch_fix (
    patch_id      bigint not null references patch on delete cascade,
    affected_id   bigint not null references affected on delete cascade,
    fixed_version text not null check (fixed_version <> '' and length(fixed_version) <= 256),
    primary key (patch_id, affected_id, fixed_version)
);
comment on table patch_fix is
    'A fixed version of a statement that an advisory delivers; replaced with the statement and its document';
create index patch_fix_affected on patch_fix (affected_id);

alter table patch enable row level security;
alter table patch_fix enable row level security;
grant select on patch, patch_fix to cairn_scoped;
create policy patch_read on patch for select to cairn_scoped using (true);
create policy patch_fix_read on patch_fix for select to cairn_scoped using (true);

-- 3. Vendor packages and product streams ------------------------------------------------------------------------------
--
-- These helpers never raise an error and do not set a search_path (they are called once per row); they name every
-- object with its schema.

-- The kind of the feed that alone speaks for the packages of an ecosystem and namespace (ADR 0006): `redhat` for the
-- rpms of Red Hat (`pkg:rpm/redhat/...`). Null for every other package: every feed counts. A new vendor feed is one
-- more line here.
create function vuln.vendor_kind(p_ecosystem text, p_namespace text) returns text
language sql immutable parallel safe as $$
    select case when p_ecosystem = 'rpm' and p_namespace = 'redhat' then 'redhat' end
$$;

-- The product stream a package names with its distro: for an rpm of Red Hat, `rhel-9` for `rhel-9`, `rhel-9.4`,
-- `redhat-9.4`, `el9` (the main stream of the major release; an extended stream such as `rhel-9.2-eus` is named
-- as it is). The distro unchanged for every other package.
create function vuln.package_stream(p_ecosystem text, p_namespace text, p_distro text) returns text
language sql immutable parallel safe as $$
    select case when vuln.vendor_kind(p_ecosystem, p_namespace) = 'redhat'
                     and p_distro ~ '^(rhel|redhat|el)-?0*[1-9][0-9]{0,3}(\.[0-9]{1,4}){0,3}$'
                then 'rhel-' || (regexp_match(p_distro, '^[a-z]+-?0*([1-9][0-9]{0,3})'))[1]
                else p_distro end
$$;

-- Does a statement of the product stream p_stream (vuln.affected.distro) name a package of this ecosystem, namespace
-- and distro (with the same name)? The same distro; for a vendor package, also the stream of its distro
-- (vuln.package_stream), and every stream when it gives no distro (vuln.match_versions then keeps, per version, the
-- stream its release names).
create function vuln.stream_holds(p_stream text, p_ecosystem text, p_namespace text, p_distro text) returns boolean
language sql immutable parallel safe as $$
    select p_stream = p_distro
           or (vuln.vendor_kind(p_ecosystem, p_namespace) is not null
               and (p_distro = '' or vuln.package_stream(p_ecosystem, p_namespace, p_distro) = p_stream))
$$;

-- Does a statement of feed p_feed count for a package of this ecosystem and namespace? For the packages of a vendor
-- (vuln.vendor_kind), only the statements of the feeds of that vendor count; for the others, every feed counts.
create function vuln.feed_counts(p_feed text, p_ecosystem text, p_namespace text) returns boolean
language sql stable parallel safe as $$
    select vuln.vendor_kind(p_ecosystem, p_namespace) is null
           or exists (select 1 from vuln.feed f
                      where f.code = p_feed and f.kind = vuln.vendor_kind(p_ecosystem, p_namespace))
$$;

-- The epoch of an rpm version (`1` of `1:3.0.7-27.el9`), without leading zeros; null when the version gives none, or
-- gives 0.
create function vuln.rpm_epoch(p_version text) returns text
language sql immutable parallel safe as $$
    select nullif(ltrim((regexp_match(p_version, '^\s*([0-9]{1,9}):'))[1], '0'), '')
$$;

-- The RHEL stream the release of an rpm version names: `rhel-9` for `3.0.7-27.el9_3`, `rhel-8` for
-- `18.17.1-1.module+el8.6.0+19729+5bd3a4ff`. Null when the release names none.
create function vuln.rpm_release_stream(p_version text) returns text
language sql immutable parallel safe as $$
    select 'rhel-' || (regexp_match(p_version, '-[^-]*[.+]el([1-9][0-9]{0,3})(?:[._+~^][^-]*)?$'))[1]
$$;

-- 4. Reading Red Hat CSAF VEX documents -------------------------------------------------------------------------------
--
-- These helpers never raise an error: a value they cannot read gives null (or no row). They do not set a search_path
-- (they are called once per document) and name every object with its schema.

-- The product stream of a Red Hat product, from its CPE name (CPE 2.2 URI or 2.3): `rhel-9` for
-- `cpe:/o:redhat:enterprise_linux:9::baseos` and `cpe:/a:redhat:enterprise_linux:9::appstream` (the major release),
-- `rhel-9.2-eus` for `cpe:/a:redhat:rhel_eus:9.2::appstream` (also `aus`, `e4s`, `tus`, `els`), `openshift-4.14` for
-- `cpe:/a:redhat:openshift:4.14::el9`, else `<product>-<version>` (`rhel_sap-...`). Null for a CPE name of another
-- vendor, with no version, or that cannot be read.
create function vuln.redhat_stream(p_cpe text) returns text
language sql immutable parallel safe as $$
    select case
        when x.product = 'enterprise_linux' and x.version ~ '^[0-9]{1,4}(\.[0-9]{1,4}){0,3}$'
            then 'rhel-' || split_part(x.version, '.', 1)
        when x.product ~ '^rhel_(eus|aus|e4s|tus|els)$' and x.version ~ '^[0-9]{1,4}(\.[0-9]{1,4})?$'
            then 'rhel-' || x.version || '-' || substr(x.product, 6)
        when x.product = 'openshift' and x.version ~ '^[0-9]{1,4}(\.[0-9]{1,4}){0,3}$'
            then 'openshift-' || substring(x.version from '^[0-9]+(?:\.[0-9]+)?')
        when x.product ~ '^[a-z0-9][a-z0-9_]{0,30}$' and x.version ~ '^[0-9][0-9a-z.]{0,15}$'
            then x.product || '-' || x.version
    end
    from vuln.parse_cpe(p_cpe) x
    where x.vendor = 'redhat'
$$;

-- The head of a Red Hat CSAF VEX document: its CVE id (`document.tracking.id`), its time (`current_release_date`),
-- and the sha256 of its JSON value with the streams loaded (p_streams): a change of the option `streams` changes
-- every hash. A document that the mirror job wrote for a file Red Hat deleted (`{"cairn_deleted": {"id", "time"}}`,
-- with no `document`) is withdrawn. `problem` says in words why it cannot be loaded.
create function vuln.redhat_head(
    d jsonb, p_streams text[],
    out doc_key text, out modified timestamptz, out withdrawn boolean, out hash bytea, out problem text)
language plpgsql stable parallel safe as $$
begin
    if jsonb_typeof(d) is distinct from 'object' then
        problem := 'the document is not a JSON object';
        return;
    end if;
    withdrawn := d ? 'cairn_deleted' and not d ? 'document';
    if withdrawn then
        doc_key := vuln.vuln_code(vuln.text_or_null(d -> 'cairn_deleted' -> 'id'));
        modified := vuln.ts_or_null(vuln.text_or_null(d -> 'cairn_deleted' -> 'time'));
    else
        doc_key := vuln.vuln_code(vuln.text_or_null(d -> 'document' -> 'tracking' -> 'id'));
        modified := vuln.ts_or_null(vuln.text_or_null(d -> 'document' -> 'tracking' -> 'current_release_date'));
    end if;
    if doc_key is null or doc_key not like 'CVE-%' then
        doc_key := null;
        problem := 'the document has no CVE id that can be read';
        return;
    end if;
    if modified is null then
        problem := 'the document has no release date that can be read';
        return;
    end if;
    hash := sha256(convert_to(d::text || ' ' || array_to_string(p_streams, ','), 'UTF8'));
end $$;

-- The entry of `vulnerabilities` of a document for CVE p_code (the first one), null when there is none.
create function vuln.redhat_vulnerability(d jsonb, p_code text) returns jsonb
language sql immutable parallel safe as $$
    select x.e
    from jsonb_array_elements(vuln.array_or_empty(d -> 'vulnerabilities')) with ordinality x(e, o)
    where x.o <= 20 and jsonb_typeof(x.e) = 'object' and vuln.vuln_code(vuln.text_or_null(x.e -> 'cve')) = p_code
    order by x.o
    limit 1
$$;

-- The record of CVE p_code in a document: the summary (the note `description` of the vulnerability, else `summary`,
-- else its title, else the title of the document; at most 4,000 characters), the date it was made public, the CVSS
-- 3.x vector of the first score that can be read, with its base score (vuln.cvss3_base_score), the severity (the
-- rating of that score, else the impact of Red Hat: Critical, Important, Moderate, Low), and at most 20 links (http
-- or https, at most 2,000 characters; the type is the category of the reference).
create function vuln.redhat_record(
    d jsonb, p_code text,
    out summary text, out published timestamptz, out vector text, out score numeric, out severity text,
    out links jsonb)
language plpgsql stable parallel safe as $$
declare
    v jsonb := vuln.redhat_vulnerability(d, p_code);
begin
    select left(n.t, 4000) into summary
    from (select nullif(btrim(vuln.text_or_null(x.e -> 'text')), '') t, x.o,
                 vuln.text_or_null(x.e -> 'category') c
          from jsonb_array_elements(vuln.array_or_empty(v -> 'notes')) with ordinality x(e, o)
          where x.o <= 50) n
    where n.t is not null and n.c in ('description', 'summary')
    order by n.c = 'description' desc, n.o
    limit 1;
    summary := coalesce(summary, left(nullif(btrim(vuln.text_or_null(v -> 'title')), ''), 4000),
                        left(nullif(btrim(vuln.text_or_null(d -> 'document' -> 'title')), ''), 4000));
    published := vuln.ts_or_null(vuln.text_or_null(v -> 'release_date'));
    select s.vec, s.sc into vector, score
    from (select vuln.text_or_null(x.e -> 'cvss_v3' -> 'vectorString') vec, x.o
          from jsonb_array_elements(vuln.array_or_empty(v -> 'scores')) with ordinality x(e, o)
          where x.o <= 50) t
    cross join lateral (select t.vec, vuln.cvss3_base_score(t.vec) sc) s
    where length(t.vec) <= 200 and t.vec ~ '^CVSS:3\.[01]/' and s.sc is not null
    order by t.o
    limit 1;
    severity := coalesce(vuln.cvss_severity(score),
        (select case lower(i.t collate "C") when 'critical' then 'critical' when 'important' then 'high'
                                             when 'moderate' then 'medium' when 'low' then 'low' end
         from (select vuln.text_or_null(x.e -> 'details') t, x.o
               from jsonb_array_elements(vuln.array_or_empty(v -> 'threats')) with ordinality x(e, o)
               where x.o <= 50 and vuln.text_or_null(x.e -> 'category') = 'impact'
               union all
               select vuln.text_or_null(d -> 'document' -> 'aggregate_severity' -> 'text'), 1000) i
         where lower(i.t collate "C") in ('critical', 'important', 'moderate', 'low')
         order by i.o
         limit 1));
    select coalesce(jsonb_agg(jsonb_build_object('type', l.t, 'url', l.u) order by l.o), '[]') into links
    from (select z.*
          from (select distinct on (r.u) r.u, r.t, r.o
                from (select vuln.text_or_null(x.e -> 'url') u, left(vuln.text_or_null(x.e -> 'category'), 50) t, x.o
                      from jsonb_array_elements(vuln.array_or_empty(d -> 'document' -> 'references'))
                           with ordinality x(e, o)
                      where x.o <= 200
                      union all
                      select vuln.text_or_null(x.e -> 'url'), left(vuln.text_or_null(x.e -> 'category'), 50),
                             1000 + x.o
                      from jsonb_array_elements(vuln.array_or_empty(v -> 'references')) with ordinality x(e, o)
                      where x.o <= 200) r
                where r.u ~ '^https?://[^ ]+$' and length(r.u) <= 2000
                order by r.u, r.o) z
          order by z.o
          limit 20) l;
end $$;

-- The products of the product tree of a document: from its branches (at most 12 levels) and its
-- `full_product_names`, each with its id, its CPE name and its purl (`product_identification_helper`). An id named
-- twice: the first one.
create function vuln.redhat_products(d jsonb)
returns table (product_id text, cpe text, purl text)
language sql immutable parallel safe as $$
    with recursive branch(node, depth) as (
        select x.e, 1
        from jsonb_array_elements(vuln.array_or_empty(d -> 'product_tree' -> 'branches')) x(e)
        union all
        select x.e, b.depth + 1
        from branch b
        cross join lateral jsonb_array_elements(vuln.array_or_empty(b.node -> 'branches')) x(e)
        where b.depth < 12)
    select distinct on (p.id) p.id, p.cpe, p.purl
    from (select vuln.text_or_null(x.p -> 'product_id') id,
                 vuln.text_or_null(x.p -> 'product_identification_helper' -> 'cpe') cpe,
                 vuln.text_or_null(x.p -> 'product_identification_helper' -> 'purl') purl, x.o
          from (select b.node -> 'product' p, 0::bigint o from branch b
                union all
                select f.e, f.o
                from jsonb_array_elements(vuln.array_or_empty(d -> 'product_tree' -> 'full_product_names'))
                     with ordinality f(e, o)) x) p
    where length(p.id) between 1 and 1000
    order by p.id, p.o
$$;

-- The relationships of the product tree of a document: product `product_id` is the component `component` (an rpm)
-- of the product `platform` (a product stream).
create function vuln.redhat_relationships(d jsonb)
returns table (product_id text, component text, platform text)
language sql immutable parallel safe as $$
    select r.id, r.component, r.platform
    from (select vuln.text_or_null(x.e -> 'full_product_name' -> 'product_id') id,
                 vuln.text_or_null(x.e -> 'product_reference') component,
                 vuln.text_or_null(x.e -> 'relates_to_product_reference') platform
          from jsonb_array_elements(vuln.array_or_empty(d -> 'product_tree' -> 'relationships')) x(e)) r
    where length(r.id) between 1 and 1000 and r.component is not null and r.platform is not null
$$;

-- The products that the product status of CVE p_code names, with what it says: `fixed`, `affected`
-- (`known_affected`), `not_affected` (`known_not_affected`) or `investigating` (`under_investigation`). Other lists
-- of CSAF are not read.
create function vuln.redhat_listed(d jsonb, p_code text)
returns table (status text, product_id text)
language sql immutable parallel safe as $$
    select distinct s.status, vuln.text_or_null(x.e)
    from (values ('fixed', 'fixed'), ('known_affected', 'affected'), ('known_not_affected', 'not_affected'),
                 ('under_investigation', 'investigating')) s(field, status)
    cross join lateral jsonb_array_elements(
        vuln.array_or_empty(vuln.redhat_vulnerability(d, p_code) -> 'product_status' -> s.field)) x(e)
    where length(vuln.text_or_null(x.e)) between 1 and 1000
$$;

-- The advisories of CVE p_code that deliver a fix (remediations `vendor_fix` whose address names an RHSA, RHBA or
-- RHEA), with the products each one fixes.
create function vuln.redhat_patches(d jsonb, p_code text)
returns table (code text, url text, released timestamptz, product_id text)
language sql stable parallel safe as $$
    select r.code, r.url, vuln.ts_or_null(vuln.text_or_null(r.e -> 'date')), vuln.text_or_null(p.e)
    from (select x.e, vuln.text_or_null(x.e -> 'url') url,
                 (regexp_match(vuln.text_or_null(x.e -> 'url'), '(RH[SBE]A-[0-9]{4}:[0-9]{1,9})'))[1] code
          from jsonb_array_elements(vuln.array_or_empty(vuln.redhat_vulnerability(d, p_code) -> 'remediations')) x(e)
          where vuln.text_or_null(x.e -> 'category') = 'vendor_fix') r
    cross join lateral jsonb_array_elements(vuln.array_or_empty(r.e -> 'product_ids')) p(e)
    where r.code is not null and r.url ~ '^https://[^ ]+$' and length(r.url) <= 2000
      and length(vuln.text_or_null(p.e)) between 1 and 1000
$$;

-- 5. The Red Hat loader -----------------------------------------------------------------------------------------------

-- The product streams the Red Hat feed p_feed loads: its option `streams` (at most 50 names of letters, digits, `.`,
-- `_` and `-`).
create function vuln.redhat_streams(p_feed text) returns text[]
language sql stable parallel safe as $$
    select coalesce(array_agg(distinct s.v order by s.v), '{}')
    from vuln.feed f
    cross join lateral jsonb_array_elements(vuln.array_or_empty(f.options -> 'streams')) with ordinality x(e, o)
    cross join lateral (select vuln.text_or_null(x.e) v) s
    where f.code = p_feed and x.o <= 50 and s.v ~ '^[a-z0-9][a-z0-9._-]{0,49}$'
$$;

-- May the Red Hat feed write fields that feed p_feed wrote: none wrote them yet, or a Red Hat feed did? OSV and NVD
-- write over Red Hat; Red Hat never writes over them.
create function vuln.redhat_writes(p_feed text) returns boolean
language sql stable parallel safe as $$
    select p_feed is null or exists (select 1 from vuln.feed k where k.code = p_feed and k.kind = 'redhat')
$$;

-- Replaces vuln.osv_writes of migration 0048: OSV also writes over what a Red Hat feed wrote. Otherwise the same.
-- May an OSV document write fields that feed p_feed wrote: none wrote them yet, or an OSV or Red Hat feed did?
create or replace function vuln.osv_writes(p_feed text) returns boolean
language sql stable parallel safe as $$
    select p_feed is null or exists (select 1 from vuln.feed k where k.code = p_feed and k.kind in ('osv', 'redhat'))
$$;

-- Step 5 of vuln.load_redhat: writes the statements of the live documents of p_todo (`[{doc_key, doc, withdrawn}]`)
-- for feed p_feed, with the streams p_streams, and the fixes of their advisories. The statements of these documents
-- were deleted before. Set-based for the whole batch: the products, relationships, product status and advisories of
-- the documents go to work tables first (with their statistics), then they are joined.
create function redhat_statements(p_feed text, p_todo jsonb, p_streams text[])
returns void language plpgsql set search_path = vuln, public as $$
begin
    create temp table if not exists vuln_rh_product (
        doc_key text, product_id text, stream text, namespace text, name text, version text) on commit drop;
    create temp table if not exists vuln_rh_rel (doc_key text, product_id text, component text, platform text)
        on commit drop;
    create temp table if not exists vuln_rh_listed (doc_key text, status text, product_id text) on commit drop;
    create temp table if not exists vuln_rh_entry (
        doc_key text, vuln_id bigint, namespace text, name text, stream text, status text, version text,
        product_id text) on commit drop;
    create temp table if not exists vuln_rh_patch (
        doc_key text, code text, url text, released timestamptz, product_id text) on commit drop;
    truncate vuln_rh_product, vuln_rh_rel, vuln_rh_listed, vuln_rh_entry, vuln_rh_patch;

    -- The products: a product stream (from its CPE name), or an rpm (from its purl: namespace, name, version).
    insert into vuln_rh_product (doc_key, product_id, stream, namespace, name, version)
    select t.doc_key, p.product_id, vuln.redhat_stream(p.cpe), c.namespace, c.name, c.version
    from jsonb_to_recordset(p_todo) t(doc_key text, doc jsonb, withdrawn boolean)
    cross join lateral vuln.redhat_products(t.doc) p
    left join lateral vuln.parse_purl(p.purl) c on c.ecosystem = 'rpm'
    where not t.withdrawn and (p.cpe is not null or c.name is not null);
    insert into vuln_rh_rel (doc_key, product_id, component, platform)
    select t.doc_key, r.product_id, r.component, r.platform
    from jsonb_to_recordset(p_todo) t(doc_key text, doc jsonb, withdrawn boolean)
    cross join lateral vuln.redhat_relationships(t.doc) r
    where not t.withdrawn;
    insert into vuln_rh_listed (doc_key, status, product_id)
    select t.doc_key, l.status, l.product_id
    from jsonb_to_recordset(p_todo) t(doc_key text, doc jsonb, withdrawn boolean)
    cross join lateral vuln.redhat_listed(t.doc, t.doc_key) l
    where not t.withdrawn;
    analyze vuln_rh_product;
    analyze vuln_rh_rel;
    analyze vuln_rh_listed;

    -- What each product status says of an rpm (the component) in a stream that is loaded (the platform).
    insert into vuln_rh_entry (doc_key, vuln_id, namespace, name, stream, status, version, product_id)
    select distinct l.doc_key, v.id, c.namespace, c.name, s.stream, l.status, c.version, l.product_id
    from vuln_rh_listed l
    join vuln_rh_rel r on r.doc_key = l.doc_key and r.product_id = l.product_id
    join vuln_rh_product c on c.doc_key = r.doc_key and c.product_id = r.component and c.name is not null
    join vuln_rh_product s on s.doc_key = r.doc_key and s.product_id = r.platform
    join vulnerability v on v.code = l.doc_key
    where s.stream = any (p_streams);
    analyze vuln_rh_entry;

    -- One statement per vulnerability, rpm name and stream, with its ranges.
    with keyed as (
        select e.doc_key, e.vuln_id, e.namespace, e.name, e.stream,
               case when bool_or(e.status = 'affected' or (e.status = 'fixed' and e.version is not null))
                    then 'affected'
                    when bool_or(e.status = 'investigating') then 'investigating'
                    when bool_or(e.status = 'not_affected') then 'not_affected' end as kind
        from vuln_rh_entry e
        group by e.doc_key, e.vuln_id, e.namespace, e.name, e.stream),
    ins as (
        insert into affected (vuln_id, feed, doc_key, entry_no, ecosystem, namespace, name, distro, scheme, status)
        select k.vuln_id, p_feed, k.doc_key,
               (row_number() over (partition by k.doc_key order by k.namespace, k.name, k.stream))::int,
               'rpm', k.namespace, k.name, k.stream, 'rpm',
               case when k.kind = 'not_affected' then 'not_affected' else 'affected' end
        from keyed k
        where k.kind is not null
        returning affected.id, affected.doc_key, affected.namespace, affected.name, affected.distro, affected.status)
    insert into affected_range (affected_id, scheme, introduced, fixed, last_affected, key_rev, readable)
    select distinct i.id, 'rpm', null::text, e.fixed, null::text, 0::smallint, false
    from ins i
    join (select x.doc_key, x.namespace, x.name, x.stream, case when x.status = 'fixed' then x.version end as fixed
          from vuln_rh_entry x
          where (x.status = 'fixed' and x.version is not null and length(x.version) <= 256) or x.status = 'affected') e
      on e.doc_key = i.doc_key and e.namespace = i.namespace and e.name = i.name and e.stream = i.distro
    where i.status = 'affected';

    -- The advisories that fix a product of a statement, and the fixed versions they deliver.
    insert into vuln_rh_patch (doc_key, code, url, released, product_id)
    select t.doc_key, p.code, p.url, p.released, p.product_id
    from jsonb_to_recordset(p_todo) t(doc_key text, doc jsonb, withdrawn boolean)
    cross join lateral vuln.redhat_patches(t.doc, t.doc_key) p
    where not t.withdrawn;
    analyze vuln_rh_patch;

    insert into patch as p (feed, code, url, released)
    select distinct on (x.code) p_feed, x.code, x.url, x.released
    from vuln_rh_patch x
    where exists (select 1 from vuln_rh_entry e
                  where e.doc_key = x.doc_key and e.product_id = x.product_id and e.status = 'fixed')
    order by x.code, x.released desc nulls last, x.url
    on conflict (feed, code) do update set url = excluded.url, released = coalesce(excluded.released, p.released)
    where (p.url, p.released) is distinct from (excluded.url, coalesce(excluded.released, p.released));

    insert into patch_fix (patch_id, affected_id, fixed_version)
    select distinct p.id, a.id, e.version
    from vuln_rh_patch x
    join vuln_rh_entry e on e.doc_key = x.doc_key and e.product_id = x.product_id and e.status = 'fixed'
                        and e.version is not null and length(e.version) <= 256
    join patch p on p.feed = p_feed and p.code = x.code
    join affected a on a.feed = p_feed and a.doc_key = e.doc_key and a.namespace = e.namespace and a.name = e.name
                   and a.distro = e.stream and a.status = 'affected'
    on conflict do nothing;
end $$;

-- Loads a batch of Red Hat CSAF VEX documents (a JSON array, at most a few thousand) for import p_import, as one
-- statement, the way vuln.load_nvd loads NVD records:
-- - a document that cannot be read (not an object, no CVE id, no release date) is counted as failed and noted;
-- - the same CVE twice in the batch: the last one counts;
-- - a document with the same hash as before (vuln.redhat_head: with the streams loaded), or older than the one
--   loaded, is unchanged and writes nothing;
-- - else its vulnerability gets the record of the document (vuln.redhat_record) while no other kind of feed wrote it,
--   and its CVSS data while no other kind of feed wrote those; its statements and the fixes of its advisories are
--   replaced: for each product status of the CVE that names a component with an rpm purl (the architecture is left
--   out) of a product whose stream (vuln.redhat_stream) is in the option `streams`, per rpm name and stream:
--   - `affected` with a range "before the fixed version" per fixed version (the version of the purl, with its epoch),
--     and a range with no bound when a product of the stream is `known_affected` (no fix);
--   - else `affected` with no range when a product is `under_investigation` (matching says "to check");
--   - else `not_affected` (`known_not_affected`, the whole package in that stream);
--   - a product `fixed` whose purl gives no version is left out;
-- - an advisory (RHSA, RHBA, RHEA) of a remediation `vendor_fix` is kept in vuln.patch, and linked to each statement
--   and fixed version of the products it fixes (vuln.patch_fix);
-- - a withdrawn document (a file Red Hat deleted) loses its statements, and a vulnerability that only withdrawn
--   documents name is marked withdrawn (and no longer when a document names it again).
-- Fields Cairn does not read are ignored. Returns the counts `{new, changed, unchanged, withdrawn, failed}`.
create function load_redhat(p_import bigint, p_docs jsonb)
returns jsonb language plpgsql set search_path = vuln, public as $$
declare
    imp         feed_import := running_import(p_import);
    v_streams   text[];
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
    v_streams := vuln.redhat_streams(imp.feed);

    -- 1. The head of each document, and what changed.
    with h as (
        select o.ord, o.d, x.doc_key, x.modified, x.withdrawn, x.hash, x.problem
        from jsonb_array_elements(p_docs) with ordinality o(d, ord)
        cross join lateral vuln.redhat_head(o.d, v_streams) x
    ), good as (
        select distinct on (h.doc_key) h.* from h where h.problem is null order by h.doc_key, h.ord desc
    ), cls as (
        select g.*, f.doc_key is null as is_new, coalesce(f.withdrawn, false) as was_withdrawn,
               coalesce(f.hash = g.hash or f.modified > g.modified, false) as same
        from good g
        left join feed_doc f on f.feed = imp.feed and f.doc_key = g.doc_key
    )
    select (select coalesce(jsonb_agg(jsonb_build_object(
                       'key', coalesce(h.doc_key,
                                       left(vuln.text_or_null(h.d -> 'document' -> 'tracking' -> 'id'), 200)),
                       'problem', h.problem) order by h.ord), '[]')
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

        -- 3. The vulnerabilities of live documents. Red Hat writes the record fields while no other kind of feed wrote
        -- them (a field the document does not give keeps its value), and the CVSS fields while no other kind of feed
        -- wrote those.
        insert into vulnerability as v (code, summary, published, modified, cvss_vector, cvss_score, severity, links,
                                        record_feed, cvss_feed)
        select t.doc_key, s.summary, s.published, t.modified, s.vector, s.score, s.severity, s.links, imp.feed,
               case when s.vector is not null then imp.feed end
        from jsonb_to_recordset(v_todo) t(doc_key text, doc jsonb, modified timestamptz, withdrawn boolean)
        cross join lateral vuln.redhat_record(t.doc, t.doc_key) s
        where not t.withdrawn
        on conflict (code) do update set
            summary = case when vuln.redhat_writes(v.record_feed) then coalesce(excluded.summary, v.summary)
                           else v.summary end,
            published = case when vuln.redhat_writes(v.record_feed) then coalesce(excluded.published, v.published)
                             else v.published end,
            modified = case when vuln.redhat_writes(v.record_feed) then excluded.modified else v.modified end,
            links = case when not vuln.redhat_writes(v.record_feed) or excluded.links = '[]' then v.links
                         else excluded.links end,
            record_feed = case when vuln.redhat_writes(v.record_feed) then excluded.record_feed
                               else v.record_feed end,
            cvss_vector = case when vuln.redhat_writes(v.cvss_feed) and excluded.cvss_vector is not null
                               then excluded.cvss_vector else v.cvss_vector end,
            cvss_score = case when vuln.redhat_writes(v.cvss_feed) and excluded.cvss_vector is not null
                              then excluded.cvss_score else v.cvss_score end,
            severity = case when vuln.redhat_writes(v.cvss_feed) and excluded.cvss_vector is not null
                            then excluded.severity
                            when vuln.redhat_writes(v.cvss_feed) and v.cvss_vector is null
                            then coalesce(excluded.severity, v.severity)
                            else v.severity end,
            cvss_feed = case when vuln.redhat_writes(v.cvss_feed) and excluded.cvss_vector is not null
                             then excluded.cvss_feed else v.cvss_feed end
        where vuln.redhat_writes(v.record_feed) or vuln.redhat_writes(v.cvss_feed);

        -- 4. The documents. A withdrawn one keeps the vulnerabilities it named, so that they can be marked.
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

        -- 5. The statements of these documents (and the fixes of their advisories) are replaced.
        delete from affected a
        using jsonb_to_recordset(v_todo) t(doc_key text)
        where a.feed = imp.feed and a.doc_key = t.doc_key;

        perform redhat_statements(imp.feed, v_todo, v_streams);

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

-- 6. Matching: product streams and the vendor feed --------------------------------------------------------------------

-- Replaces vuln.package_statements of migration 0049: a statement of a product stream names the packages of that
-- stream (vuln.stream_holds), and for the packages of a vendor only the statements of the vendor's feed count
-- (vuln.feed_counts). Otherwise the same.
-- The statements of the feeds that name package p_package: by its identity (ecosystem, namespace, name, and its distro
-- or product stream), and, for a package of the ecosystem `cpe`, by its CPE product (the statements of NVD, whose
-- `name` is null).
create or replace function vuln.package_statements(p_package bigint) returns setof vuln.affected
language sql stable parallel safe as $$
    select a.*
    from vuln.package p
    join vuln.affected a on a.ecosystem = p.ecosystem and a.namespace = p.namespace and a.name = p.name
                        and vuln.stream_holds(a.distro, p.ecosystem, p.namespace, p.distro)
    where p.id = p_package and vuln.feed_counts(a.feed, p.ecosystem, p.namespace)
    union all
    select a.*
    from vuln.package p
    join vuln.affected a on a.cpe_vendor = p.cpe_vendor and a.cpe_product = p.cpe_product and a.name is null
    where p.id = p_package and p.ecosystem = 'cpe' and p.cpe_product is not null
$$;

-- Replaces vuln.trg_dirty_statements of migration 0049: a statement of a product stream names the packages of that
-- stream (vuln.stream_holds). Otherwise the same.
-- Statements of a feed added or removed: the packages of the estate they name.
create or replace function trg_dirty_statements() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    insert into vuln.dirty (package_id)
    select distinct p.id
    from changed a
    join vuln.package p on p.ecosystem = a.ecosystem and p.namespace = a.namespace and p.name = a.name
                       and vuln.stream_holds(a.distro, p.ecosystem, p.namespace, p.distro)
    where a.name is not null
    union
    select p.id
    from (select distinct a.cpe_vendor, a.cpe_product from changed a where a.cpe_product is not null) a
    join vuln.package p on p.cpe_vendor = a.cpe_vendor and p.cpe_product = a.cpe_product and p.ecosystem = 'cpe';
    return null;
end $$;

-- Replaces vuln.trg_dirty_ranges of migration 0049: a statement of a product stream names the packages of that
-- stream (vuln.stream_holds). Otherwise the same.
-- Ranges whose keys were computed again (vuln.refresh_range_keys): the packages of their statements.
create or replace function trg_dirty_ranges() returns trigger
language plpgsql set search_path = vuln, public as $$
begin
    insert into vuln.dirty (package_id)
    select p.id
    from (select distinct r.affected_id from changed r) r
    join vuln.affected a on a.id = r.affected_id
    join vuln.package p on p.ecosystem = a.ecosystem and p.namespace = a.namespace and p.name = a.name
                       and vuln.stream_holds(a.distro, p.ecosystem, p.namespace, p.distro)
    union
    select p.id
    from (select distinct r.affected_id from changed r) r
    join vuln.affected a on a.id = r.affected_id and a.name is null
    join vuln.package p on p.cpe_vendor = a.cpe_vendor and p.cpe_product = a.cpe_product and p.ecosystem = 'cpe';
    return null;
end $$;

-- Replaces vuln.match_versions of migration 0049: a statement of a product stream names the packages of that stream
-- (vuln.stream_holds; a vendor package with no distro, each version in the stream its release names, else every
-- stream); for the packages of a vendor only the statements of the vendor's feed count (vuln.feed_counts); an rpm
-- version that gives no epoch takes the epoch of the bound of the range (its fixed version, else its last affected,
-- else its introduced version). Otherwise the same.
-- Matches every version of the packages in the work table vuln_todo_package with the statements of the feeds that
-- name the package (same ecosystem, namespace, name and distro or stream; for the ecosystem `cpe`, the same CPE
-- product), and replaces their rows in version_match. For each version, statement and range: the key of the version
-- in the scheme of the range (the stored key when it is the scheme of the package); the version is in the range when
-- its key is at or above `introduced` (above it when it is excluded), below `fixed` and at or below `last_affected`.
-- Per version, vulnerability and feed:
-- - `affected` when a range of an `affected` statement holds it;
-- - else `to_check` when an `affected` statement cannot say: the version has no key in the scheme of a range, a
--   range cannot be read, or the statement has no range at all. Never "safe";
-- - else `not_affected` when a `not_affected` statement holds it (or has no range: the whole package);
-- - else no row: the feed does not name this version.
-- A match by CPE or in the scheme generic is less exact (`exact` false). `fixed_version` is the lowest `fixed` of the
-- ranges that hold (or may hold) the version, in the scheme of the package. Puts the versions whose answer changed in
-- the work table vuln_changed_version. Returns how many.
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
               false as by_cpe,
               case when p.distro = '' and vendor_kind(p.ecosystem, p.namespace) is not null then a.distro end
                   as by_release
        from vuln_todo_package t
        join package p on p.id = t.package_id
        join affected a on a.ecosystem = p.ecosystem and a.namespace = p.namespace and a.name = p.name
                       and stream_holds(a.distro, p.ecosystem, p.namespace, p.distro)
        where feed_counts(a.feed, p.ecosystem, p.namespace)
        union all
        select p.id, p.scheme, a.id, a.vuln_id, a.feed, a.status, true, null
        from vuln_todo_package t
        join package p on p.id = t.package_id and p.ecosystem = 'cpe' and p.cpe_product is not null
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
            select case when r.scheme = 'rpm' and v.version !~ '^\s*[0-9]+:'
                             and rpm_epoch(coalesce(r.fixed, r.last_affected, r.introduced)) is not null
                        then vuln.version_key('rpm', rpm_epoch(coalesce(r.fixed, r.last_affected, r.introduced))
                                                     || ':' || btrim(v.version))
                        when r.scheme = s.pscheme then v.version_key
                        else vuln.version_key(r.scheme, v.version) end as vk) k
        where s.by_release is null or rpm_release_stream(v.version) is null
              or rpm_release_stream(v.version) = s.by_release),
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

-- Replaces vuln.update_exposures of migration 0049: the package of the CPE name of a component is not used when the
-- component is a package of a vendor (vuln.vendor_kind: an rpm of Red Hat), for which only the vendor's feed counts.
-- Otherwise the same.
-- Opens and closes the exposures of the items in the work table vuln_todo_ci (`inventory`: the software of the item
-- changed in this run). An item has a vulnerability when a list that reaches it (list_ci) holds a version (of the
-- package of a component, or of the package of its CPE name) that a feed says is `affected` or `to_check`
-- (version_match), or holds such a package with no version while a feed names the package (`to_check`); or when the
-- package of its own purl or cpe identifier (ci_package) is in the same case. Retired, disposed and deleted items
-- have none. Then:
-- - an open exposure that is no longer wanted is closed, with its reason: `item_gone` (the item is retired, disposed
--   or deleted); `feed` (the software of the item did not change: the feed did); `fixed` (the item still has a
--   package the vulnerability names, in another version); `list_gone` (no list reaches the item any more, and it has
--   no purl or cpe identifier); else `removed`;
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
    -- The package versions that reach each live item: of its lists (the package of the component and of its CPE
    -- name), and of its own identifiers.
    held as (
        select l.ci_id, i.package_version_id
        from live l
        join list_ci x on x.ci_id = l.ci_id
        join software_item i on i.list_id = x.list_id
        where i.package_version_id is not null
        union all
        select l.ci_id, i.cpe_package_version_id
        from live l
        join list_ci x on x.ci_id = l.ci_id
        join software_item i on i.list_id = x.list_id
        left join package ip on ip.id = i.package_id
        where i.cpe_package_version_id is not null and vendor_kind(ip.ecosystem, ip.namespace) is null
        union all
        select l.ci_id, x.package_version_id
        from live l
        join ci_package x on x.ci_id = l.ci_id
        where x.package_version_id is not null),
    -- The packages with no version that reach each live item.
    no_version as (
        select x.ci_id, i.package_id
        from list_ci x
        join software_item i on i.list_id = x.list_id and i.package_version_id is null and i.package_id is not null
        union all
        select x.ci_id, i.cpe_package_id
        from list_ci x
        join software_item i on i.list_id = x.list_id and i.cpe_package_version_id is null
                             and i.cpe_package_id is not null
        left join package ip on ip.id = i.package_id
        where vendor_kind(ip.ecosystem, ip.namespace) is null
        union all
        select x.ci_id, x.package_id from ci_package x where x.package_version_id is null),
    reason as (
        select h.ci_id, m.vuln_id, m.result = 'to_check' as to_check, m.exact
        from held h
        join version_match m on m.package_version_id = h.package_version_id
        where m.result in ('affected', 'to_check')
        union all
        select l.ci_id, a.vuln_id, true, p.scheme <> 'generic' and a.name is not null
        from live l
        join no_version z on z.ci_id = l.ci_id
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
                                       select i.cpe_package_id
                                       from list_ci x
                                       join software_item i on i.list_id = x.list_id
                                       left join package ip on ip.id = i.package_id
                                       where x.ci_id = e.ci_id and i.cpe_package_id is not null
                                         and vendor_kind(ip.ecosystem, ip.namespace) is null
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

-- Replaces vuln.exposure_json of migration 0049: the package of the CPE name of a component is not a reason when the
-- component is a package of a vendor (vuln.vendor_kind), as in vuln.update_exposures. Otherwise the same.
-- An exposure as JSON, read as the caller: the vulnerability (with its EPSS score), the period, the decision in force
-- (vuln.current_decision), and, while it is open, why: each version (or package with no version) of a list that
-- reaches the item (the package of a component or of its CPE name), or of a purl or cpe identifier of the item, that
-- a feed names, with the feed, the result and the first fixed version.
create or replace function exposure_json(e exposure)
returns jsonb language sql stable set search_path = vuln, public as $$
    select jsonb_build_object(
        'id', e.id, 'opened_at', e.opened_at, 'closed_at', e.closed_at, 'close_reason', e.close_reason,
        'to_check', e.to_check, 'exact', e.exact,
        'decision', (select jsonb_build_object('id', d.id, 'status', d.status, 'justification', d.justification,
                                               'note', d.note, 'expires_at', d.expires_at, 'decided_by', d.decided_by,
                                               'decided_at', d.decided_at)
                     from current_decision d where d.ci_id = e.ci_id and d.vuln_id = e.vuln_id),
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
                left join package ip on ip.id = i.package_id
                cross join lateral (values (i.package_version_id),
                                           (case when vendor_kind(ip.ecosystem, ip.namespace) is null
                                                 then i.cpe_package_version_id end)) h(package_version_id)
                join package_version pv on pv.id = h.package_version_id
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
                      select x.list_id, i.cpe_package_id, s.code, s.label
                      from list_ci x
                      join software_item i on i.list_id = x.list_id and i.cpe_package_id is not null
                                           and i.cpe_package_version_id is null
                      join software_list l on l.id = x.list_id
                      join recon.source s on s.id = l.source_id
                      left join package ip on ip.id = i.package_id
                      where x.ci_id = e.ci_id and vendor_kind(ip.ecosystem, ip.namespace) is null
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
