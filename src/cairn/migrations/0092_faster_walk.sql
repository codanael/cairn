-- Phase 9, step 19: the walk of the links at 50,000 items (docs/briefs/p9s19-walk.md, docs/sizing.md).
--
-- 1. cmdb.impacted_by_set (migration 0055) joined the table of flows (542 rows) first, by a nested loop, at every
--    level of the walk and again to find the providers of each impacted item: about 900,000 pairs of classes tested
--    per level. The flow of a (relationship type, class, class) is now one lookup in a jsonb map built once.
--    The walk of the biggest datacenter (19,935 items) went from about 1.4 s to about 0.65 s (load average 9-12).
--    The part that finds who is reached and from whom is a function of its own, cmdb.impact_tree, that also walks
--    from many starts at once (p_each: one tree per start).
-- 2. cmdb.single_points_of_failure (migration 0005) called the whole walk once per failed host or datacenter
--    (63 walks, 80,000 rows, with paths and severities it did not read). It now makes one multi-start tree walk and
--    climbs the parents for the rows it reports. It also sets `jit = off` (as migrations 0047, 0074 and 0090 do) and
--    finds the classes under `host` and `datacenter` once, not for each item. 9.3 s -> 1.8 s (see docs/sizing.md);
--    most of the rest is ha_eval, whose cost is in the scenarios, not in a stored result to add.
-- 3. cmdb.ha_eval (migration 0090): the classes cluster, server, vmware_cluster and openshift_workload are found once
--    (as host and location are), the tests "is a host / a place" are hashed lookups, and the code of each
--    instance is joined to its message by a hash, not by 500,000 tests. 2.9 s -> 2.7 s for 30,244 scenarios; one VM takes 24 ms (20 ms before).
-- Same signatures, same rows, same rights (no SET clause but `jit = off` on the report; the wrappers *_full are unchanged).
-- Undo: apply impacted_by_set of migration 0055, ha_eval of migration 0090 and single_points_of_failure of migration
-- 0005 again, then drop function cmdb.impact_tree.
set local search_path = cmdb, public;

-- New: cmdb.impact_tree, who is reached by the walk and from whom (no paths, no severity). No SET clause, as the walk.
create or replace function impact_tree(p_cis uuid[], p_max_depth int default 10, p_each boolean default false)
returns table (sid uuid, depth int, id uuid, parent uuid, via smallint)
language sql stable as $$
    with recursive
    flow as materialized (
        select coalesce(jsonb_object_agg(f.rel_type_id || '.' || f.source_class_id || '.' || f.target_class_id,
                                         f.impact_flows), '{}') as j
        from cmdb.rel_flow f),
    ops as materialized (select array_agg(code) as codes from cmdb.lifecycle_state where is_operational),
    roots as (
        select case when p_each then c.id else p_cis[1] end as sid, array_agg(c.id) as ids
        from cmdb.ci c where c.id = any (p_cis) and c.deleted_at is null group by 1),
    bfs(sid, depth, ids, parents, vias, seen) as (
        select r.sid, 0, r.ids, array[]::uuid[], array[]::smallint[], r.ids from roots r
        union all
        select b.sid, b.depth + 1, n.ids, n.parents, n.vias, b.seen || n.ids
        from bfs b
        cross join lateral (
            select coalesce(array_agg(f.dep order by f.dep), '{}') as ids,
                   coalesce(array_agg(f.prov order by f.dep), '{}') as parents,
                   coalesce(array_agg(f.via order by f.dep), '{}') as vias
            from (
                select distinct on (e.dep) e.dep, e.prov, e.via
                from (
                    select s.id as dep, fr.id as prov, r.rel_type_id as via
                    from unnest(b.ids) as fr(id)
                    join cmdb.ci_rel r on r.target_ci_id = fr.id and r.deleted_at is null
                                      and (r.attrs ->> 'criticality') is distinct from 'optional'
                    join cmdb.ci s on s.id = r.source_ci_id and s.deleted_at is null
                                  and s.lifecycle = any ((select codes from ops)::text[])
                    join cmdb.ci g on g.id = r.target_ci_id
                    cross join flow fl
                    where fl.j ->> (r.rel_type_id || '.' || s.class_id || '.' || g.class_id) in ('to_source', 'both')
                    union all
                    select g.id, fr.id, r.rel_type_id
                    from unnest(b.ids) as fr(id)
                    join cmdb.ci_rel r on r.source_ci_id = fr.id and r.deleted_at is null
                                      and (r.attrs ->> 'criticality') is distinct from 'optional'
                    join cmdb.ci g on g.id = r.target_ci_id and g.deleted_at is null
                                  and g.lifecycle = any ((select codes from ops)::text[])
                    join cmdb.ci s on s.id = r.source_ci_id
                    cross join flow fl
                    where fl.j ->> (r.rel_type_id || '.' || s.class_id || '.' || g.class_id) in ('to_target', 'both')
                ) e
                left join unnest(b.seen) as sn(id) on sn.id = e.dep
                where sn.id is null
                order by e.dep, e.prov, e.via
            ) f
        ) n
        where b.depth < p_max_depth and cardinality(b.ids) > 0
    )
    select b.sid, b.depth, u.id, u.parent, u.via
    from bfs b cross join lateral unnest(b.ids, b.parents, b.vias) as u(id, parent, via)
    where b.depth > 0
$$;

-- Every CI impacted if all of p_cis fail, once each. depth, path (CI ids from a failing CI to this one) and
-- via (relationship types crossed) come from a breadth-first walk: a CI is visited once, whatever the number
-- of routes to it. Impact flows along edges as rel_flow says; deleted and non-operational CIs neither carry
-- nor receive it. A relationship whose `criticality` is `optional` carries no impact (not walked, not a provider).
--
-- severity: a CI is `down` when a group of its providers is lost, else `degraded`. Providers are the CIs
-- impact flows from, grouped by relationship type (and by side for asymmetric types). A group is lost when
-- any provider is down (all_required) or all providers are down (any_of), counting only the providers whose link is
-- not soft (an any_of group with a soft link is never lost; soft: `criticality` is `degraded`); it is impaired when
-- any provider is impaired. The statuses only grow, so the fixpoint is reached by recomputing, at each round, the
-- groups that have a provider whose status just changed. Severity is computed inside p_max_depth.
create or replace function impacted_by_set(p_cis uuid[], p_max_depth int default 10)
returns table (ci_id uuid, depth int, path uuid[], via text[], severity text)
language sql stable as $$
    with recursive
    flow as materialized (
        select coalesce(jsonb_object_agg(f.rel_type_id || '.' || f.source_class_id || '.' || f.target_class_id,
                                         jsonb_build_array(f.impact_flows, t.is_symmetric, t.provider_mode)), '{}') as j
        from cmdb.rel_flow f join cmdb.rel_type t on t.id = f.rel_type_id),
    ops as materialized (select array_agg(code) as codes from cmdb.lifecycle_state where is_operational),
    roots as (select c.id from cmdb.ci c where c.id = any (p_cis) and c.deleted_at is null),
    tree as materialized (select t.depth, t.id, t.parent, t.via from cmdb.impact_tree(p_cis, p_max_depth, false) t),
    paths(id, depth, path, via) as (
        select t.id, t.depth, array[t.parent, t.id], array[t.via] from tree t where t.depth = 1
        union all
        select t.id, t.depth, p.path || t.id, p.via || t.via
        from paths p join tree t on t.parent = p.id and t.depth = p.depth + 1
    ),
    -- who each impacted CI depends on, through relationships still alive and operational; soft: a link whose
    -- criticality is `degraded`
    prov as materialized (
        select s.id as x, r.rel_type_id, case when (fl.j -> k.key ->> 1)::boolean then 'b' else 's' end as side,
               fl.j -> k.key ->> 2 as provider_mode, g.id as provider,
               coalesce(r.attrs ->> 'criticality' = 'degraded', false) as soft
        from tree m
        join cmdb.ci_rel r on r.source_ci_id = m.id and r.deleted_at is null
                          and (r.attrs ->> 'criticality') is distinct from 'optional'
        join cmdb.ci s on s.id = r.source_ci_id
        join cmdb.ci g on g.id = r.target_ci_id and g.deleted_at is null
                      and (g.lifecycle = any ((select codes from ops)::text[]) or g.id = any (p_cis))
        cross join flow fl
        cross join lateral (select r.rel_type_id || '.' || s.class_id || '.' || g.class_id as key) k
        where fl.j -> k.key ->> 0 in ('to_source', 'both')
        union all
        select g.id, r.rel_type_id, case when (fl.j -> k.key ->> 1)::boolean then 'b' else 't' end,
               fl.j -> k.key ->> 2, s.id, coalesce(r.attrs ->> 'criticality' = 'degraded', false)
        from tree m
        join cmdb.ci_rel r on r.target_ci_id = m.id and r.deleted_at is null
                          and (r.attrs ->> 'criticality') is distinct from 'optional'
        join cmdb.ci g on g.id = r.target_ci_id
        join cmdb.ci s on s.id = r.source_ci_id and s.deleted_at is null
                      and (s.lifecycle = any ((select codes from ops)::text[]) or s.id = any (p_cis))
        cross join flow fl
        cross join lateral (select r.rel_type_id || '.' || s.class_id || '.' || g.class_id as key) k
        where fl.j -> k.key ->> 0 in ('to_target', 'both')
    ),
    -- down: lost; impaired: down or degraded; changed: what moved in the last round
    sev(down, impaired, changed) as (
        select array(select id from roots), array(select id from roots), array(select id from roots)
        union all
        select s.down || n.new_down, s.impaired || n.new_impaired, n.changed
        from sev s
        cross join lateral (
            select coalesce(array_agg(g.x) filter (where g.is_down and wd.id is null), '{}') as new_down,
                   coalesce(array_agg(g.x) filter (where g.is_impaired and wi.id is null), '{}') as new_impaired,
                   coalesce(array_agg(g.x) filter (where (g.is_down and wd.id is null)
                                                      or (g.is_impaired and wi.id is null)), '{}') as changed
            from (
                select x, bool_or(grp_down) as is_down, bool_or(grp_impaired) as is_impaired
                from (
                    select p.x,
                           case p.provider_mode
                               when 'any_of' then count(*) = count(d.id) and not bool_or(p.soft)
                               else count(d.id) filter (where not p.soft) > 0 end as grp_down,
                           count(i.id) > 0 as grp_impaired
                    from (select distinct q.x from prov q join unnest(s.changed) as c(id) on c.id = q.provider) tc
                    join prov p on p.x = tc.x
                    left join unnest(s.down) as d(id) on d.id = p.provider
                    left join unnest(s.impaired) as i(id) on i.id = p.provider
                    group by p.x, p.rel_type_id, p.side, p.provider_mode
                ) grp
                group by x
            ) g
            left join unnest(s.down) as wd(id) on wd.id = g.x
            left join unnest(s.impaired) as wi(id) on wi.id = g.x
        ) n
        where cardinality(n.changed) > 0
    ),
    final as (select s.down from sev s order by cardinality(s.impaired) + cardinality(s.down) desc limit 1)
    select p.id, p.depth, p.path,
           array(select t.code from unnest(p.via) with ordinality as v(id, n)
                 join cmdb.rel_type t on t.id = v.id order by v.n),
           case when dn.id is null then 'degraded' else 'down' end
    from paths p
    left join (select d.id from final f cross join lateral unnest(f.down) as d(id)) dn on dn.id = p.id
$$;

-- Replaces cmdb.ha_eval of migration 0090.
create or replace function ha_eval(p_failed uuid[], p_joint boolean default true)
returns table (sid uuid, ci_id uuid, outcome text, reason text)
language sql stable set plan_cache_mode = force_custom_plan as $$
    with recursive
    sc as (select case when p_joint then p_failed[1] else x end as sid, x from unnest(p_failed) as u(x)),
    -- the classes under `host` and `location`, found once (the call per item cost 1.5 of 4 s)
    kc as materialized (select k.id, cmdb.class_under(k.id, 'host') as is_host, cmdb.class_under(k.id, 'location') as is_place,
                               cmdb.class_under(k.id, 'cluster') as is_cluster, cmdb.class_under(k.id, 'server') as is_server,
                               cmdb.class_under(k.id, 'vmware_cluster') as is_vmc,
                               cmdb.class_under(k.id, 'openshift_workload') as is_os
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
        join live cl on cl.id = r.g and cl.class_id in (select id from kc where is_cluster)
        join rel m on m.code = 'member_of' and m.g = cl.id
        join hosts on hosts.id = m.s
        where r.code = 'runs_on'),
    tot as (select w, count(distinct h) as total from place group by w),
    cl as (
        select p.w, count(distinct p.c) as n,
               min((c.attrs ->> 'replicas')::int) as min_replicas,
               coalesce(bool_or(c.attrs ->> 'replicas' is null), false) as replicas_missing,
               count(distinct p.c) filter (where c.class_id in (select id from kc where is_os)) as n_os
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
                                                 and s.class_id in (select id from kc where is_server)
                                                 and not exists (select 1 from hf f2 where f2.sid = p.sid and f2.h = s.id))
                                       then 'yes' else 'no' end as st
                              from rel m join live v on v.id = m.g and v.class_id in (select id from kc where is_vmc)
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

-- Replaces cmdb.single_points_of_failure of migration 0005.
create or replace function single_points_of_failure(p_max_depth int default 50)
returns table (ci_id uuid, spof_id uuid, outcome text, reason text, path uuid[])
language sql stable set jit = off as $$
    with recursive
    -- the classes under `host` and `datacenter`, found once, not for each item
    kc as materialized (select k.id from cmdb.ci_class k
                        where cmdb.class_under(k.id, 'host') or cmdb.class_under(k.id, 'datacenter')),
    cand as (select c.id from cmdb.ci c where c.deleted_at is null and c.class_id in (select id from kc)),
    e as (
        select h.sid, h.ci_id, h.outcome, h.reason
        from cmdb.ha_eval((select coalesce(array_agg(id), '{}') from cand), false) h
        join cmdb.ci c on c.id = h.ci_id join cmdb.ci_class k on k.id = c.class_id
        where h.outcome in ('stops', 'unknown') and k.code in ('application', 'business_service')),
    t as materialized (
        select w.sid, w.id, w.parent
        from cmdb.impact_tree((select coalesce(array_agg(distinct e.sid), '{}') from e), p_max_depth, true) w),
    -- from each reported item up the tree to its failed host: the path, from the item to the host
    climb(sid, ci_id, cur, path, outcome, reason) as (
        select e.sid, e.ci_id, e.ci_id, array[e.ci_id], e.outcome, e.reason from e
        union all
        select k.sid, k.ci_id, t.parent, k.path || t.parent, k.outcome, k.reason
        from climb k join t on t.sid = k.sid and t.id = k.cur),
    -- an item the walk does not reach (the depth, or a link the walk does not follow) has an empty path, as before
    paths as (
        select distinct on (x.sid, x.ci_id) x.sid, x.ci_id, x.outcome, x.reason, x.path
        from (select k.sid, k.ci_id, k.outcome, k.reason, k.path, 0 as pri from climb k where k.cur = k.sid
              union all
              select e.sid, e.ci_id, e.outcome, e.reason, '{}'::uuid[], 1 from e) x
        order by x.sid, x.ci_id, x.pri)
    select p.ci_id, p.sid, p.outcome, p.reason, p.path from paths p
    union all
    select c.id, null, 'unknown', 'no host or cluster is recorded for ' || c.name, array[c.id]
    from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id
    where c.deleted_at is null and k.code in ('application_instance', 'database_instance')
      and not exists (select 1 from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id
                      join cmdb.ci g on g.id = r.target_ci_id and g.deleted_at is null
                      join cmdb.lifecycle_state ls on ls.code = g.lifecycle and ls.is_operational
                      where t.code = 'runs_on' and r.source_ci_id = c.id and r.deleted_at is null)
$$;
