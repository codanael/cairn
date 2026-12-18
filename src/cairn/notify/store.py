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

# The job notify.cleanup, after CLEANUP: the deliveries sent or failed long ago (migration 0083). `{deleted}`.
CLEANUP_DELIVERIES = "select notify.cleanup_deliveries()"

# --- Webhooks and their deliveries (migration 0083, ADR 0071) --------------------------------------------------------
# As the caller: administrators only, through the policies of notify.webhook, notify.trigger and notify.delivery.

WEBHOOKS = "select notify.webhooks_json()"
WEBHOOK = "select notify.webhook_by_code_json(%(code)s)"
ADD_WEBHOOK = "select notify.add_webhook(%(body)s::jsonb)"
UPDATE_WEBHOOK = "select notify.update_webhook(%(code)s, %(changes)s::jsonb, %(row_version)s::int)"
DELETE_WEBHOOK = "select notify.delete_webhook(%(code)s)"
QUEUE_TEST = "select notify.queue_test(%(code)s)"
DELIVERIES = "select notify.deliveries_json(%(code)s, %(state)s::text, %(limit)s::int, %(offset)s::int)"
RETRY_DELIVERY = "select notify.retry_delivery(%(code)s, %(id)s::bigint)"

TRIGGERS = "select notify.triggers_json()"
TRIGGER = "select notify.trigger_by_code_json(%(code)s)"
ADD_TRIGGER = "select notify.add_trigger(%(body)s::jsonb)"
UPDATE_TRIGGER = "select notify.update_trigger(%(code)s, %(changes)s::jsonb, %(row_version)s::int)"
DELETE_TRIGGER = "select notify.delete_trigger(%(code)s)"

# The sender of the job notify.pump (as the owner of the tables). The time is given by the caller.
TAKE_DELIVERIES = (
    "select notify.take_deliveries(%(now)s::timestamptz, %(limit)s::int, %(lease)s::int, %(public)s::text)"
)
RECORD_DELIVERY = (
    "select notify.record_delivery(%(id)s::bigint, %(now)s::timestamptz, %(status)s::int, %(error)s::text)"
)
RELEASE_DELIVERIES = "select notify.release_deliveries(%(ids)s::bigint[], %(now)s::timestamptz)"
