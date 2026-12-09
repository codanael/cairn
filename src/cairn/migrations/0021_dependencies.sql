-- Dependency analysis (roadmap 2.5): what a CI depends on, the reverse of its impact.
--
-- Impact flows along a relationship as `cmdb.rel_flow` says (migration 0004): `to_source` means the source depends on
-- the target (an instance `runs_on` a VM: the VM failing impacts the instance), `to_target` the reverse (an
-- application `contains` its instances: an instance failing impacts the application), `both` both ways (two CIs
-- `connected_to` each other), `none` neither. The dependencies of a CI are the CIs whose failure impacts it: the same
-- edges walked the other way. So, for operational CIs, B is in the dependencies of A exactly when A is in the impact
-- of B, at the same depth.
--
-- - `cmdb.depends_on_set` is the walk: breadth first, a CI visited once (cycles end), with depth, path and the
--   relationship types crossed. Deleted and non-operational CIs neither carry nor give dependencies, as in the impact
--   walk. It is an inlinable SQL function, like `cmdb.impacted_by_set`.
-- - Read isolation (ADR 0017): the walk must cross organizations, as impact does, or a unit would not see that its
--   application depends on a database of another unit through the shared infrastructure. It runs as the owner through
--   the reviewed SECURITY DEFINER wrapper of migration 0016, `cmdb.impacted_by_set_full`, which gets a direction. The
--   API joins its result to `cmdb.ci` as the caller and masks the CIs the caller may not read: counted, never named,
--   null in paths. No new SECURITY DEFINER function: the list of tests/test_tenancy_rls.py stays the same.
--
-- Undo: drop `cmdb.depends_on_set`, drop the 3-argument `cmdb.impacted_by_set_full` and create the one of migration
-- 0016 again. No data is changed.
set local search_path = cmdb, public;

-- Every CI p_cis depend on, transitively, once each: the CIs whose failure would impact them (the reverse of
-- cmdb.impacted_by_set). depth: the number of relationships on the shortest route; path: CI ids from a CI of p_cis to
-- this one, both included; via: the relationship types crossed. Names are qualified and there is no SET clause, so
-- PostgreSQL can inline it into the calling query.
create function depends_on_set(p_cis uuid[], p_max_depth int default 10)
returns table (ci_id uuid, depth int, path uuid[], via text[])
language sql stable as $$
    with recursive
    flow as materialized (
        select f.rel_type_id, f.source_class_id, f.target_class_id, f.impact_flows from cmdb.rel_flow f),
    ops as materialized (select array_agg(code) as codes from cmdb.lifecycle_state where is_operational),
    roots as (select c.id from cmdb.ci c where c.id = any (p_cis) and c.deleted_at is null),
    -- one row per level: the CIs first reached at this depth, the CI that depends on each, and by which type
    bfs(depth, ids, parents, vias, seen) as (
        select 0, array(select id from roots), array[]::uuid[], array[]::smallint[], array(select id from roots)
        union all
        select b.depth + 1, n.ids, n.parents, n.vias, b.seen || n.ids
        from bfs b
        cross join lateral (
            select coalesce(array_agg(f.prov order by f.prov), '{}') as ids,
                   coalesce(array_agg(f.dep order by f.prov), '{}') as parents,
                   coalesce(array_agg(f.via order by f.prov), '{}') as vias
            from (
                select distinct on (e.prov) e.prov, e.dep, e.via
                from (
                    -- the CI is the source and impact flows to the source: it depends on the target
                    select g.id as prov, fr.id as dep, r.rel_type_id as via
                    from unnest(b.ids) as fr(id)
                    join cmdb.ci_rel r on r.source_ci_id = fr.id and r.deleted_at is null
                    join cmdb.ci g on g.id = r.target_ci_id and g.deleted_at is null
                                  and g.lifecycle = any ((select codes from ops)::text[])
                    join cmdb.ci s on s.id = r.source_ci_id
                    join flow fl on fl.rel_type_id = r.rel_type_id and fl.source_class_id = s.class_id
                                and fl.target_class_id = g.class_id and fl.impact_flows in ('to_source', 'both')
                    union all
                    -- the CI is the target and impact flows to the target: it depends on the source
                    select s.id, fr.id, r.rel_type_id
                    from unnest(b.ids) as fr(id)
                    join cmdb.ci_rel r on r.target_ci_id = fr.id and r.deleted_at is null
                    join cmdb.ci s on s.id = r.source_ci_id and s.deleted_at is null
                                  and s.lifecycle = any ((select codes from ops)::text[])
                    join cmdb.ci g on g.id = r.target_ci_id
                    join flow fl on fl.rel_type_id = r.rel_type_id and fl.source_class_id = s.class_id
                                and fl.target_class_id = g.class_id and fl.impact_flows in ('to_target', 'both')
                ) e
                left join unnest(b.seen) as sn(id) on sn.id = e.prov
                where sn.id is null
                order by e.prov, e.dep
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
    )
    select p.id, p.depth, p.path,
           array(select t.code from unnest(p.via) with ordinality as v(id, n)
                 join cmdb.rel_type t on t.id = v.id order by v.n)
    from paths p
$$;

-- Replaces cmdb.impacted_by_set_full of migration 0016: the same reviewed wrapper (SECURITY DEFINER, fixed
-- search_path), with a direction. `impact` (the default, so every caller of migrations 0016 and 0017 is unchanged):
-- cmdb.impacted_by_set. `dependencies`: cmdb.depends_on_set, with a null severity. The walks run as the owner, so the
-- policies hide nothing from them; the statement that calls this joins the result to cmdb.ci as the caller and masks
-- what the caller cannot see. The message names nothing.
drop function impacted_by_set_full(uuid[], int);
create function impacted_by_set_full(p_cis uuid[], p_max_depth int default 10, p_direction text default 'impact')
returns table (ci_id uuid, depth int, path uuid[], via text[], severity text)
language plpgsql stable security definer set search_path = cmdb, public, pg_temp as $$
begin
    if p_direction = 'impact' then
        return query select * from cmdb.impacted_by_set(p_cis, p_max_depth);
    elsif p_direction = 'dependencies' then
        return query select d.ci_id, d.depth, d.path, d.via, null::text from cmdb.depends_on_set(p_cis, p_max_depth) d;
    else
        raise exception 'unknown direction of the walk' using errcode = 'CMD01';
    end if;
end $$;
