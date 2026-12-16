"""SQL access of the reporting module (schema `reporting`, migrations 0060 to 0062, 0066 and 0067): one named statement
per operation.

The logic lives in the database functions. They run as the caller, inside the session of `cairn.cmdb.api.session`, so
row level security and the rights checks of the triggers apply; they run the engine only through the functions the
cmdb module publishes (`cmdb.search_json`, `cmdb.search_rows`, `cmdb.filter_check`, `cmdb.search_groups`,
`cmdb.search_count`). `me` is the Keycloak subject of the caller (null with sign-in off). Each statement returns one
JSON document, but the rows of an export.
"""

from cairn.cmdb.api import DUPLICATE_COUNT
from cairn.recon.api import RUN_NEEDS_ACTION

# `{total, limit, offset, items}`: the searches the caller sees, favourites first.
SAVED_QUERIES = "select reporting.saved_queries_json(%(me)s, %(favourites)s::boolean, %(limit)s::int, %(offset)s::int)"

# Null when the caller may not open the search.
SAVED_QUERY = "select reporting.saved_query_get(%(code)s, %(me)s)"

# The new search; CMD03 for a sharing the caller may not do, CMD01 for a query the engine refuses.
SAVE_QUERY = """
select reporting.save_query(%(name)s, %(description)s, %(query)s::jsonb, %(visibility)s, %(organization)s::uuid)
"""

# Null when the caller may not open it; `{"stale": true}` for an old row_version; CMD03 when not the owner or an
# administrator.
UPDATE_QUERY = "select reporting.update_saved_query(%(code)s, %(me)s, %(changes)s::jsonb, %(row_version)s::int)"

# Null when the caller may not open it; CMD03 when not the owner or an administrator.
DELETE_QUERY = "select reporting.delete_saved_query(%(code)s, %(me)s)"

# A page of the items of the search, as the caller; null when they may not open it; CMD01 when it needs a fix.
RUN_QUERY = "select reporting.run_json(%(code)s, %(me)s, %(limit)s::int, %(offset)s::int)"

# The rows of the search for an export (the header first); no row when the caller may not open it. Read by
# `Session.stream` in blocks (ADR 0054).
QUERY_ROWS = "select r from reporting.saved_query_rows(%(code)s, %(me)s, %(max)s::int) r"

# Whether the search has the caller's star now; null when they may not open it.
SET_FAVOURITE = "select reporting.set_favourite(%(code)s, %(me)s, %(on)s::boolean)"

# --- Data quality rules (migration 0061, ADR 0058) -------------------------------------------------------------------

# The organizations of a read: null for every organization the caller reads, else the organization and, with
# `subtree`, the organizations under it (as the vulnerability pages).
_ORGS = """
    case when %(organization)s::uuid is null then null
         when %(subtree)s::boolean then array(select party.organization_subtree(%(organization)s::uuid))
         else array[%(organization)s::uuid] end"""

# `{day, items}`: every rule with its counts of the day of the last run, among the items the caller reads.
QUALITY_RULES = f"select reporting.quality_rules_json({_ORGS})"  # noqa: S608 (constant fragments only)

# One rule with its counts; null when there is no such rule.
QUALITY_RULE = f"select reporting.quality_rule_get(%(code)s, {_ORGS})"  # noqa: S608

# The new rule; CMD03 when the caller is not an administrator, CMD01 for a scope or a test the engine refuses,
# CMD05 for a code that is taken.
CREATE_QUALITY_RULE = "select reporting.create_quality_rule(%(rule)s::jsonb)"

# Null when there is no such rule; `{"stale": true}` for an old row_version; CMD03 when not an administrator.
UPDATE_QUALITY_RULE = "select reporting.update_quality_rule(%(code)s, %(changes)s::jsonb, %(row_version)s::int)"

# Null when there is no such rule; CMD03 when not an administrator.
DELETE_QUALITY_RULE = "select reporting.delete_quality_rule(%(code)s)"

# "Run now": `{job_id, queued_already}`; CMD03 when not an administrator.
REQUEST_QUALITY_RUN = "select reporting.request_quality_run()"

# The summary among the items the caller reads: counts in total, per rule, per organization, and per day.
QUALITY_SUMMARY = f"""
select reporting.quality_summary_json({_ORGS}, %(by_org)s::boolean, %(days)s::int)
"""  # noqa: S608

# The last runs, newest first.
QUALITY_RUNS = "select reporting.quality_runs_json(%(limit)s::int)"

# --- The job reporting.quality_run (the worker, as the owner of the tables) ------------------------------------------

# A new run and the ids of the rules that are on.
QUALITY_START = "select reporting.quality_start(%(job)s::bigint)"

# The set-up statement of the transaction of one rule: its time limit.
QUALITY_TIME_LIMIT = "select set_config('statement_timeout', %(ms)s, true)"

# One rule: one set-based statement (findings and counts of the day). Null when the rule is gone or off.
QUALITY_RUN_RULE = "select reporting.quality_run_rule(%(run)s::bigint, %(rule)s::bigint)"

# A rule stopped by its time limit is broken.
QUALITY_RULE_FAILED = "select reporting.quality_rule_failed(%(rule)s::bigint, %(message)s)"

# The end of a run: `{run_id, rules, broken}`.
QUALITY_FINISH = "select reporting.quality_finish(%(run)s::bigint)"

# --- Data quality screens (migration 0062) ---------------------------------------------------------------------------

# `{code, name, total, limit, offset, items}`: a page of the findings of a rule, among the items the caller reads; null
# when there is no such rule.
QUALITY_ITEMS = f"""
select reporting.quality_items_json(%(code)s, {_ORGS}, %(limit)s::int, %(offset)s::int)
"""  # noqa: S608

# The findings of a rule for an export (the header first); no row when there is no such rule. Read by `Session.stream`
# in blocks (ADR 0054).
QUALITY_ROWS = f"""
select r from reporting.quality_finding_rows(%(code)s, {_ORGS}, %(max)s::int) r
"""  # noqa: S608

# `{ci_id, items}`: the rules an item breaks, among the findings the caller reads; null when they may not read it.
CI_QUALITY = "select reporting.ci_quality_json(%(ci)s::uuid)"

# --- Dashboards (migration 0066, ADR 0059) ---------------------------------------------------------------------------

# `{total, limit, offset, items}`: the dashboards the caller sees, the starred ones first, then by name; with
# `favourites`, the starred ones only (migration 0067).
DASHBOARDS = "select reporting.dashboards_json(%(me)s, %(favourites)s::boolean, %(limit)s::int, %(offset)s::int)"

# The definition with its widgets; null when the caller may not open it.
DASHBOARD = "select reporting.dashboard_get(%(code)s, %(me)s)"

# The numbers of every widget, as the caller; null when they may not open it. A widget that fails gives its message.
DASHBOARD_DATA = "select reporting.dashboard_data_json(%(code)s, %(me)s)"

# --- The dashboard editor (migration 0067) ---------------------------------------------------------------------------

# The new dashboard (its definition); CMD03 for a sharing the caller may not do, CMD01 for a widget that does not run.
SAVE_DASHBOARD = """
select reporting.save_dashboard(%(name)s, %(description)s, %(widgets)s::jsonb, %(visibility)s, %(organization)s::uuid,
                                %(me)s)
"""

# Null when the caller may not open it; `{"stale": true}` for an old row_version; CMD03 when not the owner or an
# administrator; CMD01 for a widget that does not run.
UPDATE_DASHBOARD = "select reporting.update_dashboard(%(code)s, %(me)s, %(changes)s::jsonb, %(row_version)s::int)"

# Null when the caller may not open it; CMD03 when not the owner or an administrator.
DELETE_DASHBOARD = "select reporting.delete_dashboard(%(code)s, %(me)s)"

# `{widgets}`: the numbers of widgets that are not saved, as the caller. Writes nothing.
PREVIEW_DASHBOARD = "select reporting.dashboard_preview_json(%(widgets)s::jsonb, %(me)s)"

# Whether the dashboard has the caller's star now; null when they may not open it.
SET_DASHBOARD_FAVOURITE = "select reporting.set_dashboard_favourite(%(code)s, %(me)s, %(on)s::boolean)"

# --- Home of the Editor profile (UX plan step U7) --------------------------------------------------------------------

# The items of the caller: the live items, not in an obsolete lifecycle state, where the caller's person or one of
# their teams (`rights.caller_parties()`, set by rights.set_caller, migration 0073) is the owner, the business owner,
# the technical owner or the support team: the search "My items" of Home (`me` in a contact test). Read as the caller
# (row level security on cmdb.ci): an item of another unit never comes in, even with a contact of the caller's team.
# None with sign-in off or for a caller who is no person of Cairn.
_MINE = """
mine as materialized (
    select c.id, c.name, c.class_id, c.criticality, c.created_at,
           cmdb.ci_end_of_support(c.product_model_id, c.os_model_id) as end_of_support,
           c.product_model_id, c.os_model_id
    from cmdb.ci c
    where c.deleted_at is null{obsolete}
      and c.id in (select ct.ci_id from party.ci_contact ct
                   where ct.party_id = any ((select rights.caller_parties())::uuid[])
                     and ct.role in ('owner', 'business_owner', 'technical_owner', 'support_team')
                     and ct.deleted_at is null))"""
_NOT_OBSOLETE = """
      and c.lifecycle not in (select s.code from cmdb.lifecycle_state s where s.is_obsolete)"""

# `{person, items, vulnerable, ended, data_errors, total, limit, rows}`: what needs the caller on their items (UX plan
# section 5.1, "Needs your action"). The counts are of every item of the caller: `vulnerable` has an open exposure not
# decided not affected or false positive (as the Vulnerabilities page counts), `ended` is past its end of support
# (`cmdb.eol_status` 'ended', as the filter `eol_status`), `data_errors` breaks a data quality rule at the last run.
# `rows` are the first `limit` of the `total` items with at least one reason, the most critical first; each reason has
# its kind, a detail (a CVE, a product model, a rule) and since when (a UTC day):
# - exploited_vulnerability / critical_vulnerability: an open exposure to a CVE in the CISA KEV list, or of critical
#   severity, with no decision in force (a risk accepted or mitigated until a date needs no action until then);
# - end_of_support: the earliest end of support of its product model and operating system is past;
# - no_owner, no_support_team, no_criticality: an application or a business service with no contact of that role,
#   or no business criticality (only these classes: on every server or disk these reasons would fill the list);
# - data_error: it breaks a data quality rule (the most severe one is named).
# One statement, as the caller: the exposures, decisions and findings follow their policies too.
HOME_ATTENTION = f"""
with{_MINE.format(obsolete=_NOT_OBSOLETE)},
exposed as materialized (
    select e.ci_id, e.opened_at, v.code, v.severity, v.kev_added, v.cvss_score, d.status
    from mine m
    join vuln.exposure e on e.ci_id = m.id and e.closed_at is null
    join vuln.vulnerability v on v.id = e.vuln_id
    left join vuln.current_decision d on d.ci_id = e.ci_id and d.vuln_id = e.vuln_id
    where d.status is null or d.status not in ('not_affected', 'false_positive')),
urgent as (
    select distinct on (x.ci_id) x.ci_id, x.code, x.kev_added is not null as exploited,
           count(*) over (partition by x.ci_id) as n,
           min(x.opened_at) over (partition by x.ci_id) as since
    from exposed x
    where (x.kev_added is not null or x.severity = 'critical')
      and (x.status is null or x.status not in ('risk_accepted', 'mitigated'))
    order by x.ci_id, x.kev_added is null, x.cvss_score desc nulls last, x.code),
findings as (
    select distinct on (f.ci_id) f.ci_id, r.name,
           count(*) over (partition by f.ci_id) as n,
           min(f.since) over (partition by f.ci_id) as since
    from mine m
    join reporting.quality_finding f on f.ci_id = m.id
    join reporting.quality_rule r on r.id = f.rule_id
    order by f.ci_id, case r.severity when 'high' then 0 when 'medium' then 1 else 2 end, lower(r.name), r.code),
apps as (
    select k.id from cmdb.ci_class k
    where cmdb.class_under(k.id, 'application') or cmdb.class_under(k.id, 'business_service')),
contacts as (
    select m.id,
           exists (select 1 from party.ci_contact ct where ct.ci_id = m.id and ct.role = 'owner'
                   and ct.deleted_at is null) as has_owner,
           exists (select 1 from party.ci_contact ct where ct.ci_id = m.id and ct.role = 'support_team'
                   and ct.deleted_at is null) as has_support
    from mine m where m.class_id in (select a.id from apps a)),
reasons as (
    select u.ci_id, case when u.exploited then 1 else 2 end as prio,
           case when u.exploited then 'exploited_vulnerability' else 'critical_vulnerability' end as kind,
           u.code as detail, u.n::int as n, (u.since at time zone 'UTC')::date as since
    from urgent u
    union all
    select m.id, 3, 'end_of_support',
           (select concat_ws(' ', f.name, p.name, nullif(p.version, ''))
            from catalog.product_model p join catalog.manufacturer f on f.id = p.manufacturer_id
            where p.id in (m.product_model_id, m.os_model_id) and p.end_of_support = m.end_of_support
            order by p.name, p.id limit 1),
           1, m.end_of_support
    from mine m where cmdb.eol_status(m.end_of_support) = 'ended'
    union all
    select m.id, 4, 'no_owner', null, 1, (m.created_at at time zone 'UTC')::date
    from mine m join contacts k on k.id = m.id where not k.has_owner
    union all
    select m.id, 5, 'no_support_team', null, 1, (m.created_at at time zone 'UTC')::date
    from mine m join contacts k on k.id = m.id where not k.has_support
    union all
    select m.id, 6, 'no_criticality', null, 1, (m.created_at at time zone 'UTC')::date
    from mine m
    where m.criticality is null and m.class_id in (select a.id from apps a)
    union all
    select f.ci_id, 7, 'data_error', f.name, f.n::int, (f.since at time zone 'UTC')::date
    from findings f),
needing as (
    select m.id, m.name, m.class_id, m.criticality, min(r.prio) as prio,
           jsonb_agg(jsonb_build_object('kind', r.kind, 'detail', r.detail, 'count', r.n, 'since', r.since)
                     order by r.prio) as reasons,
           (array_agg(r.since order by r.prio))[1] as since
    from mine m join reasons r on r.ci_id = m.id
    group by m.id, m.name, m.class_id, m.criticality),
page as (
    select n.* from needing n
    order by cmdb.criticality_rank(n.criticality) desc nulls last, n.prio, lower(n.name), n.id
    limit %(limit)s)
select jsonb_build_object(
    'person', cardinality((select rights.caller_parties())::uuid[]) > 0,
    'items', (select count(*) from mine),
    'vulnerable', (select count(distinct x.ci_id) from exposed x),
    'ended', (select count(*) from mine m where cmdb.eol_status(m.end_of_support) = 'ended'),
    'data_errors', (select count(distinct f.ci_id) from findings f),
    'total', (select count(*) from needing),
    'limit', %(limit)s::int,
    'rows', (select coalesce(jsonb_agg(jsonb_build_object(
                 'id', p.id, 'name', p.name, 'class', k.code, 'class_label', k.label, 'criticality', p.criticality,
                 'since', p.since, 'reasons', p.reasons)
                 order by cmdb.criticality_rank(p.criticality) desc nulls last, p.prio, lower(p.name), p.id),
                 '[]'::jsonb)
             from page p join cmdb.ci_class k on k.id = p.class_id))
"""  # noqa: S608 (constant fragments only)

# `{person, limit, items}`: the newest versions of the caller's items (any lifecycle state: retiring an item is a
# change to show), newest first, with who made them, from where and why, and the fields they changed (a label for
# people: the label of the attribute for `attrs.<code>`). No value is given: the item page has the history. Read as
# the caller: the policy of cmdb.ci_history keeps only the versions written while the item was in an organization the
# caller reads. A version with no field changed (only its identifiers) is left out.
HOME_CHANGES = f"""
with{_MINE.format(obsolete="")},
versions as (
    select h.ci_id, h.row_version, h.valid_from, h.op, h.diff, h.change_set_id
    from mine m
    cross join lateral (
        select h.* from cmdb.ci_history h
        where h.ci_id = m.id and not (h.op = 'U' and h.diff = '{{}}'::jsonb)
        order by h.row_version desc limit %(limit)s) h
    order by h.valid_from desc, h.ci_id, h.row_version desc
    limit %(limit)s)
select jsonb_build_object(
    'person', cardinality((select rights.caller_parties())::uuid[]) > 0,
    'limit', %(limit)s::int,
    'items', (select coalesce(jsonb_agg(jsonb_build_object(
                  'ci_id', v.ci_id, 'name', m.name, 'class_label', k.label, 'version', v.row_version, 'op', v.op,
                  'at', v.valid_from, 'actor', cs.actor, 'origin', cs.origin, 'reason', cs.reason,
                  'fields', case when v.op = 'U' then (
                      select coalesce(jsonb_agg(jsonb_build_object('code', d.key, 'label', d.label)
                                                order by d.label, d.key), '[]'::jsonb)
                      from (select e.key, coalesce(
                                       (select a.label from cmdb.class_attr_effective a
                                        where a.class_id = m.class_id and 'attrs.' || a.code = e.key),
                                       case e.key when 'name' then 'Name' when 'lifecycle' then 'Lifecycle'
                                                  when 'criticality' then 'Criticality'
                                                  when 'org_id' then 'Organization'
                                                  when 'product_model_id' then 'Product model'
                                                  when 'os_model_id' then 'Operating system'
                                                  when 'location_id' then 'Location'
                                                  when 'deleted_at' then 'Deleted'
                                                  else initcap(replace(replace(e.key, 'attrs.', ''), '_', ' '))
                                       end) as label
                            from jsonb_object_keys(v.diff) e(key)) d)
                  else '[]'::jsonb end)
                  order by v.valid_from desc, v.ci_id, v.row_version desc), '[]'::jsonb)
              from versions v
              join mine m on m.id = v.ci_id
              join cmdb.ci_class k on k.id = m.class_id
              join cmdb.change_set cs on cs.id = v.change_set_id))
"""  # noqa: S608 (constant fragments only)

# --- Home of Data care: the "To do" counts (UX plan step U15) -------------------------------------------------------

# `{runs, to_review, to_link, duplicates, quality}`: what waits for a person in the data, each count the number of the
# page of today that lists it, as the caller (row level security: a unit counts the runs and records of its own sources
# and the items it reads):
# - runs: the runs of the filter "needs action" of Sync runs (`RUN_NEEDS_ACTION` of the recon module): `waiting` for
#   approval with no safety stop, `held` by the safety stop (a `stop_reason`), `failed` and the newest of their source;
# - to_review: the records of "Records to review" (the test of recon.review_page, migration 0037);
# - to_link: the records of "Records to link" (the filter `to_link` of recon.source_records_json, migration 0054);
#   these two counts stop at TODO_BOUND + 1 (`bound` in the answer): a first import can leave many thousands of
#   records, and a scoped caller checks the policy of each record it counts. Above the bound the page says "1,000+".
#   The indexes of migration 0075 (and 0033, 0037) read only the records that can count;
# - duplicates: the pairs of "Possible duplicates" with its defaults (`DUPLICATE_COUNT` of the cmdb module);
# - quality: the errors of the last data quality run in total (as the summary of "Data quality"), the rules with an
#   error, and the rule with the most errors.
# One statement; it writes nothing. `class` is the parameter of DUPLICATE_COUNT (null: every class).
TODO_BOUND = 1000
HOME_TODO = f"""
with runs as materialized (
    select r.state, r.stop_reason from recon.run r where {RUN_NEEDS_ACTION}),
quality as materialized (
    select q.code, q.name, sum(d.errors) as errors
    from reporting.quality_daily d
    join reporting.quality_rule q on q.id = d.rule_id
    where d.day = (select reporting.quality_day())
    group by q.id, q.code, q.name)
select jsonb_build_object(
    'runs', jsonb_build_object(
        'waiting', (select count(*) from runs r where r.state <> 'failed' and r.stop_reason is null),
        'held', (select count(*) from runs r where r.state <> 'failed' and r.stop_reason is not null),
        'failed', (select count(*) from runs r where r.state = 'failed')),
    'bound', {TODO_BOUND},
    'to_review', (select count(*) from (
                      select from recon.source_record x
                      where x.status in ('ambiguous', 'conflict', 'unmatched')
                         or (x.status = 'suppressed' and x.decision is null)
                      limit {TODO_BOUND} + 1) b),
    'to_link', (select count(*) from (
                    select from recon.source_record x
                    where not x.record_type = any (recon.party_types() || recon.software_types())
                      and x.ci_id is null and x.decision is distinct from 'ignore'
                      and not exists (select 1 from recon.record_link l where l.record_id = x.id)
                    limit {TODO_BOUND} + 1) b),
    'duplicates', {DUPLICATE_COUNT},
    'quality', jsonb_build_object(
        'day', (select reporting.quality_day()),
        'errors', (select coalesce(sum(q.errors), 0) from quality q),
        'rules', (select count(*) from quality q where q.errors > 0),
        'worst', (select jsonb_build_object('code', q.code, 'name', q.name, 'errors', q.errors)
                  from quality q where q.errors > 0
                  order by q.errors desc, lower(q.name), q.code limit 1)))
"""  # noqa: S608 (constant fragments only)
