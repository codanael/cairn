-- Phase 9, step 2, part 2: the slow screens at 50,000 items (docs/sizing.md, "Slowest screens").
--
-- 1. The CVE list (`GET /vulnerabilities`) took 2.8 s for an administrator. The 1.7 million open exposures were
--    copied to a temporary file (a materialized step) and read three times: to find the exposed items, to count per
--    vulnerability, and to count the items again with a sort that spilled to disk. Now the exposed items (about
--    3,000) are found first by an index probe per item, with their level computed once per item (not once per
--    exposure: the call of criticality_rank per row cost 0.15 s). The exposures are read in one pass, by vulnerability.
--    The count of items is the count of exposed items when no filter removed a vulnerability.
--    The answers do not change.
-- Undo: apply the vulnerabilities_json of migration 0074 again.
set local search_path = vuln, public;

-- Replaces vuln.vulnerabilities_json of migration 0074 (same signature and result).
create or replace function vulnerabilities_json(p_orgs uuid[], p_severity text, p_kev boolean, p_criticality text, p_class text,
                                     p_status text, p_q text, p_limit int, p_offset int, p_decision text default 'open',
                                     p_service text default null, p_undecided boolean default false,
                                     p_opened_since date default null, p_mine boolean default false,
                                     p_epss_min double precision default null,
                                     p_epss_max double precision default null, p_feed text default null)
returns jsonb language sql stable set search_path = vuln, public set jit = off as $$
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
        select i.ci_id, i.computed_at from item i where exists (select 1 from exposed o where o.ci_id = i.ci_id)),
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
