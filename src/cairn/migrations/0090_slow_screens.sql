-- Phase 9, step 2, part 2: the slow screens at 50,000 items (docs/sizing.md, "Slowest screens").
--
-- 1. The CVE list (`GET /vulnerabilities`) took 2.8 s for an administrator. The 1.7 million open exposures were
--    copied to a temporary file (a materialized step) and read three times: to find the exposed items, to count per
--    vulnerability, and to count the items again with a sort that spilled to disk. Now the exposed items (about
--    3,000) are found first by an index probe per item, with their level computed once per item (not once per
--    exposure: the call of criticality_rank per row cost 0.15 s). The exposures are read in one pass, by vulnerability.
--    The count of items is the count of exposed items when no filter removed a vulnerability.
--    The answers do not change. The function also sets plan_cache_mode = force_custom_plan: from the 6th call on one
--    connection PostgreSQL would reuse a generic plan, which reads the exposures once per item (75 s instead of 1.2 s).
-- Undo: apply the vulnerabilities_json of migration 0074 again (and see 2 below).
set local search_path = vuln, public;

-- Replaces vuln.vulnerabilities_json of migration 0074 (same signature and result).
create or replace function vulnerabilities_json(p_orgs uuid[], p_severity text, p_kev boolean, p_criticality text, p_class text,
                                     p_status text, p_q text, p_limit int, p_offset int, p_decision text default 'open',
                                     p_service text default null, p_undecided boolean default false,
                                     p_opened_since date default null, p_mine boolean default false,
                                     p_epss_min double precision default null,
                                     p_epss_max double precision default null, p_feed text default null)
returns jsonb language sql stable set search_path = vuln, public set jit = off
    set plan_cache_mode = force_custom_plan as $$
    with decided as materialized (
        select d.ci_id, d.vuln_id, d.status from current_decision d),
    -- The caller's items (only with p_mine): the roles of "My items" of Home.
    mine as materialized (
        select distinct ct.ci_id
        from party.ci_contact ct
        where coalesce(p_mine, false)
          and ct.party_id = any ((select rights.caller_parties())::uuid[])
          and ct.role in ('owner', 'business_owner', 'technical_owner', 'support_team')
          and ct.deleted_at is null),
    -- The items with an open exposure (about 3,000 of 50,000), with their reach in the organizations the caller
    -- reads (the policy of ci_reach) and the item itself (also before the worker computed its rows). Their level is
    -- computed here, once per item, not once per exposure.
    item as materialized (
        select c.id as ci_id, greatest(coalesce(r.crit, 0), coalesce(cmdb.criticality_rank(c.criticality), 0)) as crit,
               coalesce(r.service, 0) as service, r.computed_at
        from cmdb.ci c
        left join (select x.ci_id, max(x.crit_rank) as crit, max(x.service_rank) as service,
                          min(x.computed_at) as computed_at
                   from ci_reach x group by x.ci_id) r on r.ci_id = c.id
        where c.deleted_at is null
          and exists (select 1 from exposure e where e.ci_id = c.id and e.closed_at is null)
          and (p_orgs is null or c.org_id = any (p_orgs))
          and (p_class is null or cmdb.class_under(c.class_id, p_class))),
    open_exposure as not materialized (
        select e.ci_id, e.vuln_id, e.to_check, i.crit, i.service, i.computed_at,
               coalesce(d.status in ('risk_accepted', 'mitigated'), false) as accepted, e.opened_at,
               d.status as decision
        from exposure e
        join item i on i.ci_id = e.ci_id
        left join decided d on d.ci_id = e.ci_id and d.vuln_id = e.vuln_id
        where e.closed_at is null
          and (coalesce(p_status, 'all') = 'all' or (p_status = 'exact' and e.exact)
               or (p_status in ('affected', 'to_check') and e.to_check = (p_status = 'to_check')))
          and (coalesce(p_decision, 'open') = 'all'
               or coalesce(d.status in ('not_affected', 'false_positive'), false) = (p_decision = 'dismissed'))),
    -- The filters of U14 in a second step, over the open exposures above (the step of migration 0049, unchanged but
    -- for two columns), read by each step below. In the step above, their predicates lowered the estimate of the
    -- exposures (200,000 open ones: 3975 -> 1004 rows), and the plan joined the items by one index scan per exposure
    -- instead of a hash join: slower by half with no such filter (review of U14, checked by
    -- tests/test_vuln_page_scale.py). Not materialized: a copy of 200,000 rows took 70 ms.
    exposed as not materialized (
        select o.ci_id, o.vuln_id, o.to_check, o.crit, o.service, o.computed_at, o.accepted
        from open_exposure o
        where (not coalesce(p_undecided, false) or o.decision is null)
          and (p_opened_since is null or o.opened_at >= (p_opened_since::timestamp at time zone 'UTC'))
          and (not coalesce(p_mine, false) or o.ci_id in (select m.ci_id from mine m))),
    -- The reach of each exposed item, in the organizations the caller reads (the policy of ci_reach), and the item
    -- itself (also before the worker computed its rows).
    item_reach as (
        select o.ci_id, min(o.computed_at) as computed_at from exposed o group by o.ci_id),
    by_vuln as (
        select o.vuln_id, count(*) as items, count(*) filter (where o.to_check) as to_check,
               count(*) filter (where o.accepted) as accepted, max(o.crit) as crit, max(o.service) as service
        from exposed o group by o.vuln_id),
    ranked as materialized (
        select b.vuln_id, b.items, b.to_check, b.accepted, b.crit, b.service, v.code, v.summary, v.severity,
               v.cvss_score, v.published, v.withdrawn, v.kev_added, v.kev_due, v.kev_ransomware, p.score as epss,
               p.percentile as epss_percentile
        from by_vuln b
        join vulnerability v on v.id = b.vuln_id
        left join epss p on p.code = v.code
        where (p_severity is null or v.severity = p_severity)
          and (not coalesce(p_kev, false) or v.kev_added is not null)
          and (p_criticality is null or b.crit >= cmdb.criticality_rank(p_criticality))
          and (p_service is null or b.service >= cmdb.criticality_rank(p_service))
          and (p_epss_min is null or p.score >= p_epss_min)
          and (p_epss_max is null or p.score <= p_epss_max)
          and (p_feed is null or exists (select 1 from affected a
                                    where a.vuln_id = v.id and a.feed = p_feed and a.status = 'affected'))
          and (p_q is null or strpos(lower(v.code), lower(p_q)) > 0
               or strpos(lower(coalesce(v.summary, '')), lower(p_q)) > 0
               or exists (select 1 from vuln_alias a
                          where a.vuln_id = v.id and strpos(lower(a.alias), lower(p_q)) > 0))),
    page as (
        select r.* from ranked r
        order by r.accepted = r.items, r.kev_added is null, r.crit desc, r.epss desc nulls last,
                 r.cvss_score desc nulls last, r.items desc, r.code
        limit p_limit offset p_offset)
    select jsonb_build_object(
        'total', (select count(*) from ranked),
        'items_exposed', case when (select count(*) from ranked) = (select count(*) from by_vuln)
                          then (select count(*) from item_reach)
                          else (select count(*) from (select 1 from exposed o
                                where o.vuln_id in (select r.vuln_id from ranked r) group by o.ci_id) x) end,
        'limit', p_limit, 'offset', p_offset, 'decision', coalesce(p_decision, 'open'),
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
                      'accepted', g.accepted,
                      'reach_criticality', reach_level(g.crit), 'service_criticality', reach_level(g.service))
                      order by g.accepted = g.items, g.kev_added is null, g.crit desc, g.epss desc nulls last,
                               g.cvss_score desc nulls last, g.items desc, g.code), '[]')
                  from page g))
$$;

-- 2. cmdb.ha_eval (report of single points of failure): the application step joined `inst` and `tot` by nested loops
--    (320M and 280M rows tested and dropped at 300 failed hosts, 35 of 37 s), and `fh` joined `place` and `hf` by a
--    nested loop (1.2 billion pairs at 50,000 items, 119 s). Now: the two lookups are window functions over one
--    stream; `place` x `hf` is joined once (`ph`); the classes under host and location are found once.
--    Same rows, same answer. ha_eval 119 s -> about 1.6 s. Undo: apply ha_eval of migration 0089 again.
set local search_path = cmdb, public;

-- Replaces cmdb.ha_eval of migration 0089 (the same function; the steps `app`, `kc` and `ph` change).
create or replace function ha_eval(p_failed uuid[], p_joint boolean default true)
returns table (sid uuid, ci_id uuid, outcome text, reason text)
language sql stable set plan_cache_mode = force_custom_plan as $$
    with recursive
    sc as (select case when p_joint then p_failed[1] else x end as sid, x from unnest(p_failed) as u(x)),
    -- the classes under `host` and `location`, found once (the call per item cost 1.5 of 4 s)
    kc as materialized (select k.id, cmdb.class_under(k.id, 'host') as is_host, cmdb.class_under(k.id, 'location') as is_place
                        from cmdb.ci_class k),
    ops as materialized (select array_agg(code) as codes from cmdb.lifecycle_state where is_operational),
    live as not materialized (
        select c.id,
               case when (select rights.read_isolated()) and not c.org_id = any ((select rights.read_orgs())::uuid[])
                    then 'an item of another organization' else c.name end as name,
               c.class_id, c.attrs
        from cmdb.ci c
        where c.deleted_at is null and c.lifecycle = any ((select codes from ops)::text[])),
    hosts as not materialized (select l.id, l.class_id from live l where l.class_id in (select id from kc where is_host)),
    -- the live places: a failure walks down through them to the hosts they hold
    places as not materialized (select l.id from live l where l.class_id in (select id from kc where is_place)),
    rel as not materialized (
        select r.source_ci_id as s, r.target_ci_id as g, t.code
        from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id
        where r.deleted_at is null
          and t.code in ('runs_on', 'located_in', 'member_of', 'depends_on', 'contains')),
    -- the hosts lost in each scenario, found downwards from the failed CIs: a VM on a failed server, a host in
    -- a failed place (at any depth: a room of a building of a site), every member of a failed cluster. Only what
    -- the failure touches is read.
    down(sid, h) as (
        select sid, x from sc
        union
        select d.sid, r.s from down d
        join rel r on r.g = d.h and r.code in ('runs_on', 'located_in', 'member_of')
        where exists (select 1 from hosts where hosts.id = r.s)
           or (r.code = 'located_in' and exists (select 1 from places where places.id = r.s))),
    hf as (select d.sid, d.h from down d join hosts on hosts.id = d.h),
    -- instances running on a lost host, directly or through a cluster it belongs to
    aw as (
        select r.s as w from hf join rel r on r.g = hf.h and r.code = 'runs_on'
        union
        select r.s from hf join rel m on m.s = hf.h and m.code = 'member_of'
        join rel r on r.g = m.g and r.code = 'runs_on'),
    wl as not materialized (
        select l.id, l.name, l.attrs ->> 'ha_mode' as mode from live l
        join cmdb.ci_class k on k.id = l.class_id where k.code in ('application_instance', 'database_instance')),
    wlm as materialized (select id, name, mode from wl),
    place as (
        select r.s as w, r.g as h, null::uuid as c
        from rel r join aw on aw.w = r.s join wl on wl.id = r.s join hosts on hosts.id = r.g where r.code = 'runs_on'
        union
        select r.s, m.s, r.g
        from rel r join aw on aw.w = r.s join wl on wl.id = r.s
        join live cl on cl.id = r.g and cmdb.class_under(cl.class_id, 'cluster')
        join rel m on m.code = 'member_of' and m.g = cl.id
        join hosts on hosts.id = m.s
        where r.code = 'runs_on'),
    tot as (select w, count(distinct h) as total from place group by w),
    cl as (
        select p.w, count(distinct p.c) as n,
               min((c.attrs ->> 'replicas')::int) as min_replicas,
               coalesce(bool_or(c.attrs ->> 'replicas' is null), false) as replicas_missing,
               count(distinct p.c) filter (where cmdb.class_under(c.class_id, 'openshift_workload')) as n_os
        from place p join live c on c.id = p.c group by p.w),
    -- each placement of an instance on a lost host, once: read by `aff` and by `fh`
    ph as (select p.w, p.h, p.c, f.sid from place p join hf f on f.h = p.h),
    aff as (select w, sid, count(distinct h) as failed from ph group by w, sid),
    -- vm_restart: for each failed host, can it restart on another working server?
    fh as (
        select p.w, p.sid,
               case when exists (select 1 from sc where sc.sid = p.sid and sc.x = p.h) then 'no'
                    else coalesce((
                        select case when bool_or(q.st = 'yes') then 'yes' when bool_or(q.st = 'unknown') then 'unknown'
                                    else 'no' end
                        from (select case
                                  when v.attrs ->> 'ha_enabled' is null then 'unknown'
                                  when v.attrs ->> 'ha_enabled' <> 'true' then 'no'
                                  when exists (select 1 from rel m2 join hosts s on s.id = m2.s
                                               where m2.code = 'member_of' and m2.g = v.id
                                                 and cmdb.class_under(s.class_id, 'server')
                                                 and not exists (select 1 from hf f2 where f2.sid = p.sid and f2.h = s.id))
                                       then 'yes' else 'no' end as st
                              from rel m join live v on v.id = m.g and cmdb.class_under(v.class_id, 'vmware_cluster')
                              where m.code = 'member_of' and m.s = p.h) q), 'unknown') end as rs
        from ph p),
    vmr as (select w, sid, count(*) filter (where rs = 'yes') as yes_n, count(*) filter (where rs = 'unknown') as unk_n
            from fh group by w, sid),
    coded as (
        select a.sid, wl.id as w, wl.name, case
            when wl.mode is null then 'mode_missing'
            when wl.mode = 'none' then 'none'
            when wl.mode in ('active_active', 'active_passive') then
                case when t.total >= 2 and t.total > a.failed then wl.mode || '_ok'
                     when t.total < 2 then 'single' else 'all_lost' end
            when wl.mode = 'cluster' then
                case when coalesce(c.n, 0) = 0 then 'no_cluster'
                     when t.total >= 2 and t.total > a.failed then 'cluster_ok' else 'cluster_lost' end
            when wl.mode = 'container_replicas' then
                case when coalesce(c.n_os, 0) = 0 or c.replicas_missing then 'replicas_unknown'
                     when c.min_replicas >= 2 and t.total >= 2 and t.total > a.failed then 'replicas_ok'
                     else 'replicas_lost' end
            when wl.mode = 'vm_restart' then
                case when t.total > a.failed or coalesce(v.yes_n, 0) > 0 then 'vm_ok'
                     when coalesce(v.unk_n, 0) > 0 then 'vm_unknown' else 'vm_no' end
        end as code
        from aff a join wl on wl.id = a.w join tot t on t.w = a.w
        left join cl c on c.w = a.w left join vmr v on v.w = a.w and v.sid = a.sid),
    msg(code, outcome, reason) as (values
        ('mode_missing', 'unknown', 'the HA mode is not set'),
        ('none', 'stops', 'no high availability'),
        ('active_active_ok', 'keeps_working', 'runs on several hosts and one survives'),
        ('active_passive_ok', 'keeps_working', 'a passive host takes over'),
        ('single', 'stops', 'it runs on one host only'),
        ('all_lost', 'stops', 'every host it runs on is lost'),
        ('no_cluster', 'unknown', 'mode is cluster but no cluster is recorded'),
        ('cluster_ok', 'keeps_working', 'another cluster node takes over'),
        ('cluster_lost', 'stops', 'the cluster has one node, or no node survives'),
        ('replicas_unknown', 'unknown', 'the number of replicas or the OpenShift workload is not recorded'),
        ('replicas_ok', 'keeps_working', 'replicas keep running on other nodes'),
        ('replicas_lost', 'stops', 'fewer than 2 replicas, one node, or no node survives'),
        ('vm_ok', 'keeps_working', 'restarts on another host (hypervisor HA)'),
        ('vm_unknown', 'unknown', 'HA is not recorded on the VMware cluster of the VM'),
        ('vm_no', 'stops', 'hypervisor HA cannot restart it')),
    inst as (select c.sid, c.w as id, c.name, m.outcome, m.reason from coded c join msg m using (code)),
    -- an application works while one instance works; an instance not hit works if it has a placement.
    -- The state of each instance (hit: in `inst`; placed: in `tot`) is attached by window functions, not by joins:
    -- the planner expected 1 row from `inst` (17,017 at 50,000 items) and read it once per row of the other side.
    app as (
        select x.sid, x.aid as id,
               case when bool_or(coalesce(x.o, case when x.placed then 'keeps_working' else 'unknown' end)
                                 = 'keeps_working') then 'keeps_working'
                    when bool_or(coalesce(x.o, 'keeps_working') = 'unknown' or (x.o is null and not x.placed))
                         then 'unknown'
                    else 'stops' end as outcome,
               min(coalesce(x.name || ': ' || x.rs, x.name || ': not affected')) as reason
        from (
            select u.kind, u.sid, u.aid, u.name,
                   max(u.o) filter (where u.kind = 'i') over (partition by u.sid, u.w) as o,
                   max(u.rs) filter (where u.kind = 'i') over (partition by u.sid, u.w) as rs,
                   coalesce(bool_or(u.kind = 't') over (partition by u.w), false) as placed
            from (
                select 'p' as kind, i.sid, r.s as aid, w2.id as w, w2.name, null::text as o, null::text as rs
                from (select distinct sid, id from inst) i
                join rel r on r.code = 'contains' and r.g = i.id
                join live a on a.id = r.s and exists (select 1 from cmdb.ci_class k where k.id = a.class_id and k.code = 'application')
                join rel r2 on r2.code = 'contains' and r2.s = r.s
                join wlm w2 on w2.id = r2.g
                union all select 'i', sid, null, id, null, outcome, reason from inst
                union all select 't', null, null, w, null, null, null from tot) u) x
        where x.kind = 'p'
        group by x.sid, x.aid),
    item as (select sid, id, outcome, reason from inst union all select sid, id, outcome, reason from app),
    -- who depends on an affected item, directly or through other dependencies
    dep(s, t) as (
        select r.s, r.g from rel r where r.code = 'depends_on' and r.g in (select id from item)
        union
        select r.s, d.t from dep d join rel r on r.code = 'depends_on' and r.g = d.s),
    allrows as (
        select sid, id, outcome, reason from item
        union all
        select i.sid, d.s, i.outcome,
               case when n.name = 'an item of another organization'
                         and i.reason like 'an item of another organization: %' then i.reason
                    else n.name || ': ' || i.reason end
        from item i join dep d on d.t = i.id join live n on n.id = i.id
        join live s on s.id = d.s),
    ranked as (
        select distinct on (sid, id) sid, id, outcome, reason from allrows
        order by sid, id, case outcome when 'stops' then 3 when 'unknown' then 2 else 1 end desc, reason)
    select sid, id, outcome, reason from ranked
$$;

-- 3. vuln.packages_json (the Software page).
-- The old function counted the versions and items of every package on the 976,883 lines of software (a sort of the
-- whole table) to show 50 of them, and also read the licences of every line. Now the packages the caller sees are
-- found by a lookup per package (software_item_package), the page of 50 is cut, and only these 50 packages count their
-- versions, items and licences. The licences of all the packages are read only when p_licence filters on them.
-- Undo: apply packages_json of migration 0052 again.
set local search_path = vuln, public;

-- Replaces vuln.packages_json of migration 0052 (same arguments, same answer; only the way it reads changes).
create or replace function packages_json(p_q text, p_ecosystem text, p_licence text, p_limit int, p_offset int)
returns jsonb language sql stable set search_path = vuln, public as $$
    with licence_all as (
        select i.package_id, (array_agg(distinct l order by l))[1:50] as licences
        from software_item i
        join list_ci x on x.list_id = i.list_id
        join cmdb.ci c on c.id = x.ci_id and c.deleted_at is null
        cross join unnest(i.licences) l
        where i.package_id is not null and p_licence is not null
        group by i.package_id),
    found as (
        select p
        from package p
        where (p_q is null or strpos(lower(p.purl_base), lower(p_q)) > 0)
          and (p_ecosystem is null or p.ecosystem = p_ecosystem)
          and case when p_licence is null
                   then exists (select 1 from software_item i
                                join list_ci x on x.list_id = i.list_id
                                join cmdb.ci c on c.id = x.ci_id and c.deleted_at is null
                                where i.package_id = p.id)
                   else p.id in (select n.package_id from licence_all n where licence_matches(n.licences, p_licence))
              end),
    page as (
        select f.p from found f
        order by (f.p).ecosystem, (f.p).namespace, (f.p).name, (f.p).distro
        limit p_limit offset p_offset),
    stats as (
        select (g.p).id as package_id, count(distinct i.package_version_id) as versions, count(distinct x.ci_id) as items,
               (array_agg(distinct l order by l) filter (where l is not null))[1:50] as licences
        from page g
        join software_item i on i.package_id = (g.p).id
        join list_ci x on x.list_id = i.list_id
        join cmdb.ci c on c.id = x.ci_id and c.deleted_at is null
        left join lateral unnest(i.licences) l on true
        group by (g.p).id)
    select jsonb_build_object(
        'total', (select count(*) from found), 'limit', p_limit, 'offset', p_offset,
        'items', (select coalesce(jsonb_agg(package_json(g.p) || jsonb_build_object(
                                                'versions', s.versions, 'items', s.items,
                                                'licences', coalesce(to_jsonb(s.licences), '[]'))
                                            order by (g.p).ecosystem, (g.p).namespace, (g.p).name, (g.p).distro),
                                   '[]')
                  from page g
                  join stats s on s.package_id = (g.p).id))
$$;
