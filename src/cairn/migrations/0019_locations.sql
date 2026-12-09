-- Locations (roadmap 2.6, ADR 0020): sites, buildings, floors and rooms, as CI classes under an abstract `location`.
--
-- Locations stay CIs (ADR 0015): a site or a datacenter that fails has impact, so they are in the impact walk, have
-- a lifecycle and an owner organization (ADR 0017; shared locations usually belong to the IT department, marked
-- `shared_read`). Classes, attributes and rules are data (docs/data-model.md principle 1): this migration only inserts
-- them, with two exceptions:
--
-- - The class `datacenter` (migration 0005) moves under `location`, so that every place is one subtree: a rule on
--   `location` covers datacenters, and the location tree and the location path of a CI need one class test. The
--   class tree is immutable once created (trigger `ci_class_path`, migration 0002); this migration turns that trigger
--   off for the move only. Rules and rights follow paths, so they follow the move. Datacenter CIs, their
--   relationships and their history do not change.
-- - `cmdb.ha_eval` (last replaced by migration 0016) also finds the hosts in a failed site, building, floor or room,
--   through every level of `located_in`; before, it found only the hosts located directly in a failed CI.
--
-- Every place is linked to the place it is in with `located_in` (impact flows from the place to what is in it, as for
-- datacenters since migration 0005): room in floor, building or datacenter; floor in building; building in site;
-- datacenter in site or building. A host is in one place of any kind. Each CI is in at most one place.
--
-- Undo: move `datacenter` back under `ci` the same way (trigger off, parent and path), delete the new rules,
-- attributes and classes (no CI of them may be left), and apply the ha_eval of migration 0016 again.
set local search_path = cmdb, public;

-- 1. Classes ------------------------------------------------------------------------------------------------------

insert into ci_class (code, label, parent_id, is_abstract, description)
select 'location', 'Location', id, true, 'A place where configuration items are: a site, a building, a room'
from ci_class where code = 'ci';

insert into ci_class (code, label, parent_id, is_abstract, description)
select v.code, v.label, p.id, false, v.description
from (values
    ('site', 'Site', 'A campus or an address with one or more buildings'),
    ('building', 'Building', 'A building of a site'),
    ('floor', 'Floor', 'A floor of a building'),
    ('room', 'Room', 'A room of a building or a floor: a server room, a network room, a data hall')
) as v(code, label, description)
cross join ci_class p
where p.code = 'location';

-- The datacenter becomes a kind of location. Its descendants, if an administrator added some, move with it.
alter table ci_class disable trigger ci_class_path;
update ci_class set path = text2ltree('ci.location') || subpath(path, 1) where path <@ text2ltree('ci.datacenter');
update ci_class set parent_id = (select id from ci_class where code = 'location') where code = 'datacenter';
alter table ci_class enable trigger ci_class_path;

-- 2. Attributes ---------------------------------------------------------------------------------------------------

-- The postal address of a site, a building or a datacenter; the GPS position of a site. `country` is an ISO 3166-1
-- alpha-2 code (FR, DE, ...), kept as text.
insert into attr_def (class_id, code, label, data_type, enum_values, is_indexed)
select c.id, v.code, v.label, v.data_type, null, false
from (values
    ('address', 'Address', 'text'),
    ('postal_code', 'Postal code', 'string'),
    ('city', 'City', 'string'),
    ('country', 'Country (ISO code)', 'string')
) as v(code, label, data_type)
cross join ci_class c
where c.code in ('site', 'building', 'datacenter');

insert into attr_def (class_id, code, label, data_type, enum_values, is_indexed)
select c.id, v.code, v.label, v.data_type, null, false
from (values
    ('site', 'latitude', 'Latitude', 'decimal'),
    ('site', 'longitude', 'Longitude', 'decimal'),
    ('floor', 'level', 'Level', 'int')
) as v(class_code, code, label, data_type)
join ci_class c on c.code = v.class_code;

-- 3. Relationship rules -------------------------------------------------------------------------------------------

-- located_in (migration 0005): if the place fails, what is in it is impacted. The rule host -> datacenter of
-- migration 0005 stays; host -> location covers every other place.
insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, 1
from (values
    ('host', 'location'),
    ('room', 'floor'),
    ('room', 'building'),
    ('room', 'datacenter'),
    ('floor', 'building'),
    ('building', 'site'),
    ('datacenter', 'site'),
    ('datacenter', 'building')
) as v(source, target)
join rel_type t on t.code = 'located_in'
join ci_class s on s.code = v.source
join ci_class g on g.code = v.target;

-- 4. High availability through every level of location ------------------------------------------------------------

-- Replaces cmdb.ha_eval of migration 0016: the walk down from the failed CIs (`down`) also crosses places (`places`),
-- so a host in a room of a failed site is lost, as a host in a failed datacenter was. Otherwise the same.
create or replace function ha_eval(p_failed uuid[], p_joint boolean default true)
returns table (sid uuid, ci_id uuid, outcome text, reason text)
language sql stable as $$
    with recursive
    sc as (select case when p_joint then p_failed[1] else x end as sid, x from unnest(p_failed) as u(x)),
    ops as materialized (select array_agg(code) as codes from cmdb.lifecycle_state where is_operational),
    live as not materialized (
        select c.id,
               case when (select rights.read_isolated()) and not c.org_id = any ((select rights.read_orgs())::uuid[])
                    then 'an item of another organization' else c.name end as name,
               c.class_id, c.attrs
        from cmdb.ci c
        where c.deleted_at is null and c.lifecycle = any ((select codes from ops)::text[])),
    hosts as not materialized (select l.id, l.class_id from live l where cmdb.class_under(l.class_id, 'host')),
    -- the live places: a failure walks down through them to the hosts they hold
    places as not materialized (select l.id from live l where cmdb.class_under(l.class_id, 'location')),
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
