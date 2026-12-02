-- High availability: datacenters, clusters, HA mode, and the "what stops if this fails" evaluation.
-- Classes, attributes, relationship types and rules are data (docs/data-model.md principle 1). The evaluation
-- is SQL (cmdb.ha_eval, cmdb.single_points_of_failure). Cairn does not watch live state: it only reads what
-- was stored. Missing data gives `unknown`, never `keeps_working`.
set local search_path = cmdb, public;

-- 1. Classes and attributes ----------------------------------------------------------------------

insert into ci_class (code, label, parent_id, is_abstract, description)
select v.code, v.label, p.id, v.is_abstract, v.description
from (values
    ('datacenter', 'Datacenter', 'ci', false, 'A site that houses hosts'),
    ('cluster', 'Cluster', 'ci', true, 'A group of hosts that share a workload')
) as v(code, label, parent, is_abstract, description)
join ci_class p on p.code = v.parent;

insert into ci_class (code, label, parent_id, is_abstract, description)
select v.code, v.label, p.id, false, v.description
from (values
    ('vmware_cluster', 'VMware cluster', 'cluster', 'ESXi hosts managed together, with or without VMware HA'),
    ('redhat_cluster', 'Red Hat cluster', 'cluster', 'Red Hat High Availability (Pacemaker) cluster'),
    ('windows_cluster', 'Windows cluster', 'cluster', 'Windows Server failover cluster'),
    ('openshift_workload', 'OpenShift workload', 'cluster', 'A deployment whose pods run on OpenShift nodes')
) as v(code, label, parent, description)
join ci_class p on p.code = v.parent;

insert into attr_def (class_id, code, label, data_type, enum_values, is_indexed)
select c.id, v.code, v.label, v.data_type, v.enum_values, false
from (values
    ('vmware_cluster', 'ha_enabled', 'VMware HA enabled', 'bool', null::text[]),
    ('openshift_workload', 'replicas', 'Replicas', 'int', null),
    ('application_instance', 'ha_mode', 'HA mode', 'enum',
        array['none', 'active_active', 'active_passive', 'vm_restart', 'cluster', 'container_replicas']),
    ('database_instance', 'ha_mode', 'HA mode', 'enum',
        array['none', 'active_active', 'active_passive', 'vm_restart', 'cluster', 'container_replicas'])
) as v(class_code, code, label, data_type, enum_values)
join ci_class c on c.code = v.class_code;

-- 2. Relationship types and rules ----------------------------------------------------------------

-- located_in: if the datacenter fails, the host is impacted. member_of: if a member fails, the cluster is
-- impacted, and only degraded while another member works.
insert into rel_type (code, forward_label, reverse_label, is_containment, is_symmetric, impact_flows, provider_mode) values
    ('located_in', 'is located in', 'houses', false, false, 'to_source', 'all_required'),
    ('member_of', 'is a member of', 'has member', false, false, 'to_target', 'any_of');

insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, v.max_targets
from (values
    ('located_in', 'host', 'datacenter', 1),
    ('member_of', 'host', 'cluster', null),
    ('runs_on', 'application_instance', 'cluster', null),
    ('runs_on', 'database_instance', 'cluster', null)
) as v(rel, source, target, max_targets)
join rel_type t on t.code = v.rel
join ci_class s on s.code = v.source
join ci_class g on g.code = v.target;

-- An instance may run on several hosts (active/active, active/passive).
update rel_rule set max_targets = null
where rel_type_id = (select id from rel_type where code = 'runs_on')
  and source_class_id in (select id from ci_class where code in ('application_instance', 'database_instance'));

-- 3. Evaluation ----------------------------------------------------------------------------------

create function class_under(p_class smallint, p_code text) returns boolean
language sql stable as $$
    select exists (select 1 from cmdb.ci_class k join cmdb.ci_class a on a.code = p_code
                   where k.id = p_class and k.path <@ a.path)
$$;

-- What happens to each application instance, database instance, application and business service if
-- p_failed fail, using only stored data: placement (runs_on, member_of, located_in), `ha_mode`, `ha_enabled`
-- and `replicas`. Returns only the items affected. outcome: stops | keeps_working | unknown.
--   p_joint: all of p_failed fail together (one scenario, named by the first). Otherwise each CI is its own
--   scenario, which is how single points of failure are found.
-- A host is lost when it, a host it runs on (a VM on a server), a datacenter it is in, or a cluster it is a
-- member of, is a failed CI.
-- Rules by mode: none: stops. active_active, active_passive: keeps if at least 2 hosts and one survives.
-- cluster: keeps if the cluster has at least 2 members and one survives. container_replicas: as cluster, and
-- at least 2 replicas. vm_restart: keeps if the VM is in a VMware cluster with HA enabled that has another
-- working server. An application keeps working while one of its instances does. Dependencies (depends_on) are
-- all required: one that stops makes the dependent stop.
create function ha_eval(p_failed uuid[], p_joint boolean default true)
returns table (sid uuid, ci_id uuid, outcome text, reason text)
language sql stable as $$
    with recursive
    sc as (select case when p_joint then p_failed[1] else x end as sid, x from unnest(p_failed) as u(x)),
    ops as materialized (select array_agg(code) as codes from cmdb.lifecycle_state where is_operational),
    live as not materialized (
        select c.id, c.name, c.class_id, c.attrs from cmdb.ci c
        where c.deleted_at is null and c.lifecycle = any ((select codes from ops)::text[])),
    hosts as not materialized (select l.id, l.class_id from live l where cmdb.class_under(l.class_id, 'host')),
    rel as not materialized (
        select r.source_ci_id as s, r.target_ci_id as g, t.code
        from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id
        where r.deleted_at is null
          and t.code in ('runs_on', 'located_in', 'member_of', 'depends_on', 'contains')),
    -- the hosts lost in each scenario, found downwards from the failed CIs: a VM on a failed server, a host in
    -- a failed datacenter, every member of a failed cluster. Only what the failure touches is read.
    down(sid, h) as (
        select sid, x from sc
        union
        select d.sid, r.s from down d
        join rel r on r.g = d.h and r.code in ('runs_on', 'located_in', 'member_of')
        join hosts on hosts.id = r.s),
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
    aff as (
        select p.w, f.sid, count(distinct p.h) as failed from place p join hf f on f.h = p.h group by p.w, f.sid),
    -- vm_restart: for each failed host, can it restart on another working server?
    fh as (
        select p.w, f.sid,
               case when exists (select 1 from sc where sc.sid = f.sid and sc.x = p.h) then 'no'
                    else coalesce((
                        select case when bool_or(q.st = 'yes') then 'yes' when bool_or(q.st = 'unknown') then 'unknown'
                                    else 'no' end
                        from (select case
                                  when v.attrs ->> 'ha_enabled' is null then 'unknown'
                                  when v.attrs ->> 'ha_enabled' <> 'true' then 'no'
                                  when exists (select 1 from rel m2 join hosts s on s.id = m2.s
                                               where m2.code = 'member_of' and m2.g = v.id
                                                 and cmdb.class_under(s.class_id, 'server')
                                                 and not exists (select 1 from hf f2 where f2.sid = f.sid and f2.h = s.id))
                                       then 'yes' else 'no' end as st
                              from rel m join live v on v.id = m.g and cmdb.class_under(v.class_id, 'vmware_cluster')
                              where m.code = 'member_of' and m.s = p.h) q), 'unknown') end as rs
        from place p join hf f on f.h = p.h),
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
    -- an application works while one instance works; an instance not hit works if it has a placement
    app as (
        select i.sid, r.s as id,
               case when bool_or(coalesce(i2.outcome, case when t.w is null then 'unknown' else 'keeps_working' end)
                                 = 'keeps_working') then 'keeps_working'
                    when bool_or(coalesce(i2.outcome, 'keeps_working') = 'unknown'
                                 or (i2.outcome is null and t.w is null)) then 'unknown'
                    else 'stops' end as outcome,
               min(coalesce(w2.name || ': ' || i2.reason, w2.name || ': not affected')) as reason
        from (select distinct sid, id from inst) i
        join rel r on r.code = 'contains' and r.g = i.id
        join live a on a.id = r.s and exists (select 1 from cmdb.ci_class k where k.id = a.class_id and k.code = 'application')
        join rel r2 on r2.code = 'contains' and r2.s = r.s
        join wl w2 on w2.id = r2.g
        left join inst i2 on i2.sid = i.sid and i2.id = w2.id
        left join tot t on t.w = w2.id
        group by i.sid, r.s),
    item as (select sid, id, outcome, reason from inst union all select sid, id, outcome, reason from app),
    -- who depends on an affected item, directly or through other dependencies
    dep(s, t) as (
        select r.s, r.g from rel r where r.code = 'depends_on' and r.g in (select id from item)
        union
        select r.s, d.t from dep d join rel r on r.code = 'depends_on' and r.g = d.s),
    allrows as (
        select sid, id, outcome, reason from item
        union all
        select i.sid, d.s, i.outcome, n.name || ': ' || i.reason
        from item i join dep d on d.t = i.id join live n on n.id = i.id
        join live s on s.id = d.s),
    ranked as (
        select distinct on (sid, id) sid, id, outcome, reason from allrows
        order by sid, id, case outcome when 'stops' then 3 when 'unknown' then 2 else 1 end desc, reason)
    select sid, id, outcome, reason from ranked
$$;

-- Applications and business services that stop (or may stop: unknown) when one host, cluster node or
-- datacenter fails alone. spof_id is that CI; path goes from the item to it. p_max_depth is how far the path
-- search goes (the API maximum). An application or database instance with no live host or cluster recorded has
-- no spof_id and is reported as unknown, so the report also lists such instances, not only applications and
-- business services.
create function single_points_of_failure(p_max_depth int default 50)
returns table (ci_id uuid, spof_id uuid, outcome text, reason text, path uuid[])
language sql stable as $$
    with cand as (
        select c.id from cmdb.ci c
        where c.deleted_at is null
          and (cmdb.class_under(c.class_id, 'host') or cmdb.class_under(c.class_id, 'datacenter'))),
    e as (
        select h.sid, h.ci_id, h.outcome, h.reason
        from cmdb.ha_eval((select coalesce(array_agg(id), '{}') from cand), false) h
        join cmdb.ci c on c.id = h.ci_id join cmdb.ci_class k on k.id = c.class_id
        where h.outcome in ('stops', 'unknown') and k.code in ('application', 'business_service')),
    paths as (
        select s.sid, i.ci_id, i.path
        from (select distinct sid from e) s cross join lateral cmdb.impacted_by_set(array[s.sid], p_max_depth) i)
    select e.ci_id, e.sid, e.outcome, e.reason,
           coalesce(array(select u.id from unnest(p.path) with ordinality as u(id, n) order by u.n desc),
                    array[e.ci_id, e.sid])
    from e left join paths p on p.sid = e.sid and p.ci_id = e.ci_id
    union all
    select c.id, null, 'unknown', 'no host or cluster is recorded for ' || c.name, array[c.id]
    from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id
    where c.deleted_at is null and k.code in ('application_instance', 'database_instance')
      and not exists (select 1 from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id
                      join cmdb.ci g on g.id = r.target_ci_id and g.deleted_at is null
                      join cmdb.lifecycle_state ls on ls.code = g.lifecycle and ls.is_operational
                      where t.code = 'runs_on' and r.source_ci_id = c.id and r.deleted_at is null)
$$;
