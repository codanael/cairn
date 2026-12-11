-- Software inventory and CVEs, step 5: the CVE page ranked by business impact (roadmap 5.3, part 2, ADR 0043), in the
-- schema `vuln`.
--
-- - `vuln.ci_reach`: for each item with an open exposure and each organization it can impact, the highest business
--   criticality among the items of that organization its failure impacts (the item itself counts), and the business
--   services of that organization it impacts. The worker fills it (job `vuln.reach`, and after each match for the
--   items that have no row yet) with the impact walk `cmdb.impacted_by_set` on the full graph, as the owner (the
--   trusted evaluation of ADR 0018). A caller reads a row only when it reads both organizations.
-- - `vuln.refresh_reach(before, limit)`: computes the rows of a batch of exposed items.
-- - Read functions for `GET /vulnerabilities` (the ranked list), `GET /vulnerabilities/detail` (one vulnerability:
--   its record, what each feed says, the business services at risk with the reviewed walk
--   `cmdb.impacted_by_set_full`, masked) and `GET /vulnerabilities/exposed` (its exposed items, paged).
-- - `party.ci_contact_info`: the live contacts of items, published by the party module for other modules (the owner
--   of an exposed item). A view with the rights of the caller.
-- - The matcher also takes the items with a software list whose row in cmdb.ci changed since its last run (with a
--   margin of 15 minutes for transactions still open then): a retired or deleted item that comes back is matched
--   again at the next run, not at the weekly full run. `vuln.match_mark` keeps the time of the last run.
--
-- Replaces (from its latest definition): vuln.run_match of migration 0046 (the items whose row changed). Otherwise
-- the same.
--
-- Who reads (ADR 0017, docs/data-access.md rule 13): `ci_reach` holds data of two organizations: row level security
-- with a policy for `cairn_scoped` that needs both in `rights.read_orgs()`. Only the worker writes it. `match_mark`
-- holds no data of an organization, and only the worker reads and writes it. Every read function runs as the caller
-- and joins `cmdb.ci` as the caller. No function here is SECURITY DEFINER. No new extension.
--
-- Undo: drop the functions vuln.refresh_reach, vuln.reach_level, vuln.vuln_by_code, vuln.vulnerabilities_json,
-- vuln.vulnerability_detail_json and vuln.vulnerability_exposed_json; drop the tables vuln.ci_reach and
-- vuln.match_mark and the view party.ci_contact_info; delete the schedule vuln_reach; create vuln.run_match again from migration 0046. No data of a person or an item is lost: ci_reach is
-- derived and computed again by the job.

set local search_path = vuln, public;

-- 0. Published by the party module ------------------------------------------------------------------------

-- The live contacts of items as other modules may read them (ADR 0003): the vuln module names the owner of an exposed
-- item. Part of the public interface of the party module: its columns only grow. It runs with the rights of the
-- caller, so the policies of ci_contact and party apply through it.
create view party.ci_contact_info with (security_invoker = true) as
select k.ci_id, k.role, r.label as role_label, r.sort_order, k.party_id, p.kind as party_kind, p.name as party_name
from party.ci_contact k
join party.party p on p.id = k.party_id
join party.contact_role r on r.code = k.role
where k.deleted_at is null;
comment on view party.ci_contact_info is
    'Published interface of the party module: the live contacts of items (role, person or team), for other modules';
grant select on party.ci_contact_info to cairn_scoped;

-- 1. Business reach -------------------------------------------------------------------------------------------------

create table ci_reach (
    ci_id           uuid not null references cmdb.ci on delete cascade,
    org_id          uuid not null,  -- the organization of the exposed item; a party.organization_info
    impacted_org_id uuid not null,  -- the organization of the impacted items of this row
    crit_rank       smallint not null check (crit_rank between 0 and 4),
    service_rank    smallint not null check (service_rank between 0 and 4),
    services        int not null check (services >= 0),
    items           int not null check (items >= 1),
    computed_at     timestamptz not null default now(),
    primary key (ci_id, impacted_org_id)
);
comment on table ci_reach is
    'What the failure of an exposed item impacts, per organization: the highest criticality (the item itself counts) '
    'and the business services. Written by the worker on the full graph; read only when both organizations are read';
comment on column ci_reach.crit_rank is
    'The highest criticality among the impacted items of impacted_org_id (cmdb.criticality_rank: 4 critical to 1 '
    'low; 0 none)';
comment on column ci_reach.service_rank is 'The highest criticality among the impacted business services; 0 none';
comment on column ci_reach.services is 'How many business services of impacted_org_id the item impacts';
comment on column ci_reach.items is 'How many items of impacted_org_id are counted (the item itself included)';
create index ci_reach_computed on ci_reach (computed_at);

alter table ci_reach enable row level security;
grant select on ci_reach to cairn_scoped;
create policy ci_reach_read on ci_reach for select to cairn_scoped
    using (org_id = any ((select rights.read_orgs())::uuid[])
           and impacted_org_id = any ((select rights.read_orgs())::uuid[]));

-- The word of a rank of cmdb.criticality_rank (4 critical to 1 low); null for 0 or null.
create function reach_level(p_rank int)
returns text language sql immutable as $$
    select case p_rank when 4 then 'critical' when 3 then 'high' when 2 then 'medium' when 1 then 'low' end
$$;

-- Computes the business reach (ci_reach) of at most p_limit items with an open exposure whose rows are older than
-- p_before, or missing, or of another organization than the exposures of the item (it moved): `-infinity` takes only
-- the items with no row of their organization (after a match), the start of a nightly job takes them all, in batches.
-- For each item: the item itself and every item its failure impacts (cmdb.impacted_by_set, the walk of migration
-- 0004, at most 50 steps, on the full graph: the worker runs as the owner, so no policy hides a part of it), grouped
-- by the organization of the impacted item. An item always gets the row of its own organization, so a batch never
-- takes the same item twice. Also removes the rows of items with no open exposure. Returns how many items it
-- computed. One at a time (an advisory lock of the transaction).
create function refresh_reach(p_before timestamptz, p_limit int)
returns int language plpgsql set search_path = vuln, public as $$
declare
    n int;
begin
    perform pg_advisory_xact_lock(7466340466911453187);  -- one at a time ("vuln.reach")
    create temp table if not exists vuln_reach_todo (ci_id uuid primary key, org_id uuid not null) on commit drop;
    truncate vuln_reach_todo;

    delete from ci_reach r
    where not exists (select 1 from exposure e where e.ci_id = r.ci_id and e.closed_at is null);

    insert into vuln_reach_todo (ci_id, org_id)
    select o.ci_id, o.org_id
    from (select distinct on (e.ci_id) e.ci_id, e.org_id
          from exposure e
          where e.closed_at is null
          order by e.ci_id, e.org_id) o
    where not exists (select 1 from ci_reach r
                      where r.ci_id = o.ci_id and r.org_id = o.org_id and r.impacted_org_id = o.org_id
                        and r.computed_at >= p_before)
    order by o.ci_id
    limit p_limit;
    get diagnostics n = row_count;
    if n = 0 then
        return 0;
    end if;

    delete from ci_reach r using vuln_reach_todo t where r.ci_id = t.ci_id;
    insert into ci_reach (ci_id, org_id, impacted_org_id, crit_rank, service_rank, services, items)
    select t.ci_id, t.org_id, case when x.self then t.org_id else c.org_id end,
           coalesce(max(cmdb.criticality_rank(c.criticality)), 0),
           coalesce(max(cmdb.criticality_rank(c.criticality)) filter (where x.service), 0),
           count(*) filter (where x.service),
           count(*)
    from vuln_reach_todo t
    cross join lateral (
        select t.ci_id as id
        union
        select i.ci_id from cmdb.impacted_by_set(array[t.ci_id], 50) i) r
    join cmdb.ci c on c.id = r.id
    cross join lateral (
        select r.id = t.ci_id as self, cmdb.class_under(c.class_id, 'business_service') as service) x
    group by t.ci_id, t.org_id, case when x.self then t.org_id else c.org_id end;
    return n;
end $$;

-- The item itself is counted in the organization of its exposures (the matcher keeps it the one of the item). The
-- grouping above puts it there even in the short time before the matcher corrects a move.

-- 2. The matcher takes the items whose row changed -----------------------------------------------------------------

-- When the matcher last looked at the rows of the items (one row). Only the worker reads and writes it.
create table match_mark (
    id            boolean primary key default true check (id),
    items_seen_at timestamptz not null
);
comment on table match_mark is
    'One row: the start of the last run of the matcher, to find the items whose row changed since (vuln.run_match)';
insert into match_mark (items_seen_at) values (now());
alter table match_mark enable row level security;

-- Replaces vuln.run_match of migration 0046: a run that is not full also takes the items with a software list whose
-- row in cmdb.ci changed (cmdb.ci.updated_at, set by every change of the row: lifecycle, deleted_at, organization)
-- since 15 minutes before the start of the last run. So a retired or deleted item that comes back (lifecycle or
-- restore) is matched again at the next run (the hourly sweep at the latest), not at the weekly full run. The margin
-- covers a transaction that was still open when the last run started (its updated_at is the start of that
-- transaction); a transaction open longer than that is caught by the weekly full run. Taking an item twice is safe:
-- its exposures only change when they are not right. No trigger on cmdb tables and no index: the list of items with a
-- software list (list_ci) is read, and each item through the primary key of cmdb.ci. Otherwise the same.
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
        select distinct x.ci_id, false from list_ci x
        on conflict do nothing;
    else
        -- The items with a list whose row changed since the last run (with the margin): an item that comes back.
        select m.items_seen_at - interval '15 minutes' into since from match_mark m where m.id;
        insert into vuln_todo_ci (ci_id, inventory)
        select distinct x.ci_id, false
        from list_ci x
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

-- 3. Reading ----------------------------------------------------------------------------------------------------------

-- The vulnerability named p_code: its code, else an alias of it (`GHSA-...`; the lowest id when an alias names
-- several). Both through an index (vulnerability.code, vuln_alias_alias of migration 0044).
create function vuln_by_code(p_code text)
returns bigint language sql stable set search_path = vuln, public as $$
    select coalesce((select v.id from vulnerability v where v.code = p_code),
                    (select min(a.vuln_id) from vuln_alias a where a.alias = p_code))
$$;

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
create function vulnerabilities_json(p_orgs uuid[], p_severity text, p_kev boolean, p_criticality text, p_class text,
                                     p_status text, p_q text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
    with open_exposure as materialized (
        select e.ci_id, e.vuln_id, e.to_check, c.criticality
        from exposure e
        join cmdb.ci c on c.id = e.ci_id and c.deleted_at is null
        where e.closed_at is null
          and (p_orgs is null or c.org_id = any (p_orgs))
          and (p_class is null or cmdb.class_under(c.class_id, p_class))
          and (coalesce(p_status, 'all') = 'all' or e.to_check = (p_status = 'to_check'))),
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

-- One vulnerability (named by its code or an alias), for the CVE page, as the caller reads it: the record (with its
-- EPSS score and aliases), what each feed says (its statements and ranges, with the date of the data of the feed),
-- the counts of the open exposures the caller reads (p_orgs: only of these organizations, null for all), per
-- organization, and the business services at risk: one call of the reviewed walk cmdb.impacted_by_set_full from the
-- exposed items, joined to cmdb.ci as the caller. Impacted items of organizations the caller may not read are only
-- counted (`hidden`), never named. `reach_criticality` is the highest criticality among the exposed items and the
-- impacted items the caller reads: live and exact, like the impact page. Null when there is no such vulnerability.
-- No JIT: the walk is estimated at 1,000 rows, which made the planner compile this small read.
create function vulnerability_detail_json(p_code text, p_orgs uuid[])
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
    with target as (
        select v.* from vulnerability v where v.id = vuln_by_code(p_code)),
    exposed as materialized (
        select e.ci_id, e.to_check, c.org_id, c.criticality, c.class_id
        from target t
        join exposure e on e.vuln_id = t.id and e.closed_at is null
        join cmdb.ci c on c.id = e.ci_id and c.deleted_at is null
        where p_orgs is null or c.org_id = any (p_orgs)),
    walk as materialized (
        select w.ci_id, w.depth
        from cmdb.impacted_by_set_full(array(select x.ci_id from exposed x), 50) w
        where exists (select 1 from exposed)),
    shown as materialized (
        select w.ci_id, w.depth, c.name, c.criticality, c.org_id, c.class_id
        from walk w join cmdb.ci c on c.id = w.ci_id),
    services as (
        select s.* from shown s where cmdb.class_under(s.class_id, 'business_service')
        union all
        select x.ci_id, 0, c.name, c.criticality, c.org_id, c.class_id
        from exposed x join cmdb.ci c on c.id = x.ci_id
        where cmdb.class_under(x.class_id, 'business_service'))
    select jsonb_build_object(
        'code', t.code, 'summary', t.summary, 'severity', t.severity, 'cvss_score', t.cvss_score,
        'cvss_vector', t.cvss_vector, 'published', t.published, 'modified', t.modified, 'withdrawn', t.withdrawn,
        'kev_added', t.kev_added, 'kev_due', t.kev_due, 'kev_ransomware', t.kev_ransomware,
        'epss_score', p.score, 'epss_percentile', p.percentile, 'epss_as_of', p.as_of, 'links', t.links,
        'aliases', (select coalesce(jsonb_agg(distinct a.alias), '[]') from vuln_alias a where a.vuln_id = t.id),
        'statements', (
            select coalesce(jsonb_agg(jsonb_build_object(
                       'feed', a.feed, 'feed_label', f.label, 'data_date', f.data_date, 'doc_key', a.doc_key,
                       'ecosystem', a.ecosystem, 'namespace', a.namespace, 'name', a.name, 'distro', a.distro,
                       'cpe_vendor', a.cpe_vendor, 'cpe_product', a.cpe_product, 'status', a.status,
                       'ranges', (select coalesce(jsonb_agg(jsonb_build_object(
                                                     'introduced', r.introduced, 'fixed', r.fixed,
                                                     'last_affected', r.last_affected) order by r.id), '[]')
                                  from affected_range r where r.affected_id = a.id))
                       order by f.sort_order, a.feed, a.doc_key, a.entry_no), '[]')
            from (select a.* from affected a where a.vuln_id = t.id
                  order by a.feed, a.doc_key, a.entry_no limit 100) a
            left join feed f on f.code = a.feed),
        'feeds', (select coalesce(jsonb_agg(jsonb_build_object('code', f.code, 'label', f.label,
                                                               'data_date', f.data_date)
                                            order by f.sort_order, f.code), '[]')
                  from feed f where f.enabled),
        'exposed_items', (select count(*) from exposed),
        'to_check', (select count(*) from exposed x where x.to_check),
        'organizations', (
            select coalesce(jsonb_agg(jsonb_build_object('id', o.org_id, 'name', party.organization_name(o.org_id),
                                                         'items', o.n)
                                      order by party.organization_name(o.org_id), o.org_id), '[]')
            from (select x.org_id, count(*) as n from exposed x group by x.org_id) o),
        'reach_criticality', reach_level((
            select max(cmdb.criticality_rank(z.criticality))
            from (select x.criticality from exposed x union all select s.criticality from shown s) z)),
        'impacted', (select count(*) from shown),
        'hidden', (select count(*) from walk) - (select count(*) from shown),
        'services', (
            select coalesce(jsonb_agg(jsonb_build_object(
                       'id', s.ci_id, 'name', s.name, 'criticality', s.criticality, 'depth', s.depth,
                       'organization_id', s.org_id, 'organization_name', party.organization_name(s.org_id))
                       order by cmdb.criticality_rank(s.criticality) desc nulls last, lower(s.name), s.ci_id), '[]')
            from (select * from services order by cmdb.criticality_rank(criticality) desc nulls last, lower(name), ci_id
                  limit 200) s),
        'services_total', (select count(*) from services))
    from target t
    left join epss p on p.code = t.code
$$;

-- The exposed items of one vulnerability (named by its code or an alias) that the caller reads, a page of them: each
-- open exposure with its item (class, organization, criticality, its first contact by role order: the owner when it
-- has one), the business criticality its failure reaches in the organizations the caller reads (ci_reach, and the item
-- itself), and why (vuln.exposure_json: the package, the version, the fixed version, the source). Highest reach
-- first, then the criticality of the item, the ones to check last, then the name. Filters as vulnerabilities_json
-- (null for none). Null when there is no such vulnerability.
create function vulnerability_exposed_json(p_code text, p_orgs uuid[], p_class text, p_status text, p_limit int,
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
          and (coalesce(p_status, 'all') = 'all' or e.to_check = (p_status = 'to_check'))),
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

-- 4. Jobs -------------------------------------------------------------------------------------------------------------

-- The job vuln.match computes the reach of the items that have none after each match; the nightly job vuln.reach
-- computes it again for every exposed item, because relationships and criticality change.
insert into jobs.job_schedule (name, kind, description, payload, cron)
values ('vuln_reach', 'vuln.reach',
        'Compute again what the failure of each exposed item impacts, for the ranking of vulnerabilities', '{}',
        '40 2 * * *');
