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

# A page of runs the caller may read (row level security), newest first. A filter left null holds every run: the
# filters are few and the runs of one source are found through the index run_source. One row more than `limit` is read
# to tell whether older ones exist.
LIST_RUNS = """
with hit as (
    select r.id
    from recon.run r
    where (%(source)s::text is null
           or r.source_id = (select s.id from recon.source s where s.code = %(source)s::text))
      and (%(run_id)s::bigint is null or r.id = %(run_id)s::bigint)
      and (%(state)s::text is null or r.state = %(state)s::text)
    order by r.id desc
    limit %(limit)s::int + 1 offset %(offset)s::int)
select jsonb_build_object(
    'limit', %(limit)s::int, 'offset', %(offset)s::int,
    'more', (select count(*) from hit) > %(limit)s::int,
    'items', (select coalesce(jsonb_agg(recon.run_json(p.id) order by p.id desc), '[]'::jsonb)
              from (select id from hit order by id desc limit %(limit)s::int) p))
"""
