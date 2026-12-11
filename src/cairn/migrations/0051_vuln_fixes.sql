-- Software inventory and CVEs, step 9: fixed versions and patches (roadmap 5.4, part 1, ADR 0047), in the schema
-- `vuln`.
--
-- - `vuln.ci_version` (view): the package versions an item holds: of the components of the lists that reach it (and of
--   the CPE product of a component, when the component is not a package of a vendor), and of its own purl or cpe
--   identifiers. The same sources as the reasons of an exposure (vuln.update_exposures, vuln.exposure_json).
-- - `vuln.missing_patch` (view): the advisories (vuln.patch, step 8) an item misses: an open exposure of the item,
--   not decided `not_affected` or `false_positive`, whose version a feed says is `affected` with a first fixed version
--   (vuln.version_match.fixed_version) that an advisory delivers for the statement that decided the match
--   (vuln.patch_fix). A host at the fixed version has no match, so it misses no advisory.
-- - `vuln.ci_fixes_json`: the fixes of one item (`GET /cis/{ci_id}/fixes`): per package version with open
--   vulnerabilities, the recommended upgrade, the lowest of the fixed versions the feeds give that fixes the most of
--   them (a fixed version fixes a vulnerability when no range of a statement of the vulnerability holds it; a version
--   that a range of another vulnerability holds is never given), with the vulnerabilities that have no fixed version;
--   and the advisories the item misses.
-- - `vuln.patches_json`: the advisories that items the caller reads miss, with how many items miss each
--   (`GET /patches`); `vuln.patch_items_json`: the items that miss one advisory (`GET /patches/items`).
--
-- Nothing is stored: fixes and missing advisories are read from the matches of step 4 and the advisories of step 8, so
-- there is nothing to keep in step (ADR 0047).
--
-- Who reads (ADR 0017, docs/data-access.md rule 13): the views have `security_invoker = true`; every reader joins
-- `cmdb.ci` as the caller and reads `exposure`, `list_ci`, `software_item` and `ci_package` through their policies, so
-- a unit sees only the fixes and the missing advisories of the items it reads, and every count is a count of them. No
-- function here is SECURITY DEFINER. No new extension.
--
-- Undo: drop the functions vuln.patch_items_json, vuln.patches_json, vuln.ci_fixes_json, vuln.fixes_of,
-- vuln.severity_rank, then the views
-- vuln.missing_patch and vuln.ci_version. No data changes.

set local search_path = vuln, public;

-- 1. What an item holds -----------------------------------------------------------------------------------------------

create view ci_version with (security_invoker = true) as
select x.ci_id, i.package_version_id
from vuln.list_ci x
join vuln.software_item i on i.list_id = x.list_id
where i.package_version_id is not null
union all
select x.ci_id, i.cpe_package_version_id
from vuln.list_ci x
join vuln.software_item i on i.list_id = x.list_id
left join vuln.package ip on ip.id = i.package_id
where i.cpe_package_version_id is not null and vuln.vendor_kind(ip.ecosystem, ip.namespace) is null
union all
select x.ci_id, x.package_version_id
from vuln.ci_package x
where x.package_version_id is not null;
comment on view ci_version is
    'The package versions an item holds: of the lists that reach it (and the CPE product of a component that is not a '
    'package of a vendor), and of its own purl or cpe identifiers. A version on two lists is there twice';
grant select on ci_version to cairn_scoped;

-- 2. Advisories an item misses ----------------------------------------------------------------------------------------

-- The advisory is the one linked to the statement that decided the match (version_match.affected_id) and its first
-- fixed version: for Red Hat, the statement of the product stream of the package.
create view missing_patch with (security_invoker = true) as
select c.id as ci_id, c.org_id, e.vuln_id, h.package_version_id, m.feed, m.fixed_version, f.patch_id
from vuln.exposure e
join cmdb.ci c on c.id = e.ci_id and c.deleted_at is null
join vuln.ci_version h on h.ci_id = e.ci_id
join vuln.version_match m on m.package_version_id = h.package_version_id and m.vuln_id = e.vuln_id
join vuln.patch_fix f on f.affected_id = m.affected_id and f.fixed_version = m.fixed_version
where e.closed_at is null and m.result = 'affected' and m.fixed_version is not null
  and not exists (select 1 from vuln.current_decision d
                  where d.ci_id = e.ci_id and d.vuln_id = e.vuln_id and d.status in ('not_affected', 'false_positive'));
comment on view missing_patch is
    'The advisories an item misses: per open exposure (not decided not affected or false positive), version held and '
    'advisory that delivers the first fixed version above it. Rows repeat when a version is on two lists';
grant select on missing_patch to cairn_scoped;

-- 3. Fixes of an item -------------------------------------------------------------------------------------------------

-- The fixed versions of package version p_version, and which of its vulnerabilities p_vulns each one fixes. The
-- statements are the `affected` statements of the feeds that count for the package (vuln.package_statements; for a
-- vendor package with no distro, those of the stream its release names, as vuln.match_versions does). The candidates
-- are the fixed versions of their ranges, of any vulnerability, in the scheme of the package, at or above p_floor (the
-- lowest first fixed version above the installed one). A candidate fixes a vulnerability of p_vulns when no range of
-- its statements holds it; a statement with no range (every version), a range that cannot be read, or a range in a
-- scheme where the candidate has no key holds it: the safe side. A candidate that a readable range of another
-- vulnerability holds (one the feeds do not name on the installed version: the upgrade would bring it) is never
-- given. Rows (fixed_version, fixed_key, vuln_id).
create function fixes_of(p_version bigint, p_vulns bigint[], p_floor bytea)
returns table (fixed_version text, fixed_key bytea, vuln_id bigint)
language sql stable set search_path = vuln, public as $$
    with pkg as (
        select v.version, p.id as package_id, p.scheme, p.ecosystem, p.namespace, p.distro
        from package_version v
        join package p on p.id = v.package_id
        where v.id = p_version),
    statement as materialized (
        select a.id, a.vuln_id
        from pkg k
        cross join lateral package_statements(k.package_id) a
        where a.status = 'affected'
          and (k.distro <> '' or vendor_kind(k.ecosystem, k.namespace) is null
               or rpm_release_stream(k.version) is null or rpm_release_stream(k.version) = a.distro)),
    -- The vulnerabilities the feeds name on the installed version (decided or not): an upgrade does not bring them.
    held as materialized (
        select m.vuln_id from version_match m
        where m.package_version_id = p_version and m.result in ('affected', 'to_check')),
    candidate as materialized (
        select distinct r.fixed, r.fixed_key
        from statement s
        join affected_range r on r.affected_id = s.id
        cross join pkg k
        where r.scheme = k.scheme and r.readable and r.fixed_key is not null and r.fixed_key >= p_floor),
    -- The candidates that a range of another vulnerability holds. Only the ranges that may reach p_floor.
    brought as materialized (
        select distinct c.fixed_key
        from candidate c
        cross join pkg k
        join statement s on s.vuln_id <> all (p_vulns) and s.vuln_id not in (select h.vuln_id from held h)
        join affected_range r on r.affected_id = s.id and r.readable
        cross join lateral (
            select case when r.scheme = k.scheme then c.fixed_key
                        else vuln.version_key(r.scheme, c.fixed) end as ck) x
        where (r.scheme <> k.scheme
               or ((r.fixed_key is null or r.fixed_key > p_floor) and (r.last_key is null or r.last_key >= p_floor)))
          and x.ck is not null
          and (r.introduced_key is null or x.ck > r.introduced_key
               or (x.ck = r.introduced_key and not r.introduced_excluded))
          and (r.fixed_key is null or x.ck < r.fixed_key)
          and (r.last_key is null or x.ck <= r.last_key))
    select c.fixed, c.fixed_key, u.vuln_id
    from candidate c
    cross join unnest(p_vulns) u(vuln_id)
    cross join pkg k
    where c.fixed_key not in (select b.fixed_key from brought b)
      and not exists (
        select 1
        from statement s
        left join affected_range r on r.affected_id = s.id
        cross join lateral (
            select case when r.scheme = k.scheme then c.fixed_key
                        else vuln.version_key(r.scheme, c.fixed) end as ck) x
        where s.vuln_id = u.vuln_id
          and (r.id is null or not r.readable or x.ck is null
               or ((r.introduced_key is null or x.ck > r.introduced_key
                    or (x.ck = r.introduced_key and not r.introduced_excluded))
                   and (r.fixed_key is null or x.ck < r.fixed_key)
                   and (r.last_key is null or x.ck <= r.last_key))))
$$;

-- The fixes of item p_ci, read as the caller; null when the caller may not read the item. Only the open exposures
-- count, without those decided `not_affected` or `false_positive`.
-- - `open`: how many open exposures count.
-- - `packages`: per package version the item holds that a feed says is affected (or to check) by one of them: its
--   vulnerabilities, each with the first fixed version above the installed one (null when no feed gives one); the
--   recommended upgrade (`upgrade_to`): among the fixed versions of the feeds from the lowest of those up
--   (vuln.fixes_of), the one that fixes the most of the vulnerabilities, the lowest first; how many it fixes, and how
--   many have no fixed version. Most known exploited, then most vulnerabilities first, at most 500 package versions.
-- - `patches`: the advisories the item misses (vuln.missing_patch), with the vulnerabilities each fixes on the item
--   and the package versions it upgrades; newest first.
-- - `feeds`: the date of the data of the feeds that give fixed versions.
create function ci_fixes_json(p_ci uuid)
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
    with item as (
        select c.id from cmdb.ci c where c.id = p_ci),
    -- The open exposures of the item, without those decided not affected or false positive.
    open_vuln as materialized (
        select e.vuln_id
        from item i
        join exposure e on e.ci_id = i.id and e.closed_at is null
        where not exists (select 1 from current_decision d
                          where d.ci_id = e.ci_id and d.vuln_id = e.vuln_id
                            and d.status in ('not_affected', 'false_positive'))),
    -- What the feeds say of the versions the item holds, for these vulnerabilities.
    said as materialized (
        select distinct h.package_version_id, m.vuln_id, m.result, m.fixed_version, m.fixed_key
        from ci_version h
        join version_match m on m.package_version_id = h.package_version_id
        join open_vuln o on o.vuln_id = m.vuln_id
        where h.ci_id = p_ci and m.result in ('affected', 'to_check')),
    -- Per version and vulnerability: to check when every feed says so; the first fixed version of the feeds.
    per_vuln as materialized (
        select s.package_version_id, s.vuln_id, bool_and(s.result = 'to_check') as to_check,
               (array_agg(s.fixed_version order by s.fixed_key) filter (where s.fixed_key is not null))[1]
                   as fixed_version
        from said s
        group by s.package_version_id, s.vuln_id),
    -- Per version: its vulnerabilities and the lowest first fixed version, then what each fixed version fixes.
    per_version as materialized (
        select s.package_version_id, array_agg(distinct s.vuln_id) as vulns,
               (array_agg(s.fixed_key order by s.fixed_key) filter (where s.fixed_key is not null))[1] as floor
        from said s
        group by s.package_version_id),
    fixed as materialized (
        select v.package_version_id, f.fixed_version, f.fixed_key, f.vuln_id
        from per_version v
        cross join lateral fixes_of(v.package_version_id, v.vulns, v.floor) f
        where v.floor is not null),
    best as (
        select distinct on (f.package_version_id) f.package_version_id, f.fixed_version, f.fixed_key,
               count(*) as fixes
        from fixed f
        group by f.package_version_id, f.fixed_version, f.fixed_key
        order by f.package_version_id, count(*) desc, f.fixed_key, f.fixed_version),
    package_row as (
        select v.package_version_id, pv.version, p.purl_base, p.ecosystem, p.namespace, p.name, p.distro, p.scheme,
               cardinality(v.vulns) as vulns, b.fixed_version as upgrade_to, coalesce(b.fixes, 0) as fixes,
               b.fixed_key as upgrade_key,
               (select count(*) from per_vuln x
                where x.package_version_id = v.package_version_id and x.fixed_version is null) as no_fix,
               (select count(*) from per_vuln x
                where x.package_version_id = v.package_version_id and x.to_check) as to_check,
               (select count(*) from per_vuln x join vulnerability u on u.id = x.vuln_id
                where x.package_version_id = v.package_version_id and u.kev_added is not null) as kev
        from per_version v
        join package_version pv on pv.id = v.package_version_id
        join package p on p.id = pv.package_id
        left join best b on b.package_version_id = v.package_version_id),
    package_page as (
        select r.* from package_row r
        order by r.kev desc, r.vulns desc, r.purl_base, r.version, r.package_version_id
        limit 500),
    -- The advisories the item misses.
    gap as materialized (
        select distinct g.patch_id, g.vuln_id, g.package_version_id, g.fixed_version
        from missing_patch g
        where g.ci_id = p_ci)
    select case when exists (select 1 from item) then jsonb_build_object(
        'ci_id', p_ci,
        'open', (select count(*) from open_vuln),
        'packages_total', (select count(*) from package_row),
        'packages', (select coalesce(jsonb_agg(jsonb_build_object(
                         'purl', r.purl_base, 'ecosystem', r.ecosystem, 'namespace', r.namespace, 'name', r.name,
                         'distro', r.distro, 'version', r.version,
                         'upgrade_to', r.upgrade_to, 'fixes', r.fixes, 'no_fix', r.no_fix, 'to_check', r.to_check,
                         'vulnerabilities', (select coalesce(jsonb_agg(jsonb_build_object(
                                       'code', u.code, 'severity', u.severity, 'cvss_score', u.cvss_score,
                                       'kev_added', u.kev_added, 'to_check', x.to_check,
                                       'fixed_version', x.fixed_version,
                                       'fixed_by_upgrade', exists (
                                           select 1 from fixed f
                                           where f.package_version_id = r.package_version_id
                                             and f.fixed_key = r.upgrade_key and f.fixed_version = r.upgrade_to
                                             and f.vuln_id = x.vuln_id))
                                       order by u.kev_added is null, u.cvss_score desc nulls last, u.code), '[]')
                                   from per_vuln x
                                   join vulnerability u on u.id = x.vuln_id
                                   where x.package_version_id = r.package_version_id))
                         order by r.kev desc, r.vulns desc, r.purl_base, r.version, r.package_version_id), '[]')
                     from package_page r),
        'patches', (select coalesce(jsonb_agg(jsonb_build_object(
                        'code', p.code, 'title', p.title, 'url', p.url, 'released', p.released, 'feed', p.feed,
                        'vulnerabilities', (select coalesce(jsonb_agg(distinct u.code order by u.code), '[]')
                                            from gap g join vulnerability u on u.id = g.vuln_id
                                            where g.patch_id = p.id),
                        'packages', (select coalesce(jsonb_agg(jsonb_build_object(
                                         'purl', z.purl_base, 'version', z.version, 'fixed_version', z.fixed_version)
                                         order by z.purl_base, z.version, z.fixed_version), '[]')
                                     from (select distinct k.purl_base, pv.version, g.fixed_version
                                           from gap g
                                           join package_version pv on pv.id = g.package_version_id
                                           join package k on k.id = pv.package_id
                                           where g.patch_id = p.id) z))
                        order by p.released desc nulls last, p.code), '[]')
                    from patch p
                    where p.id in (select g.patch_id from gap g)),
        'feeds', (select coalesce(jsonb_agg(jsonb_build_object('code', f.code, 'label', f.label,
                                                               'data_date', f.data_date)
                                            order by f.sort_order, f.code), '[]')
                  from feed f where f.enabled and f.kind in ('osv', 'nvd', 'redhat'))) end
$$;

-- 4. Advisories the items miss ----------------------------------------------------------------------------------------

-- The rank of a severity, for the order of the lists: critical 4 to none 0, unknown -1.
create function severity_rank(p_severity text) returns int
language sql immutable parallel safe as $$
    select case p_severity when 'critical' then 4 when 'high' then 3 when 'medium' then 2 when 'low' then 1
                           when 'none' then 0 else -1 end
$$;

-- The advisories that the items the caller reads miss (vuln.missing_patch), read as the caller: per advisory, how many
-- items miss it, the vulnerabilities it fixes on them (how many, how many known exploited, the highest severity), and
-- the names of the packages it upgrades (10 at most). Filters: p_orgs (null for every organization the caller reads),
-- p_vuln (only the advisories that fix this vulnerability: a CVE id or an alias), p_q (a part of the advisory id). The
-- advisories that fix a known exploited vulnerability first, then by the highest severity, the number of items and
-- the newest. `items_missing`: the items that miss at least one advisory of the answer.
create function patches_json(p_orgs uuid[], p_vuln text, p_q text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
    with target as (
        select vuln_by_code(p_vuln) as id),
    -- Two branches, so that each is planned with the estimates of its own filter: with no vulnerability, every open
    -- exposure (hash joins); with one, the open exposures of that vulnerability only (its index).
    gap as materialized (
        select g.patch_id, g.ci_id, g.org_id, g.vuln_id, g.package_version_id
        from missing_patch g
        where p_vuln is null
        union all
        select g.patch_id, g.ci_id, g.org_id, g.vuln_id, g.package_version_id
        from missing_patch g
        where g.vuln_id = (select t.id from target t)),
    chosen as materialized (
        select g.patch_id, g.ci_id, g.vuln_id, g.package_version_id
        from gap g
        join patch p on p.id = g.patch_id
        where (p_orgs is null or g.org_id = any (p_orgs))
          and (p_q is null or strpos(lower(p.code), lower(p_q)) > 0)),
    -- The vulnerabilities per advisory first, so that each is read once.
    per_patch as (
        select x.patch_id, x.items, y.vulns, y.kev, y.severity
        from (select g.patch_id, count(distinct g.ci_id) as items from chosen g group by g.patch_id) x
        join (select v.patch_id, count(*) as vulns, count(*) filter (where u.kev_added is not null) as kev,
                     max(severity_rank(u.severity)) as severity
              from (select distinct g.patch_id, g.vuln_id from chosen g) v
              join vulnerability u on u.id = v.vuln_id
              group by v.patch_id) y on y.patch_id = x.patch_id),
    page as materialized (
        select x.*, p.code, p.title, p.url, p.released, p.feed
        from per_patch x
        join patch p on p.id = x.patch_id
        order by x.kev > 0 desc, x.severity desc, x.items desc, p.released desc nulls last, p.code, p.id
        limit p_limit offset p_offset),
    -- The names of the packages of the advisories of the page, read in one pass.
    page_package as materialized (
        select distinct x.patch_id, k.name
        from (select distinct g.patch_id, g.package_version_id
              from chosen g
              where g.patch_id in (select p.patch_id from page p)) x
        join package_version pv on pv.id = x.package_version_id
        join package k on k.id = pv.package_id)
    select jsonb_build_object(
        'total', (select count(*) from per_patch),
        'items_missing', (select count(distinct g.ci_id) from chosen g),
        'limit', p_limit, 'offset', p_offset,
        'feeds', (select coalesce(jsonb_agg(jsonb_build_object('code', f.code, 'label', f.label,
                                                               'data_date', f.data_date)
                                            order by f.sort_order, f.code), '[]')
                  from feed f
                  where f.enabled and exists (select 1 from patch p where p.feed = f.code)),
        'items', (select coalesce(jsonb_agg(jsonb_build_object(
                      'code', g.code, 'title', g.title, 'url', g.url, 'released', g.released, 'feed', g.feed,
                      'items', g.items, 'vulnerabilities', g.vulns, 'known_exploited', g.kev,
                      'severity', case g.severity when 4 then 'critical' when 3 then 'high' when 2 then 'medium'
                                                  when 1 then 'low' when 0 then 'none' end,
                      'packages', (select coalesce(jsonb_agg(z.name order by z.name), '[]')
                                   from (select k.name from page_package k
                                         where k.patch_id = g.patch_id
                                         order by k.name
                                         limit 10) z))
                      order by g.kev > 0 desc, g.severity desc, g.items desc, g.released desc nulls last, g.code,
                               g.patch_id), '[]')
                  from page g))
$$;

-- The items the caller reads that miss advisory p_code (vuln.missing_patch), read as the caller; null when no feed has
-- an advisory with this id. Filters: p_orgs as for vuln.patches_json. The advisory, every vulnerability it fixes
-- (200 at most, from the feed: public data), and a page of the items, the most critical first, each with the
-- vulnerabilities the advisory fixes on it and the package versions it upgrades.
create function patch_items_json(p_code text, p_orgs uuid[], p_limit int, p_offset int)
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
    with target as (
        select p.* from patch p where p.code = p_code),
    gap as materialized (
        select distinct g.ci_id, g.vuln_id, g.package_version_id, g.fixed_version
        from missing_patch g
        where g.patch_id in (select t.id from target t)
          and (p_orgs is null or g.org_id = any (p_orgs))),
    found as (
        select c.id, c.name, c.org_id, c.criticality, k.code as class_code, k.label as class_label
        from (select distinct g.ci_id from gap g) x
        join cmdb.ci c on c.id = x.ci_id
        join cmdb.ci_class k on k.id = c.class_id),
    page as (
        select f.* from found f
        order by cmdb.criticality_rank(f.criticality) desc nulls last, lower(f.name), f.id
        limit p_limit offset p_offset)
    select case when exists (select 1 from target) then jsonb_build_object(
        'patch', (select jsonb_build_object('code', t.code, 'title', t.title, 'url', t.url, 'released', t.released,
                                            'feed', t.feed)
                  from target t order by t.feed limit 1),
        'vulnerabilities', (select coalesce(jsonb_agg(jsonb_build_object(
                                'code', z.code, 'severity', z.severity, 'cvss_score', z.cvss_score,
                                'kev_added', z.kev_added)
                                order by z.kev_added is null, z.cvss_score desc nulls last, z.code), '[]')
                            from (select u.code, u.severity, u.cvss_score, u.kev_added
                                  from vulnerability u
                                  where u.id in (select a.vuln_id
                                                 from patch_fix f
                                                 join affected a on a.id = f.affected_id
                                                 where f.patch_id in (select t.id from target t))
                                  order by u.kev_added is null, u.cvss_score desc nulls last, u.code
                                  limit 200) z),
        'total', (select count(*) from found), 'limit', p_limit, 'offset', p_offset,
        'items', (select coalesce(jsonb_agg(jsonb_build_object(
                      'ci', jsonb_build_object('id', g.id, 'name', g.name, 'class_code', g.class_code,
                                               'class_label', g.class_label, 'organization_id', g.org_id,
                                               'organization_name', party.organization_name(g.org_id),
                                               'criticality', g.criticality),
                      'vulnerabilities', (select coalesce(jsonb_agg(distinct u.code order by u.code), '[]')
                                          from gap x join vulnerability u on u.id = x.vuln_id
                                          where x.ci_id = g.id),
                      'packages', (select coalesce(jsonb_agg(jsonb_build_object(
                                       'purl', z.purl_base, 'version', z.version, 'fixed_version', z.fixed_version)
                                       order by z.purl_base, z.version, z.fixed_version), '[]')
                                   from (select distinct k.purl_base, pv.version, x.fixed_version
                                         from gap x
                                         join package_version pv on pv.id = x.package_version_id
                                         join package k on k.id = pv.package_id
                                         where x.ci_id = g.id) z))
                      order by cmdb.criticality_rank(g.criticality) desc nulls last, lower(g.name), g.id), '[]')
                  from page g)) end
$$;
