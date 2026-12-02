-- Failure impact that knows about redundancy, soft delete that carries to relationships.
-- Redundancy is data (docs/data-model.md principle 1): `rel_type.provider_mode` says how the providers of a CI
-- through one relationship type combine, `rel_rule.impact_flows` overrides the direction impact flows between
-- two classes. The computation stays in SQL: cmdb.impacted_by_set().
set local search_path = cmdb, public;

-- all_required: every provider is needed (A depends on B and on C): one failed provider takes A down.
-- any_of: providers are alternatives (A runs on host 1 or host 2): A is down only when all are down,
--         degraded while at least one is down or degraded.
alter table rel_type add column provider_mode text not null default 'all_required'
    check (provider_mode in ('all_required', 'any_of'));

-- null = the relationship type's own impact_flows.
alter table rel_rule add column impact_flows text
    check (impact_flows in ('none', 'to_source', 'to_target', 'both'));

update rel_type set provider_mode = 'any_of' where code in ('runs_on', 'contains', 'connected_to');

-- An application is served by its instances: an instance failing impacts the application (and, through
-- depends_on, the business services), and the instances are alternatives. Impact flows one way only: with both
-- ways, a degraded application would degrade its healthy instances. Other `contains` pairs keep impact flowing
-- from container to content.
update rel_rule set impact_flows = 'to_source'
where rel_type_id = (select id from rel_type where code = 'contains')
  and source_class_id = (select id from ci_class where code = 'application')
  and target_class_id = (select id from ci_class where code = 'application_instance');

-- Impact flow between every pair of concrete classes, the most specific rule winning.
create view rel_flow as
select distinct on (r.rel_type_id, s.id, g.id)
       r.rel_type_id, s.id as source_class_id, g.id as target_class_id,
       coalesce(r.impact_flows, t.impact_flows) as impact_flows
from rel_rule r
join rel_type t on t.id = r.rel_type_id
join ci_class rs on rs.id = r.source_class_id
join ci_class rg on rg.id = r.target_class_id
join ci_class s on s.path <@ rs.path
join ci_class g on g.path <@ rg.path
order by r.rel_type_id, s.id, g.id, nlevel(rs.path) + nlevel(rg.path) desc, (r.impact_flows is not null) desc;

-- Deleting a CI deletes its relationships in the same change set, so history shows both.
create function trg_ci_delete_cascade() returns trigger language plpgsql set search_path = cmdb, public as $$
begin
    update ci_rel set deleted_at = new.deleted_at
    where deleted_at is null and (source_ci_id = new.id or target_ci_id = new.id);
    return null;
end $$;
create trigger ci_3_delete_cascade after update of deleted_at on ci
    for each row when (old.deleted_at is null and new.deleted_at is not null)
    execute function trg_ci_delete_cascade();

-- Impact analysis -------------------------------------------------------------------------------
-- Replaces cmdb.impacted_by (0002). Names are qualified and there is no SET clause, so PostgreSQL can inline
-- the function into the calling query and plan it with the real arguments.
--
-- Every CI impacted if all of p_cis fail, once each. depth, path (CI ids from a failing CI to this one) and
-- via (relationship types crossed) come from a breadth-first walk: a CI is visited once, whatever the number
-- of routes to it. Impact flows along edges as rel_flow says; deleted and non-operational CIs neither carry
-- nor receive it.
--
-- severity: a CI is `down` when a group of its providers is lost, else `degraded`. Providers are the CIs
-- impact flows from, grouped by relationship type (and by side for asymmetric types). A group is lost when
-- any provider is down (all_required) or all providers are down (any_of); it is impaired when any provider
-- is impaired. The statuses only grow, so the fixpoint is reached by recomputing, at each round, the groups
-- that have a provider whose status just changed. Severity is computed inside p_max_depth.
create function impacted_by_set(p_cis uuid[], p_max_depth int default 10)
returns table (ci_id uuid, depth int, path uuid[], via text[], severity text)
language sql stable as $$
    with recursive
    flow as materialized (
        select f.rel_type_id, f.source_class_id, f.target_class_id, f.impact_flows, t.is_symmetric, t.provider_mode
        from cmdb.rel_flow f join cmdb.rel_type t on t.id = f.rel_type_id),
    ops as materialized (select array_agg(code) as codes from cmdb.lifecycle_state where is_operational),
    roots as (select c.id from cmdb.ci c where c.id = any (p_cis) and c.deleted_at is null),
    -- one row per level: the CIs first reached at this depth, the CI each was reached from and by which type
    bfs(depth, ids, parents, vias, seen) as (
        select 0, array(select id from roots), array[]::uuid[], array[]::smallint[], array(select id from roots)
        union all
        select b.depth + 1, n.ids, n.parents, n.vias, b.seen || n.ids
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
                    join cmdb.ci s on s.id = r.source_ci_id and s.deleted_at is null
                                  and s.lifecycle = any ((select codes from ops)::text[])
                    join cmdb.ci g on g.id = r.target_ci_id
                    join flow fl on fl.rel_type_id = r.rel_type_id and fl.source_class_id = s.class_id
                                and fl.target_class_id = g.class_id and fl.impact_flows in ('to_source', 'both')
                    union all
                    select g.id, fr.id, r.rel_type_id
                    from unnest(b.ids) as fr(id)
                    join cmdb.ci_rel r on r.source_ci_id = fr.id and r.deleted_at is null
                    join cmdb.ci g on g.id = r.target_ci_id and g.deleted_at is null
                                  and g.lifecycle = any ((select codes from ops)::text[])
                    join cmdb.ci s on s.id = r.source_ci_id
                    join flow fl on fl.rel_type_id = r.rel_type_id and fl.source_class_id = s.class_id
                                and fl.target_class_id = g.class_id and fl.impact_flows in ('to_target', 'both')
                ) e
                left join unnest(b.seen) as sn(id) on sn.id = e.dep
                where sn.id is null
                order by e.dep, e.prov
            ) f
        ) n
        where b.depth < p_max_depth and cardinality(b.ids) > 0
    ),
    tree as (
        select b.depth, u.id, u.parent, u.via
        from bfs b cross join lateral unnest(b.ids, b.parents, b.vias) as u(id, parent, via)
        where b.depth > 0
    ),
    paths(id, depth, path, via) as (
        select t.id, t.depth, array[t.parent, t.id], array[t.via] from tree t where t.depth = 1
        union all
        select t.id, t.depth, p.path || t.id, p.via || t.via
        from paths p join tree t on t.parent = p.id and t.depth = p.depth + 1
    ),
    -- who each impacted CI depends on, through relationships still alive and operational
    prov as materialized (
        select s.id as x, r.rel_type_id, case when fl.is_symmetric then 'b' else 's' end as side,
               fl.provider_mode, g.id as provider
        from tree m
        join cmdb.ci_rel r on r.source_ci_id = m.id and r.deleted_at is null
        join cmdb.ci s on s.id = r.source_ci_id
        join cmdb.ci g on g.id = r.target_ci_id and g.deleted_at is null
                      and (g.lifecycle = any ((select codes from ops)::text[]) or g.id = any (p_cis))
        join flow fl on fl.rel_type_id = r.rel_type_id and fl.source_class_id = s.class_id
                    and fl.target_class_id = g.class_id and fl.impact_flows in ('to_source', 'both')
        union all
        select g.id, r.rel_type_id, case when fl.is_symmetric then 'b' else 't' end, fl.provider_mode, s.id
        from tree m
        join cmdb.ci_rel r on r.target_ci_id = m.id and r.deleted_at is null
        join cmdb.ci g on g.id = r.target_ci_id
        join cmdb.ci s on s.id = r.source_ci_id and s.deleted_at is null
                      and (s.lifecycle = any ((select codes from ops)::text[]) or s.id = any (p_cis))
        join flow fl on fl.rel_type_id = r.rel_type_id and fl.source_class_id = s.class_id
                    and fl.target_class_id = g.class_id and fl.impact_flows in ('to_target', 'both')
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
                           case p.provider_mode when 'any_of' then count(*) = count(d.id) else count(d.id) > 0 end
                               as grp_down,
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

drop function impacted_by(uuid, int);
create function impacted_by(p_ci uuid, p_max_depth int default 10)
returns table (ci_id uuid, depth int, path uuid[], via text[], severity text)
language sql stable as $$
    select * from cmdb.impacted_by_set(array[p_ci], p_max_depth)
$$;
