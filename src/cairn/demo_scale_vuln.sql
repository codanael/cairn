-- Libraries and CVE data at the goal size (docs/sizing.md), for the estate of demo_scale.sql. Loaded by
-- `python -m cairn.demo --scale`, after demo_scale.sql, which makes the prod instances this file gives a list to.
--
-- The shape, all of it a parameter (cairn.demo sets them with `select set_config('demo.scale_...', ...)`):
--   packages          demo.scale_packages (100000) Maven-style libraries, each with demo.scale_versions_per (10)
--                     versions: 1,000,000 library versions (`vuln.package_version`)
--   lists             one SBOM per prod instance (demo.scale_apps, 3000), each with demo.scale_list_items (333)
--                     libraries: 1,000,000 lines "application holds library" (`vuln.software_item`)
--   common libraries  the first 2% of the packages: 60% of the libraries of a list come from them, with a bias to the
--                     very first ones (the square of an even spread), so many applications share them. The other 40% are
--                     a long tail, almost one application each.
--   versions in use   a list holds version (list * 3 + package) mod 8 of a package, so versions 8 and 9 are not in
--                     use yet: a run of upgrades (cairn.demo `scale_upgrade`) moves most of them up.
--   CVE data          demo.scale_cves (100000) vulnerabilities; the first demo.scale_cves_estate (20000) are about
--                     libraries of the estate (a range of 1 to 3 versions of 8), the others about libraries it does not
--                     hold (demo.scale_filler_ranges (2) ranges each): the match job has to read them and skip them.
-- Deterministic: arithmetic only, no random(). Libraries are invented (`org.demo.*`, CVE codes `CVE-2090-*`).
-- Not idempotent: cairn.demo runs it once, and only on a database without these libraries.
select cmdb.begin_change('demo-data', 'Load libraries and CVE data at the goal size', gen_random_uuid(), null);

create temp table scale_v on commit drop as select
    current_setting('demo.scale_packages')::int as pkgs, current_setting('demo.scale_versions_per')::int as vers,
    current_setting('demo.scale_list_items')::int as items, current_setting('demo.scale_apps')::int as lists,
    current_setting('demo.scale_cves')::int as cves, current_setting('demo.scale_cves_estate')::int as estate,
    current_setting('demo.scale_filler_ranges')::int as ranges, greatest(1, current_setting('demo.scale_packages')::int / 50) as common;

-- 1. Libraries and their versions. The trigger of package_version writes the sort key of each version.
insert into vuln.package (ecosystem, namespace, name, distro, purl_base, scheme)
select 'maven', 'org.demo.' || (array['core', 'web', 'data', 'json', 'log', 'crypto', 'net', 'test', 'util', 'xml'])[1 + p % 10],
       (array['kit', 'client', 'server', 'codec', 'engine', 'bridge', 'parser', 'pool', 'cache', 'mapper'])[1 + p / 10 % 10]
       || '-' || p,
       '',
       'pkg:maven/org.demo.' || (array['core', 'web', 'data', 'json', 'log', 'crypto', 'net', 'test', 'util', 'xml'])[1 + p % 10]
       || '/' || (array['kit', 'client', 'server', 'codec', 'engine', 'bridge', 'parser', 'pool', 'cache', 'mapper'])[1 + p / 10 % 10]
       || '-' || p,
       'maven'
from scale_v, generate_series(0, pkgs - 1) p
order by p;
create temp table scale_pkg on commit drop as
select row_number() over (order by id) - 1 as idx, id from vuln.package where purl_base like 'pkg:maven/org.demo.%';
create unique index on scale_pkg (idx);
insert into vuln.package_version (package_id, version, key_rev)
select x.id, '1.' || j, 0 from scale_pkg x, scale_v, generate_series(0, vers - 1) j;
analyze vuln.package, vuln.package_version, scale_pkg;

-- 2. The lists: one per prod instance, the instance with the lowest names first.
create temp table gen_upload on commit drop as
select recon.add_upload('sbom-upload', 'sbom', 'scale-seed', '{}'::jsonb) as up;
create temp table scale_list on commit drop as
select row_number() over (order by c.name) - 1 as rn, c.id as ci_id, c.org_id, c.name
from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id and k.code = 'application_instance', scale_v
where c.name like 'demo-big-app-%-prod' and c.deleted_at is null
order by c.name limit (select lists from scale_v);
insert into vuln.software_list (source_id, record_id, run_id, kind, subject_ci_id, org_id, subject_name, format,
                                spec_version, doc_hash, item_count, unidentified_count, received_by)
select (u.up ->> 'source_id')::smallint, (u.up ->> 'record_id')::bigint, (u.up ->> 'run_id')::bigint, 'sbom', l.ci_id,
       l.org_id, l.name, 'CycloneDX', '1.6', sha256(convert_to(l.name, 'UTF8')), 0, 0, 'demo-data'
from scale_list l, gen_upload u;
insert into vuln.list_ci (list_id, ci_id, org_id, via)
select s.id, s.subject_ci_id, s.org_id, 'subject' from vuln.software_list s where s.received_by = 'demo-data';

-- 3. The lines: slot s of list L is a common library for s mod 5 < 3, else a library of the tail.
insert into vuln.software_item (list_id, item_key, package_id, package_version_id, direct, scope)
select s.id, 'v' || v.id, pk.id, v.id, x.slot < 40, 'required'
from scale_list l
join vuln.software_list s on s.subject_ci_id = l.ci_id and s.received_by = 'demo-data'
cross join scale_v
cross join generate_series(0, scale_v.items - 1) as x(slot)
cross join lateral (
    select case when x.slot % 5 < 3
                then floor(scale_v.common * power(((l.rn * 131 + x.slot * 7919) % 10007) / 10007.0, 2))::int
                else scale_v.common + (l.rn * 7907 + x.slot * 104729) % (scale_v.pkgs - scale_v.common) end as idx) pick
join scale_pkg pk on pk.idx = pick.idx
join vuln.package_version v on v.package_id = pk.id and v.version = '1.' || ((l.rn * 3 + pick.idx) % 8)
on conflict do nothing;
update vuln.software_list s set item_count = n.c
from (select list_id, count(*) as c from vuln.software_item group by list_id) n
where n.list_id = s.id and s.received_by = 'demo-data';

-- 4. The CVE feed. The statements about libraries of the estate come first, the others are filler.
insert into vuln.vulnerability (code, severity, cvss_score)
select 'CVE-2090-' || lpad(n::text, 6, '0'),
       case when n % 20 = 0 then 'critical' when n % 4 = 1 then 'high' when n % 2 = 0 then 'medium' else 'low' end,
       case when n % 20 = 0 then 9.0 + n % 10 / 10.0 when n % 4 = 1 then 7.0 + n % 20 / 10.0
            when n % 2 = 0 then 4.0 + n % 30 / 10.0 else 1.0 + n % 30 / 10.0 end
from scale_v, generate_series(1, cves) n;
insert into vuln.feed_doc (feed, doc_key, hash, vuln_ids)
select 'osv-maven', 'GEN-' || n, sha256(convert_to(n::text, 'UTF8')), array[v.id]
from scale_v cross join generate_series(1, cves) n join vuln.vulnerability v on v.code = 'CVE-2090-' || lpad(n::text, 6, '0');
insert into vuln.affected (vuln_id, feed, doc_key, entry_no, ecosystem, namespace, name, scheme)
select v.id, 'osv-maven', 'GEN-' || n, 1, 'maven', p.namespace, p.name, 'maven'
from scale_v cross join generate_series(1, estate) n
join vuln.vulnerability v on v.code = 'CVE-2090-' || lpad(n::text, 6, '0')
join scale_pkg pk on pk.idx = case when n % 5 < 3
        then floor(common * power(((n * 7919) % 10007) / 10007.0, 2))::int
        else common + (n * 104729) % (pkgs - common) end
join vuln.package p on p.id = pk.id;
insert into vuln.affected_range (affected_id, scheme, introduced, fixed, key_rev, readable)
select a.id, 'maven', '1.' || (n % 6), '1.' || (n % 6 + 1 + n % 3), 0, false
from vuln.affected a
cross join lateral (select substr(a.doc_key, 5)::int as n) x(n)
where a.doc_key like 'GEN-%';

-- The statements about libraries the estate does not hold, without the triggers (keys from a small table of bounds).
set local session_replication_role = replica;
insert into vuln.affected (vuln_id, feed, doc_key, entry_no, ecosystem, namespace, name, scheme)
select v.id, 'osv-maven', 'FILL-' || n, 1, 'maven', 'com.example.other', 'other-' || (n % 18000), 'maven'
from scale_v cross join generate_series(estate + 1, cves) n join vuln.vulnerability v on v.code = 'CVE-2090-' || lpad(n::text, 6, '0');
create temp table gen_bound on commit drop as
select b, '1.' || b as version, vuln.version_key('maven', '1.' || b) as key from generate_series(0, 20) b;
insert into vuln.affected_range (affected_id, scheme, introduced, fixed, introduced_key, fixed_key, key_rev, readable)
select a.id, 'maven', lo.version, hi.version, lo.key, hi.key, 1, true
from vuln.affected a cross join scale_v
cross join generate_series(0, ranges - 1) r
join gen_bound lo on lo.b = r * 2 % 20
join gen_bound hi on hi.b = r * 2 % 20 + 1
where a.doc_key like 'FILL-%';
