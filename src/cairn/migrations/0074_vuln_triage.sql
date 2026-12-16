-- Security triage (UX plan step U14, section 5.5): the filters of the Vulnerabilities page as a triage list.
--
-- The four quick filters of the page, and the other filters behind "More filters", are filters of the ranked list
-- (`GET /vulnerabilities`):
-- - p_service: only the vulnerabilities that reach a business service of at least this criticality ("Reaches a
--   critical service"). The `criticality` filter of before counts every item reached, not only business services.
-- - p_undecided: only the exposures with no decision in force ("No decision yet").
-- - p_opened_since: only the exposures found on or after this day, UTC ("New this week").
-- - p_mine: only the items of the caller: their person or one of their teams (`rights.caller_parties()`, migration
--   0073) is the owner, the business owner, the technical owner or the support team, as "My items" of Home. None for a
--   caller who is no person of Cairn, or with sign-in off.
-- - p_epss_min, p_epss_max: an EPSS score in this range (a vulnerability with no score is left out then).
-- - p_feed: only the vulnerabilities this feed names: a statement of the feed that they affect a package (not one
--   that they do not, `not_affected`).
-- Each filter of the exposures changes the counts too, as the filters of before do.
--
-- Replaces vuln.vulnerabilities_json of migration 0049 (dropped: new last parameters, each with a default, so a call
-- of before still works). No table, no index, no policy, no SECURITY DEFINER function, no new extension.
--
-- Undo: drop this function and create vuln.vulnerabilities_json of migration 0049 again. No data is changed.

set local search_path = vuln, public;

drop function vulnerabilities_json(uuid[], text, boolean, text, text, text, text, int, int, text);

-- The vulnerabilities with an open exposure that the caller reads, ranked (ADR 0043, owner question 2):
-- 0. a vulnerability whose every exposure is an accepted risk or a mitigation (vuln.current_decision) after the
--    others (ADR 0045);
-- 1. known exploited (in the CISA KEV list) first;
-- 2. then the highest business criticality reached: for each exposed item, the highest criticality among the items
--    its failure impacts, in the organizations the caller reads (ci_reach, through its policy), and the item itself;
-- 3. then the EPSS score, 4. the CVSS score, 5. the number of exposed items; then the code.
-- Each row has what explains its place (`kev_added`, `reach_criticality`, `service_criticality`, `epss_score`,
-- `cvss_score`, `items`, `accepted`), never a computed score.
-- Filters (each null, or false, for none): p_orgs, the organizations of the exposed items (already with their
-- subtree); p_severity; p_kev (only known exploited); p_criticality (a reach of at least this level); p_class (the
-- class of the exposed item, with its subclasses); p_status (`all`, `affected`: not to check, `to_check`, `exact`: not
-- less exact); p_q (a part of the code, of an alias or of the summary); p_decision (`open`, the default: without the
-- exposures decided `not_affected` or `false_positive`; `dismissed`: only those; `all`); p_service (a business service
-- of at least this level reached); p_undecided (only exposures with no decision in force); p_opened_since (only
-- exposures found on or after this UTC day); p_mine (only the caller's items, see above); p_epss_min and p_epss_max
-- (the EPSS score in this range); p_feed (named by this feed). The counts follow every filter. Exposures and items
-- are read as the caller: an item the caller may not read is not there, and its reach is not counted. No JIT: the plan
-- is a few joins and one aggregate, and compiling it took longer than running it.
create function vulnerabilities_json(p_orgs uuid[], p_severity text, p_kev boolean, p_criticality text, p_class text,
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
    open_exposure as materialized (
        select e.ci_id, e.vuln_id, e.to_check, c.criticality,
               coalesce(d.status in ('risk_accepted', 'mitigated'), false) as accepted, e.opened_at,
               d.status as decision
        from exposure e
        join cmdb.ci c on c.id = e.ci_id and c.deleted_at is null
        left join decided d on d.ci_id = e.ci_id and d.vuln_id = e.vuln_id
        where e.closed_at is null
          and (p_orgs is null or c.org_id = any (p_orgs))
          and (p_class is null or cmdb.class_under(c.class_id, p_class))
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
        select o.ci_id, o.vuln_id, o.to_check, o.criticality, o.accepted
        from open_exposure o
        where (not coalesce(p_undecided, false) or o.decision is null)
          and (p_opened_since is null or o.opened_at >= (p_opened_since::timestamp at time zone 'UTC'))
          and (not coalesce(p_mine, false) or o.ci_id in (select m.ci_id from mine m))),
    -- The reach of each exposed item, in the organizations the caller reads (the policy of ci_reach), and the item
    -- itself (also before the worker computed its rows).
    item_reach as materialized (
        select i.ci_id,
               greatest(coalesce(max(r.crit_rank), 0), coalesce(cmdb.criticality_rank(i.criticality), 0)) as crit,
               coalesce(max(r.service_rank), 0) as service, min(r.computed_at) as computed_at
        from (select distinct o.ci_id, o.criticality from exposed o) i
        left join ci_reach r on r.ci_id = i.ci_id
        group by i.ci_id, i.criticality),
    by_vuln as (
        select o.vuln_id, count(*) as items, count(*) filter (where o.to_check) as to_check,
               count(*) filter (where o.accepted) as accepted, max(i.crit) as crit, max(i.service) as service
        from exposed o
        join item_reach i on i.ci_id = o.ci_id
        group by o.vuln_id),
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
        'items_exposed', (select count(distinct o.ci_id) from exposed o
                          where o.vuln_id in (select r.vuln_id from ranked r)),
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
