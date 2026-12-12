"""SQL access of the reporting module (schema `reporting`, migrations 0060 to 0062, 0066 and 0067): one named statement
per operation.

The logic lives in the database functions. They run as the caller, inside the session of `cairn.cmdb.api.session`, so
row level security and the rights checks of the triggers apply; they run the engine only through the functions the
cmdb module publishes (`cmdb.search_json`, `cmdb.search_rows`, `cmdb.filter_check`, `cmdb.search_groups`,
`cmdb.search_count`). `me` is the Keycloak subject of the caller (null with sign-in off). Each statement returns one
JSON document, but the rows of an export.
"""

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
