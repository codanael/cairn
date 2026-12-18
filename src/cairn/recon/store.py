"""SQL access of the recon module (schema `recon`, migration 0032): one named statement per operation.

The logic lives in the database functions of migration 0032; they run as the caller, inside the session of
`cairn.cmdb.api.session`, so the rights, the write scope and row level security apply. Each statement returns one
JSON document.
"""

LIST_SOURCES = """
select coalesce(jsonb_agg(recon.source_json(s.id) order by s.code), '[]'::jsonb) from recon.source s
"""

GET_SOURCE = "select recon.source_json(s.id) from recon.source s where s.code = %(code)s"

CREATE_SOURCE = "select recon.create_source(%(source)s::jsonb)"

# Null for an unknown source; `{"conflict": true}` when its row_version moved on.
UPDATE_SOURCE = "select recon.update_source(%(code)s, %(patch)s::jsonb, %(row_version)s::int)"

# Null for an unknown source. The newest changes first, with who, why and from where (cmdb.change_set_info).
SOURCE_HISTORY = """
select case when exists (select 1 from recon.source where code = %(code)s) then
    (select coalesce(jsonb_agg(jsonb_build_object(
         'id', h.id, 'at', h.at, 'kind', h.kind, 'op', h.op, 'diff', h.diff,
         'change_set', (select jsonb_build_object('actor', c.actor, 'reason', c.reason, 'ticket', c.ticket_ref,
                                                  'origin', c.origin)
                        from cmdb.change_set_info c where c.id = h.change_set_id))
         order by h.id desc), '[]'::jsonb)
     from (select h.* from recon.config_history h join recon.source s on s.id = h.source_id
           where s.code = %(code)s order by h.id desc limit %(limit)s::int) h)
end
"""

OPEN_RUN = "select recon.open_run(%(code)s, %(full)s::boolean, %(record_types)s::text[], %(mode)s)"

SEND_RECORDS = "select recon.send_records(%(code)s, %(run)s::bigint, %(records)s::jsonb)"

COMPLETE_RUN = "select recon.complete_run(%(code)s, %(run)s::bigint, %(counts)s::jsonb)"

ABORT_RUN = "select recon.abort_run(%(code)s, %(run)s::bigint)"

# The runs that need a person (UX plan step U15, "needs action"), on a run `r` of recon.run: a run that waits for
# approval (`planned`, with a `stop_reason` when the safety stop holds it; `held` is not used, ADR 0032), and a failed
# run that is the newest run of its source (once the source runs again, the failure no longer needs anyone). A file
# import (`own_records`, migration 0038: the shared source of files, where each person sees only their own runs) is
# compared only with the later imports of the same person (`run_as_subject`), so the answer does not depend on who
# reads: the person keeps their failed import until they import again, and an administrator sees it too, even after
# someone else's import. The index run_needs_action (migration 0075) holds the runs that can match; the newest run of
# a source is read backwards on an index (one row, even for a source with thousands of runs). The page Sync runs and
# the "To do" counts of Home (`cairn.reporting`) use this one text, so their numbers agree.
NEEDS_ACTION = """(r.state in ('planned', 'held')
       or (r.state = 'failed'
           and r.id = (select n.id from recon.run n
                       where n.source_id = r.source_id
                         and (not r.own_records
                              or (n.own_records and n.run_as_subject is not distinct from r.run_as_subject))
                       order by n.id desc limit 1)))"""

# A page of runs the caller may read (row level security), newest first. A filter left null holds every run: the
# filters are few and the runs of one source are found through the index run_source. One row more than `limit` is read
# to tell whether older ones exist. With `needs_action`, only the runs of NEEDS_ACTION.
LIST_RUNS = f"""
with hit as (
    select r.id
    from recon.run r
    where (%(source)s::text is null
           or r.source_id = (select s.id from recon.source s where s.code = %(source)s::text))
      and (%(run_id)s::bigint is null or r.id = %(run_id)s::bigint)
      and (%(state)s::text is null or r.state = %(state)s::text)
      and (not %(needs_action)s::boolean or {NEEDS_ACTION})
    order by r.id desc
    limit %(limit)s::int + 1 offset %(offset)s::int)
select jsonb_build_object(
    'limit', %(limit)s::int, 'offset', %(offset)s::int,
    'more', (select count(*) from hit) > %(limit)s::int,
    'items', (select coalesce(jsonb_agg(recon.run_json(p.id) order by p.id desc), '[]'::jsonb)
              from (select id from hit order by id desc limit %(limit)s::int) p))
"""  # noqa: S608 (constant fragments only)

# --- Step 2: mapping, rules, the plan and the review queue (migration 0033) ------------------------------------------

# Null for an unknown source.
GET_MAPPING = "select recon.mapping_json(%(code)s)"

# Null for an unknown source; `{"conflict": true}` when the mapping changed since `version`.
SET_MAPPING = "select recon.set_mapping(%(code)s, %(rows)s::jsonb, %(version)s::bigint)"

GET_OWNER_RULES = "select recon.owner_rules_json(%(code)s)"

SET_OWNER_RULES = "select recon.set_owner_rules(%(code)s, %(rules)s::jsonb)"

LIST_IDENT_RULES = "select recon.ident_rules_json()"

# Null for an unknown class.
SET_IDENT_RULES = "select recon.set_ident_rules(%(class)s, %(rules)s::jsonb)"

# Null when the caller may not read the run (row level security) or it does not exist.
# With `errors`, only the records with an error (migration 0041).
RUN_ITEMS = """
select recon.run_items_json(%(run)s::bigint, %(action)s::text, %(errors)s::boolean, %(limit)s::int, %(offset)s::int)
"""

REVIEW_PAGE = "select recon.review_page(%(source)s::text, %(status)s::text, %(limit)s::int, %(offset)s::int)"

# Null for an unknown record (or one the caller may not read).
DECIDE = "select recon.decide(%(record)s::bigint, %(decision)s::text, %(ci)s::uuid)"

# --- The job `recon.run` (cairn.recon.jobs) ------------------------------------------------------------------------

# Read by the worker (the owner, no roles): who the run writes as, and its state. Null for an unknown run.
RUN_IDENTITY = """
select jsonb_build_object('state', r.state, 'roles', to_jsonb(r.run_as_roles), 'subject', r.run_as_subject,
                          'source', (select s.code from recon.source s where s.id = r.source_id))
from recon.run r where r.id = %(run)s::bigint
"""

# The set-up statement of each step: the run's roles and subject, as a request of its source would have (migration
# 0016). With reading by organization on, the transaction becomes cairn_scoped.
SET_CALLER = "select rights.set_caller(%(roles)s::text[], %(subject)s)"

PREPARE_RUN = "select recon.prepare_run(%(run)s::bigint)"
MATCH_RUN = "select recon.match_run(%(run)s::bigint)"
# Right after the match (migration 0037): a record whose item is deleted matches it again when a sync deleted it (it
# is restored), else it waits in the review queue.
MATCH_DELETED = "select recon.match_deleted(%(run)s::bigint)"
# Right after the match (migration 0038): a record of a file that no rule matched takes the item of its class with its
# name, as the CSV import does. Nothing for other sources.
MATCH_FILE = "select recon.match_file(%(run)s::bigint)"
PLAN_RUN = "select recon.plan_run(%(run)s::bigint)"

# Run by the worker: the run fails with the message. Null when the run was not loaded or matching.
FAIL_RUN = "select recon.fail_run(%(run)s::bigint, %(message)s)"

CLEANUP_RUN_ITEMS = "select recon.cleanup_run_items(%(days)s::int)"

# --- Step 3: claims, winner rules and the manual lock (migration 0034) -----------------------------------------------

# What the sources say about an item (the explain panel). Null when the caller may not read the item. The payload of a
# record is null when the caller may not see the records of its source (migration 0036).
CI_SOURCES = "select recon.ci_sources_json(%(ci)s::uuid)"

# Remove the manual claim of a field and write the next winner, in one statement. Null for an unknown item, one the
# caller may not read, or a field without a manual claim.
UNLOCK_CLAIM = "select recon.unlock_claim(%(ci)s::uuid, %(field)s::text)"

LIST_RECON_RULES = "select recon.recon_rules_json()"

SET_RECON_RULES = "select recon.set_recon_rules(%(rules)s::jsonb)"

# --- Step 4: apply (migration 0035) -----------------------------------------------------------------------------------

# Read by the worker (the owner, no roles): who the run writes as, its source, its uid (the request id of its change
# sets), its state, how far the apply step is, and whether a change set opened the run (its heartbeat batch then opens
# none of its own, migration 0037); whether it is applied all or nothing, whether it is an import by hand and who sent
# its file (migration 0038). Null for an unknown run.
RUN_APPLY_INFO = """
select jsonb_build_object('state', r.state, 'roles', to_jsonb(r.run_as_roles), 'subject', r.run_as_subject,
                          'source', s.code, 'uid', r.uid, 'applied_batch', r.applied_batch, 'batches', r.batches,
                          'opened_by_change_set', r.change_set_id is not null, 'atomic', r.atomic,
                          'by_hand', r.own_records, 'started_by', r.started_by)
from recon.run r join recon.source s on s.id = r.source_id
where r.id = %(run)s::bigint
"""

# The set-up statement of a batch that writes items or relationships: a change set of origin `sync`, as the source;
# for the import by hand, origin `csv` with the person who sent the file as the actor (migration 0038).
BEGIN_SYNC_CHANGE = """
select cmdb.begin_change(%(actor)s, %(reason)s, %(request)s::uuid, null, %(origin)s, %(subject)s, %(roles)s::text[])
"""

START_APPLY = "select recon.start_apply(%(run)s::bigint, %(size)s::int)"
APPLY_BATCH = "select recon.apply_batch(%(run)s::bigint, %(batch)s::int, %(one_by_one)s::boolean)"
FINISH_APPLY = "select recon.finish_apply(%(run)s::bigint)"

# Run by the worker: the job of the run again, later (another run is applying).
REQUEUE_RUN = """
insert into jobs.job (kind, payload, created_by, run_after)
values ('recon.run', %(payload)s::jsonb, 'recon', now() + make_interval(secs => %(after)s::int))
returning id
"""

# Null when the caller may not read the run (row level security) or it does not exist.
APPROVE_RUN = "select recon.approve_run(%(run)s::bigint, %(atomic)s::boolean)"
CANCEL_RUN = "select recon.cancel_run(%(run)s::bigint)"

# Read by the worker: the counts of a run (numbers only), for the job result.
RUN_COUNTS = "select jsonb_build_object('counts', r.counts) from recon.run r where r.id = %(run)s::bigint"

# Table statistics after a large run (migration 0089). Below 10,000 rows changed nothing is done.
ANALYZE_AFTER = "select cmdb.analyze_after(%(rows)s::bigint, %(tables)s::text[])"

# The first statement of the transaction that matches, plans and starts a run, after its set-up: the apply lock.
APPLY_LOCK = "select recon.apply_lock()"

# Run by the worker before it plans a run: is another run applying? An applying run that has no job left (its job gave
# up after its last attempt, or was deleted) gets its job again, so that it goes on from its last batch instead of
# holding the apply slot forever. The job holds the run id only (ADR 0017).
APPLY_SLOT = """
with busy as (
    select r.id from recon.run r where r.state = 'applying' and r.id <> %(run)s::bigint),
resumed as (
    insert into jobs.job (kind, payload, created_by)
    select 'recon.run', jsonb_build_object('run_id', b.id), 'recon'
    from busy b
    where not exists (select 1 from jobs.job j
                      where j.kind = 'recon.run' and j.state in ('queued', 'running')
                        and j.payload ->> 'run_id' = b.id::text)
    returning id)
select jsonb_build_object('busy', exists (select 1 from busy), 'resumed', (select count(*) from resumed))
"""

# --- Step 6: missing, stale and the safety stop (migration 0037) ------------------------------------------------------

# Run by the worker: note the sources with no successful run for a while (nothing is retired).
CHECK_SILENT = "select recon.check_silent_sources()"

# --- Step 7: the mapped CSV import (migration 0038) -------------------------------------------------------------------

# A file sent to a source of the kind `file`: a run in mode review with the rows staged. Null for an unknown source.
UPLOAD_FILE = """
select recon.upload_file(%(code)s, %(header)s::text[], %(rows)s::jsonb, %(key)s, %(full)s::boolean,
                         %(decimal_comma)s::boolean)
"""

# The run of a file: its columns, first rows and mapping. Null when the caller may not read it, or it is not a file.
FILE_RUN = "select recon.file_run_json(%(run)s::bigint)"

SET_RUN_MAPPING = "select recon.set_run_mapping(%(run)s::bigint, %(rows)s::jsonb, %(save)s::boolean)"

PLAN_FILE_RUN = "select recon.plan_file_run(%(run)s::bigint)"

# Every batch of an `atomic` run and its end, in the one transaction of the job (all or nothing).
APPLY_ATOMIC = "select recon.apply_atomic(%(run)s::bigint)"

# A JSON bundle as one run of its source (open, store the records, complete), checked by the API before.
LOAD_BUNDLE = "select recon.load_bundle(%(code)s, %(full)s::boolean, %(records)s::jsonb)"

# --- Step 9: the connector toolkit and the sync of people and teams (migration 0040) ---------------------------------

# A run as JSON, as the caller sees it (DbSink.read_plan). Null when the caller may not read it.
RUN_JSON = "select recon.run_json(%(run)s::bigint)"

# Read by the worker (the owner, no roles) for the job `recon.collect`: the source, its settings and the name of its
# secret (never a secret), whether it has a mapping, and whether it has had a run. Null for an unknown source.
COLLECT_SOURCE = """
select jsonb_build_object('kind', s.kind, 'connector', s.connector, 'enabled', s.enabled, 'subject', s.subject,
                          'roles', to_jsonb(s.roles), 'settings', coalesce(c.settings, '{}'::jsonb),
                          'secret_name', c.secret_name,
                          'mapped', exists (select 1 from recon.source_mapping m where m.source_id = s.id),
                          'has_run', exists (select 1 from recon.run r where r.source_id = s.id))
from recon.source s
left join recon.source_config c on c.source_id = s.id
where s.code = %(code)s
"""

# Run by the worker with a change set of origin `job` (no roles): the default mapping of a connector, only for a source
# that still has none once its row is locked (migration 0041): a mapping an administrator saved meanwhile stays.
SET_DEFAULT_MAPPING = "select recon.set_default_mapping(%(code)s, %(rows)s::jsonb)"

# The lock of the "which source wins" rules (the one of recon.set_recon_rules), taken before SET_TEMPLATE_RULES in its
# transaction: that statement reads the rules (its snapshot) before the function takes the lock, so without this a
# change of the rules committed meanwhile would be lost.
LOCK_RECON_RULES = "select pg_advisory_xact_lock(hashtext('recon.recon_rule'))"

# Run by the worker with a change set of origin `job` (no roles), after LOCK_RECON_RULES, on the first collect of a
# connector source only (no run yet): the template "which source wins" rules of its connector (ADR 0041), each one
# unless a rule for the same class, field and source exists; every other rule stays. Through recon.set_recon_rules
# (history, checks). No row when there is nothing to add.
SET_TEMPLATE_RULES = """
with cur as (
    select r.class_code, r.attr, s.code as source, r.priority
    from recon.recon_rule r
    join recon.source s on s.id = r.source_id),
tpl as (
    select x.class_code, x.attr, x.source, x.priority
    from jsonb_to_recordset(%(rules)s::jsonb) as x(class_code text, attr text, source text, priority int)
    where not exists (select 1 from cur c
                      where c.class_code = x.class_code and c.attr = x.attr and c.source = x.source))
select recon.set_recon_rules((select coalesce(jsonb_agg(to_jsonb(c)), '[]'::jsonb) from cur c)
                             || (select jsonb_agg(to_jsonb(t)) from tpl t))
where exists (select 1 from tpl)
  and not exists (select 1 from recon.run r join recon.source s on s.id = r.source_id where s.code = %(code)s)
"""

# Read by the worker before each batch of people and teams: is there one left? (No change set when there is none.)
PARTY_PENDING = "select recon.party_pending(%(run)s::bigint)"

# The next batch of people, teams and memberships of an applying run, through party.sync_parties, as the source.
SYNC_PARTY_BATCH = "select recon.sync_party_batch(%(run)s::bigint, %(size)s::int)"

# Has an applying run software records (SBOMs, package lists) left to load (migration 0043)?
SOFTWARE_PENDING = "select recon.software_pending(%(run)s::bigint)"

# The next software record of an applying run, through vuln.load_record, as the source.
LOAD_SOFTWARE_BATCH = "select recon.load_software_batch(%(run)s::bigint)"

# --- Step 13: the Sync runs page, and follow-ups (migration 0041) ----------------------------------------------------

# The change sets a run wrote, with the items each changed. Null when the caller may not read the run.
RUN_CHANGE_SETS = "select recon.run_change_sets_json(%(run)s::bigint)"

# Run by the worker: cancel the files sent to the import by hand and not imported within `hours`.
EXPIRE_UPLOADS = "select recon.expire_uploads(%(hours)s::int)"

# --- Application delivery sources, step 2: links from a record to an item (migration 0054, ADR 0050) ---------------

# The "Linked records" section of an item. Null when the caller may not read the item.
CI_RECORD_LINKS = "select recon.ci_record_links_json(%(ci)s::uuid)"

# Link records to an item by hand, in one statement (the triggers check the rights). Null for an unknown item.
ADD_RECORD_LINKS = "select recon.add_record_links(%(ci)s::uuid, %(records)s::bigint[], %(role)s::text)"

# Remove a link, and refuse it when `wrong`. Null for an unknown item or link.
REMOVE_RECORD_LINK = "select recon.remove_record_link(%(ci)s::uuid, %(record)s::bigint, %(wrong)s::boolean)"

# Remove a refusal. Null for an unknown item or refusal.
REMOVE_LINK_REFUSAL = "select recon.remove_link_refusal(%(ci)s::uuid, %(record)s::bigint)"

# A page of the records of a source that the caller reads. Null for an unknown source.
SOURCE_RECORDS = """
select recon.source_records_json(%(source)s::text, %(q)s::text, %(filter)s::text, %(limit)s::int, %(offset)s::int)
"""
