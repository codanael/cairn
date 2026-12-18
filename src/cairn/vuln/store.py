"""SQL access of the vuln module (schema `vuln`, migrations 0042 to 0052): one named statement per operation.

The logic lives in the database functions; they run as the caller, inside the session of `cairn.cmdb.api.session`, so
the rights, the write scope and row level security apply. Each statement returns one JSON document.
"""

# The list of the item, as `vuln.list_json` with `changed`; null when the caller may not read the item.
UPLOAD_SBOM = "select vuln.upload_sbom(%(ci)s::uuid, %(doc)s::jsonb)"

# Null when the caller may not read the item.
CI_SOFTWARE = "select vuln.ci_software_json(%(ci)s::uuid, %(q)s, %(limit)s::int, %(offset)s::int)"

PACKAGES = "select vuln.packages_json(%(q)s, %(ecosystem)s, %(licence)s, %(limit)s::int, %(offset)s::int)"

# The licences the lists the caller reads name (step 10, ADR 0048).
LICENCES = "select vuln.licences_json()"

# Null when the caller sees the package on no item.
VERSIONS = "select vuln.versions_json(%(purl)s)"

# Null when the caller sees the package on no item; CMD01 (422) for a version the scheme cannot read.
INSTALLS = "select vuln.installs_json(%(purl)s, %(below)s, %(limit)s::int, %(offset)s::int)"

# --- Feeds (migration 0044): the worker runs these as the owner, each in its own transaction -------------------------

# The codes of the feeds that are on, in the order of the page.
ENABLED_FEEDS = "select coalesce(jsonb_agg(code order by sort_order, code), '[]') from vuln.feed where enabled"

# `{state, import_id, kind, path}`; state `off`, `busy` or `unknown` when no import starts.
START_IMPORT = "select vuln.start_import(%(feed)s, %(job)s::bigint)"

# The files of the manifest not applied yet.
FILES_TO_APPLY = "select vuln.files_to_apply(%(import)s::bigint, %(data_date)s::timestamptz, %(files)s::jsonb)"

FILE_APPLIED = "select vuln.file_applied(%(import)s::bigint, %(path)s, %(sha)s)"

LOAD_OSV = "select vuln.load_osv(%(import)s::bigint, %(docs)s::jsonb)"

LOAD_NVD = "select vuln.load_nvd(%(import)s::bigint, %(docs)s::jsonb)"

LOAD_REDHAT = "select vuln.load_redhat(%(import)s::bigint, %(docs)s::jsonb)"

LOAD_KEV = "select vuln.load_kev(%(import)s::bigint, %(doc)s::jsonb)"

LOAD_EPSS = (
    "select vuln.load_epss(%(import)s::bigint, %(as_of)s::date, %(codes)s::text[], %(scores)s::float8[],"
    " %(percentiles)s::float8[])"
)

# Documents that Python could not read (or that the database refused one by one): counted as failed.
NOTE_PROBLEMS = "select vuln.note_batch(%(import)s::bigint, 0, 0, 0, 0, %(bad)s::jsonb)"

# The import (import_json); null when it was not running.
FINISH_IMPORT = "select vuln.finish_import(%(import)s::bigint, %(error)s)"

CHECK_FEEDS = "select vuln.check_feeds(%(hours)s::int)"

# --- Feeds: API reads and the administrator's switch -----------------------------------------------------------------

FEEDS = "select vuln.feeds_json()"

FEED_IMPORTS = "select vuln.imports_json(%(feed)s, %(limit)s::int)"

# Null when there is no such feed; CMD03 for a caller who is not an administrator.
SET_FEED = "select vuln.set_feed(%(code)s, %(enabled)s)"

# --- Matching and exposures (migration 0046) -------------------------------------------------------------------------

# The job vuln.match: first turn off the flag of the queue (its own transaction), then match, as the owner.
START_MATCH = "select vuln.start_match()"

# `{packages, versions_changed, items, opened, closed, updated}`.
RUN_MATCH = "select vuln.run_match(%(full)s::boolean)"

# The daily counts of one day (UTC); returns how many rows.
SNAPSHOT = "select vuln.snapshot(%(day)s::date)"

# Null when the caller may not read the item.
CI_VULNERABILITIES = (
    "select vuln.ci_vulnerabilities_json(%(ci)s::uuid, %(dependencies)s::boolean, %(state)s, %(limit)s::int,"
    " %(offset)s::int, %(decision)s)"
)

# --- Ranking by business impact (migration 0047) ---------------------------------------------------------------------

# The job vuln.reach and the end of the job vuln.match, as the owner: the reach of at most `limit` exposed items whose
# rows are older than `before` (`-infinity`: only the items with none). Returns how many items it computed.
REFRESH_REACH = "select vuln.refresh_reach(%(before)s::timestamptz, %(limit)s::int)"

# Table statistics after a large change (migration 0089): the planner needs them for the ranked list. Below 10,000 rows
# changed nothing is done.
ANALYZE_AFTER = "select cmdb.analyze_after(%(rows)s::bigint, %(tables)s::text[])"

# The time of the database (the start of the job vuln.reach).
DATABASE_NOW = "select now()"

# The ranked list (with the filters of the triage list, migration 0074); `orgs` is null for every organization the
# caller reads, else the ids of the organization and, with its subtree, of the organizations under it, narrowed by the
# organization scope of the top bar (`party.organization_filter`, migration 0077).
VULNERABILITIES = """
select vuln.vulnerabilities_json(
    party.organization_filter(%(organization)s::uuid, %(subtree)s::boolean, %(scope)s::uuid[]),
    %(severity)s, %(kev)s::boolean, %(criticality)s, %(class)s, %(status)s, %(q)s, %(limit)s::int, %(offset)s::int,
    %(decision)s, %(service)s, %(undecided)s::boolean, %(opened_since)s::date, %(mine)s::boolean,
    %(epss_min)s::double precision, %(epss_max)s::double precision, %(feed)s)
"""

# `detail` is null when there is no such vulnerability; then `feeds` says when each feed that is on last imported (null:
# never). The organizations as for VULNERABILITIES. Feeds belong to no organization: `GET /feeds` shows the same.
VULNERABILITY_DETAIL = """
select jsonb_build_object('detail', x.d, 'feeds', case when x.d is null then (
    select coalesce(jsonb_agg(jsonb_build_object('code', f.code, 'label', f.label, 'last_success_at', f.last_success_at)
                              order by f.sort_order, f.code), '[]')
    from vuln.feed f where f.enabled) end)
from (select vuln.vulnerability_detail_json(
    %(code)s,
    party.organization_filter(%(organization)s::uuid, %(subtree)s::boolean, %(scope)s::uuid[])) as d) x
"""

# Null when there is no such vulnerability. The organizations as for VULNERABILITIES.
VULNERABILITY_EXPOSED = """
select vuln.vulnerability_exposed_json(
    %(code)s,
    party.organization_filter(%(organization)s::uuid, %(subtree)s::boolean, %(scope)s::uuid[]),
    %(class)s, %(status)s, %(limit)s::int, %(offset)s::int, %(decision)s)
"""

# --- Decisions and exposure over time (migration 0049) ---------------------------------------------------------------

# The new decisions; null when the vulnerability or an item is unknown to the caller; CMD03 without the right to update
# an item or write access to its organization; CMD01 for an input the rules refuse.
DECIDE = """
select vuln.decide(%(code)s, %(cis)s::uuid[], %(status)s, %(justification)s, %(note)s, %(expires)s::timestamptz)
"""

# The revoked decisions; null when one is unknown to the caller; CMD03, CMD01 as for DECIDE.
REVOKE_DECISIONS = "select vuln.revoke_decisions(%(ids)s::bigint[])"

# A page of the decisions, newest first; null when `code` names no vulnerability. The organizations as for
# VULNERABILITIES.
DECISIONS = """
select vuln.decisions_json(
    %(code)s, %(ci)s::uuid,
    party.organization_filter(%(organization)s::uuid, %(subtree)s::boolean, %(scope)s::uuid[]),
    %(limit)s::int, %(offset)s::int)
"""

# The open exposures per day. The organizations as for VULNERABILITIES.
TREND = """
select vuln.trend_json(
    party.organization_filter(%(organization)s::uuid, %(subtree)s::boolean, %(scope)s::uuid[]),
    %(days)s::int)
"""

# --- Fixed versions and patches (migration 0051) ---------------------------------------------------------------------

# Null when the caller may not read the item.
CI_FIXES = "select vuln.ci_fixes_json(%(ci)s::uuid)"

# The organizations as for VULNERABILITIES.
PATCHES = """
select vuln.patches_json(
    party.organization_filter(%(organization)s::uuid, %(subtree)s::boolean, %(scope)s::uuid[]),
    %(vulnerability)s, %(q)s, %(limit)s::int, %(offset)s::int)
"""

# Null when no feed has an advisory with this id. The organizations as for VULNERABILITIES.
PATCH_ITEMS = """
select vuln.patch_items_json(
    %(code)s,
    party.organization_filter(%(organization)s::uuid, %(subtree)s::boolean, %(scope)s::uuid[]),
    %(limit)s::int, %(offset)s::int)
"""
