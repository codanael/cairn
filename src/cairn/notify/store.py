"""SQL access of the notify module (schema `notify`, migration 0082): one named statement per operation.

The reads run as the caller, inside the session of `cairn.cmdb.api.session`, so the policy of `notify.event` applies.
The statements of the jobs run in the worker, as the owner of the tables.
"""

# `{limit, offset, more, items}`: a page of the events the caller reads, newest first (the id gives the order). One
# row more than the page tells whether an older page exists: no count of every event. The organization of each event
# is named through `party.organization_info`, as the caller.
EVENTS = """
with page as (
    select e.id, e.type, e.at, e.collected_at, e.org_id, e.ci_id, e.class_code, e.subject_name, e.changed, e.origin,
           e.actor, e.change_set_id, e.data
    from notify.event e
    where (%(types)s::text[] is null or e.type = any (%(types)s::text[]))
      and (%(org)s::uuid is null or e.org_id = %(org)s::uuid)
      and (%(ci)s::uuid is null or e.ci_id = %(ci)s::uuid)
    order by e.id desc
    limit %(limit)s::int + 1 offset %(offset)s::int),
shown as (
    select p.* from page p order by p.id desc limit %(limit)s::int)
select jsonb_build_object(
    'limit', %(limit)s::int, 'offset', %(offset)s::int,
    'more', (select count(*) from page) > %(limit)s::int,
    'items', coalesce((
        select jsonb_agg(jsonb_build_object(
            'id', s.id, 'type', s.type, 'at', s.at, 'collected_at', s.collected_at,
            'organization', jsonb_build_object('id', s.org_id, 'name', o.name),
            'item', case when s.ci_id is not null then jsonb_build_object(
                         'id', s.ci_id, 'name', s.subject_name, 'class', s.class_code) end,
            'changed', to_jsonb(s.changed), 'origin', s.origin, 'actor', s.actor, 'change_set_id', s.change_set_id,
            'data', s.data) order by s.id desc)
        from shown s
        left join party.organization_info o on o.id = s.org_id), '[]'::jsonb))
"""

# One pass of the collector (job notify.pump): `{changes, kept, events, by_type}`.
COLLECT = "select notify.collect(%(limit)s::int)"

# The job notify.cleanup: `{deleted}`.
CLEANUP = "select notify.cleanup()"
