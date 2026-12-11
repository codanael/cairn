-- Application delivery sources, step 3: the map of in-house APIs, by hand (roadmap 8.10, ADR 0051), in the schema
-- `cmdb`.
--
-- An API is an item (design `application-sources-and-api-map.md`, section 5, option B): one item per contract and
-- major version (`payments-api v1` and `payments-api v2` are two items, because consumers move from one to the
-- other). A component `provides` an API, another component `consumes` it. The impact walk then goes from a provider,
-- through the API, to every consumer. Data, as a class pack (ADR 0026), plus one rule in the two walks:
--
-- - The class `api` under `ci`: a style (lookup list `api_style`: REST, SOAP, gRPC, GraphQL; HTTP APIs only, owner,
--   2026-12-10), the major version (`version_major`), the address of its specification (`spec_url`), its base path
--   (`base_path`) and who may call it (`visibility`, lookup list `api_visibility`: internal, partner, public). Its
--   state is its lifecycle: a deprecated version is in `maintenance` (it still serves); no new state. Its owner is a
--   contact, as for any item. The identifier kind `api_id` is the code of the API in its specification or gateway;
--   the major versions of one API share it.
-- - The relationship type `provides` ("provides" / "is provided by"), from a component to an API: impact flows to the
--   API (to_target): when the component is bad, the API is down. The type `consumes` ("consumes" / "is consumed
--   by"), from a component to an API: impact flows to the consumer (to_source). Both only from a component to an API
--   (the instances per environment come with roadmap 8.11).
-- - Attributes of `consumes` (ADR 0025): `criticality` (lookup list `consumer_criticality`: blocking, degraded,
--   optional), `protocol` (the list `protocol` of migration 0023), `auth` (lookup list `api_auth`: mTLS, OAuth 2,
--   API key, none), `since_version` (the version of the consumer that started to call it) and `notes`.
-- - The criticality of a link softens the impact walk (ADR 0051). In cmdb.impacted_by_set and cmdb.depends_on_set,
--   a relationship whose attribute `criticality` is `optional` carries no impact: the walk stops there, and the
--   consumer is not hit when the API is down. One whose `criticality` is `degraded` carries impact, but it never
--   makes the item behind it `down`, only `degraded` (and its own dependents degraded). `blocking`, or no value, is
--   the usual rule: the consumer is down when the API is down. The rule reads the attribute `criticality` of any
--   relationship type that defines one; this migration defines it only on `consumes`.
--
-- Replaces cmdb.impacted_by_set of migration 0004 and cmdb.depends_on_set of migration 0021 (the only definitions):
-- the rule above, otherwise the same. Their SECURITY DEFINER wrappers (cmdb.impacted_by_set_full of migration 0016,
-- cmdb.depends_on_set_full of migration 0021) are not changed: they call the new walks.
--
-- The seed is written without metamodel history, as in migration 0053: the metamodel version of a new database stays
-- 0 and `cmdb.metamodel_builtin` treats the class and the types as built-in. A lookup list that exists already
-- (made by an administrator, or `protocol` of migration 0023) is used as it is. A class, a relationship type or an
-- identifier kind with one of the new codes stops the migration with a plain message. No table, no SECURITY DEFINER
-- function, no new extension.
--
-- Undo: delete the items of class `api` (and so their links), then the rules, the attributes of `consumes`, the
-- types `provides` and `consumes`, the attributes and the class; the identifier kind `api_id` (after its
-- identifiers); the lists `api_style`, `api_visibility`, `consumer_criticality` and `api_auth` (unless an
-- administrator made them before); create cmdb.impacted_by_set again from migration 0004 and cmdb.depends_on_set
-- from migration 0021.
set local search_path = cmdb, public;

-- 1. The codes must be free ------------------------------------------------------------------------------------------

do $$
declare
    found text;
begin
    if exists (select 1 from cmdb.ci_class where code = 'api') then
        raise exception 'the class api exists already (cmdb.ci_class), maybe made by an administrator; this '
                        'migration adds it. Delete it (possible while it has no items), then run the migration again';
    end if;
    select string_agg(code, ', ' order by code) into found
    from cmdb.rel_type
    where code in ('provides', 'consumes');
    if found is not null then
        raise exception 'the relationship type(s) % exist already (cmdb.rel_type), maybe made by an administrator; '
                        'this migration adds them. Delete them (possible while they have no links), then run the '
                        'migration again', found;
    end if;
    if exists (select 1 from cmdb.identifier_kind where code = 'api_id') then
        raise exception 'the identifier kind api_id exists already (cmdb.identifier_kind); this migration adds it. '
                        'Delete it (after its identifiers), then run the migration again';
    end if;
end $$;

-- 2. Lookup lists ----------------------------------------------------------------------------------------------------

alter table ci_class disable trigger ci_class_9_history;
alter table attr_def disable trigger attr_def_9_history;
alter table rel_type disable trigger rel_type_9_history;
alter table rel_rule disable trigger rel_rule_9_history;
alter table rel_attr_def disable trigger rel_attr_def_9_history;

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('api_style', 'API style', 'How an API is called')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('rest', 'REST', 10), ('soap', 'SOAP', 20), ('grpc', 'gRPC', 30), ('graphql', 'GraphQL', 40))
     as v(code, label, sort_order)
cross join list;

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('api_visibility', 'API visibility', 'Who may call an API')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('internal', 'Internal', 10), ('partner', 'Partners', 20), ('public', 'Public', 30))
     as v(code, label, sort_order)
cross join list;

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('consumer_criticality', 'Consumer criticality',
            'What happens to a consumer when an API it calls is down')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('blocking', 'Blocking', 10), ('degraded', 'Degraded', 20), ('optional', 'Optional', 30))
     as v(code, label, sort_order)
cross join list;

with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('api_auth', 'API authentication', 'How a consumer signs in to an API')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('mtls', 'Mutual TLS', 10), ('oauth2', 'OAuth 2', 20), ('api_key', 'API key', 30), ('none', 'None', 90))
     as v(code, label, sort_order)
cross join list;

-- The list of migration 0023, in case an administrator deleted it since (with the attribute of data_flow).
with list as (
    insert into catalog.lookup_list (code, label, description)
    values ('protocol', 'Protocol', 'Network protocols of data flows')
    on conflict (code) do nothing
    returning id
)
insert into catalog.lookup_value (list_id, code, label, sort_order)
select list.id, v.code, v.label, v.sort_order
from (values ('https', 'HTTPS', 10), ('http', 'HTTP', 20), ('tcp', 'TCP', 30), ('udp', 'UDP', 40),
             ('ssh', 'SSH', 50), ('sftp', 'SFTP', 60), ('ldaps', 'LDAPS', 70), ('smtp', 'SMTP', 80))
    as v(code, label, sort_order)
cross join list;

-- 3. Class and attributes --------------------------------------------------------------------------------------------

insert into ci_class (code, label, parent_id, is_abstract, description)
select 'api', 'API', id, false,
       'An in-house API, one item per contract and major version: components provide it and consume it'
from ci_class where code = 'ci';

insert into attr_def (class_id, code, label, data_type, lookup_list_id, help_text)
select c.id, v.code, v.label, v.data_type, l.id, v.help_text
from (values
    ('style', 'Style', 'lookup', 'api_style', null::text),
    ('version_major', 'Major version', 'int', null,
     'One item per major version: version 2 of an API is another item than version 1'),
    ('spec_url', 'Specification', 'url', null, 'The address of its OpenAPI or WSDL file'),
    ('base_path', 'Base path', 'string', null, 'For example /payments/v2'),
    ('visibility', 'Visibility', 'lookup', 'api_visibility', null)
) as v(code, label, data_type, list, help_text)
join ci_class c on c.code = 'api'
left join catalog.lookup_list l on l.code = v.list;

-- 4. Identifier kind -------------------------------------------------------------------------------------------------

insert into identifier_kind (code, label, normalize, description, sort_order) values
    ('api_id', 'API code', 'exact',
     'The code of an API in its specification or gateway, the same for all its major versions, for example '
     'payments-api', 190);

-- 5. Relationship types, rules and attributes ------------------------------------------------------------------------

-- provides: a bad component takes its API down (to_target). consumes: a down API hits its consumer (to_source).
insert into rel_type (code, forward_label, reverse_label, is_containment, is_symmetric, impact_flows) values
    ('provides', 'provides', 'is provided by', false, false, 'to_target'),
    ('consumes', 'consumes', 'is consumed by', false, false, 'to_source');

insert into rel_rule (rel_type_id, source_class_id, target_class_id, max_targets)
select t.id, s.id, g.id, null
from (values ('provides', 'component', 'api'), ('consumes', 'component', 'api')) as v(rel, source, target)
join rel_type t on t.code = v.rel
join ci_class s on s.code = v.source
join ci_class g on g.code = v.target;

insert into rel_attr_def (rel_type_id, code, label, data_type, lookup_list_id, help_text)
select t.id, v.code, v.label, v.data_type, l.id, v.help_text
from (values
    ('criticality', 'Criticality', 'lookup', 'consumer_criticality',
     'What happens to the consumer when the API is down. Blocking (the default): it stops. Degraded: it works '
     'with less. Optional: nothing, so the impact stops here'),
    ('protocol', 'Protocol', 'lookup', 'protocol', null::text),
    ('auth', 'Authentication', 'lookup', 'api_auth', null),
    ('since_version', 'Since version', 'string', null, 'The version of the consumer that started to call it'),
    ('notes', 'Notes', 'text', null, null)
) as v(code, label, data_type, list, help_text)
join rel_type t on t.code = 'consumes'
left join catalog.lookup_list l on l.code = v.list;

alter table ci_class enable trigger ci_class_9_history;
alter table attr_def enable trigger attr_def_9_history;
alter table rel_type enable trigger rel_type_9_history;
alter table rel_rule enable trigger rel_rule_9_history;
alter table rel_attr_def enable trigger rel_attr_def_9_history;

-- 6. The impact walk reads the criticality of a link ----------------------------------------------------------------

-- Replaces cmdb.impacted_by_set of migration 0004: a relationship whose attribute `criticality` is `optional` carries
-- no impact (not walked, and not a provider), and one whose `criticality` is `degraded` never makes the item behind
-- it down (`soft`: such a provider counts for `impaired`, never for `down`). Otherwise the same.
-- Names are qualified and there is no SET clause, so PostgreSQL can inline the function into the calling query and
-- plan it with the real arguments.
--
-- Every CI impacted if all of p_cis fail, once each. depth, path (CI ids from a failing CI to this one) and
-- via (relationship types crossed) come from a breadth-first walk: a CI is visited once, whatever the number
-- of routes to it. Impact flows along edges as rel_flow says; deleted and non-operational CIs neither carry
-- nor receive it.
--
-- severity: a CI is `down` when a group of its providers is lost, else `degraded`. Providers are the CIs
-- impact flows from, grouped by relationship type (and by side for asymmetric types). A group is lost when
-- any provider is down (all_required) or all providers are down (any_of), counting only the providers whose link is
-- not soft (an any_of group with a soft link is never lost); it is impaired when any provider is impaired. The
-- statuses only grow, so the fixpoint is reached by recomputing, at each round, the groups that have a provider whose
-- status just changed. Severity is computed inside p_max_depth.
create or replace function impacted_by_set(p_cis uuid[], p_max_depth int default 10)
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
                                      and (r.attrs ->> 'criticality') is distinct from 'optional'
                    join cmdb.ci s on s.id = r.source_ci_id and s.deleted_at is null
                                  and s.lifecycle = any ((select codes from ops)::text[])
                    join cmdb.ci g on g.id = r.target_ci_id
                    join flow fl on fl.rel_type_id = r.rel_type_id and fl.source_class_id = s.class_id
                                and fl.target_class_id = g.class_id and fl.impact_flows in ('to_source', 'both')
                    union all
                    select g.id, fr.id, r.rel_type_id
                    from unnest(b.ids) as fr(id)
                    join cmdb.ci_rel r on r.source_ci_id = fr.id and r.deleted_at is null
                                      and (r.attrs ->> 'criticality') is distinct from 'optional'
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
    -- who each impacted CI depends on, through relationships still alive and operational; soft: a link whose
    -- criticality is `degraded`
    prov as materialized (
        select s.id as x, r.rel_type_id, case when fl.is_symmetric then 'b' else 's' end as side,
               fl.provider_mode, g.id as provider, coalesce(r.attrs ->> 'criticality' = 'degraded', false) as soft
        from tree m
        join cmdb.ci_rel r on r.source_ci_id = m.id and r.deleted_at is null
                          and (r.attrs ->> 'criticality') is distinct from 'optional'
        join cmdb.ci s on s.id = r.source_ci_id
        join cmdb.ci g on g.id = r.target_ci_id and g.deleted_at is null
                      and (g.lifecycle = any ((select codes from ops)::text[]) or g.id = any (p_cis))
        join flow fl on fl.rel_type_id = r.rel_type_id and fl.source_class_id = s.class_id
                    and fl.target_class_id = g.class_id and fl.impact_flows in ('to_source', 'both')
        union all
        select g.id, r.rel_type_id, case when fl.is_symmetric then 'b' else 't' end, fl.provider_mode, s.id,
               coalesce(r.attrs ->> 'criticality' = 'degraded', false)
        from tree m
        join cmdb.ci_rel r on r.target_ci_id = m.id and r.deleted_at is null
                          and (r.attrs ->> 'criticality') is distinct from 'optional'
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

-- Replaces cmdb.depends_on_set of migration 0021: a relationship whose attribute `criticality` is `optional` is not
-- a dependency (the reverse of the impact walk above). Otherwise the same.
-- Every CI p_cis depend on, transitively, once each: the CIs whose failure would impact them (the reverse of
-- cmdb.impacted_by_set). depth: the number of relationships on the shortest route; path: CI ids from a CI of p_cis to
-- this one, both included; via: the relationship types crossed. Names are qualified and there is no SET clause, so
-- PostgreSQL can inline it into the calling query.
create or replace function depends_on_set(p_cis uuid[], p_max_depth int default 10)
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
                                      and (r.attrs ->> 'criticality') is distinct from 'optional'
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
                                      and (r.attrs ->> 'criticality') is distinct from 'optional'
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
