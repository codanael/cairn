"""SQL access of the notify module (schema `notify`, migration 0082): one named statement per operation.

The reads run as the caller, inside the session of `cairn.cmdb.api.session`, so the policy of `notify.event` applies.
The statements of the jobs run in the worker, as the owner of the tables.
"""

# `{limit, offset, more, items}`: a page of the events the caller reads, newest first (the id gives the order). One
# row more than the page tells whether an older page exists: no count of every event. The organization of each event
# is named through `party.organization_info`, as the caller. The ids of the people a note mentions (`data.mentions`
# of note.added, migration 0087) are for the pump only: the answer leaves them out (ADR 0075). The id and the code of
# an alert before a date are for administrators: the others do not get them (ADR 0076).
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
            'data', case when notify.may_manage() then s.data - 'mentions'
                         else s.data - 'mentions' - 'alert_id' - 'alert' end) order by s.id desc)
        from shown s
        left join party.organization_info o on o.id = s.org_id), '[]'::jsonb))
"""

# One pass of the collector (job notify.pump): `{changes, kept, events, by_type}`, and when it kept change sets or
# made events `{deliveries, notifications, mentions, emails}` too. `email`: the email channel is on (migration 0086),
# so the lines of the pass get their emails.
COLLECT = "select notify.collect(%(limit)s::int, %(email)s::boolean)"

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

# --- Notifications in Cairn (migration 0085, ADR 0073) ---------------------------------------------------------------
# As the caller. Each statement keeps the caller's own lines (`rights.caller_parties()`: their person, set for every
# signed-in caller by rights.set_caller), also for a caller who keeps the owner role (read isolation off, an
# administrator); for cairn_scoped the policy of notify.notification also keeps the organizations they read now. With
# sign-in off there is no person: no line.

# The job notify.cleanup, after CLEANUP_DELIVERIES: the lines read long ago. `{deleted}`.
CLEANUP_NOTIFICATIONS = "select notify.cleanup_notifications()"

# `{limit, offset, more, unread, items}`: a page of the caller's lines, newest first (one row more than the page says
# whether an older page exists), and the count of their unread lines.
NOTIFICATIONS = """
with mine as (
    select n.id, n.kind, n.org_id, n.ci_id, n.change_set_id, n.item_count, n.params, n.created_at, n.read_at
    from notify.notification n
    where n.person_id = any (rights.caller_parties())),
page as (
    select m.* from mine m
    where not %(unread)s::boolean or m.read_at is null
    order by m.id desc
    limit %(limit)s::int + 1 offset %(offset)s::int),
shown as (
    select p.* from page p order by p.id desc limit %(limit)s::int)
select jsonb_build_object(
    'limit', %(limit)s::int, 'offset', %(offset)s::int,
    'more', (select count(*) from page) > %(limit)s::int,
    'unread', (select count(*) from mine m where m.read_at is null),
    'items', coalesce((
        select jsonb_agg(jsonb_build_object(
            'id', s.id, 'kind', s.kind, 'created_at', s.created_at, 'read_at', s.read_at,
            'organization', jsonb_build_object('id', s.org_id, 'name', o.name),
            'ci_id', s.ci_id, 'item_count', s.item_count, 'change_set_id', s.change_set_id,
            'params', s.params) order by s.id desc)
        from shown s
        left join party.organization_info o on o.id = s.org_id), '[]'::jsonb))
"""

# `{person, unread}`: is the caller a person of Cairn, and how many of their lines are unread.
UNREAD_COUNT = """
select jsonb_build_object(
    'person', cardinality(rights.caller_parties()) > 0,
    'unread', (select count(*) from notify.notification n
               where n.person_id = any (rights.caller_parties()) and n.read_at is null))
"""

# `{marked, unread}`: mark the caller's lines `ids` read (or all of them with `all`), and the count left unread. The
# count is read in the snapshot of the statement, before the update: the lines just marked are taken off.
MARK_READ = """
with done as (
    update notify.notification n set read_at = now()
    where n.person_id = any (rights.caller_parties()) and n.read_at is null
      and (%(all)s::boolean or n.id = any (%(ids)s::bigint[]))
    returning 1)
select jsonb_build_object(
    'marked', (select count(*) from done),
    'unread', (select count(*) from notify.notification n
               where n.person_id = any (rights.caller_parties()) and n.read_at is null) - (select count(*) from done))
"""

# --- Email (migration 0086, ADR 0074) ---------------------------------------------------------------------------------

# The sender of the job notify.pump (as the owner): the emails due, each with the address of its person read now, its
# language and its lines; then the outcome of one. The time is given by the caller.
TAKE_EMAILS = "select notify.take_emails(%(now)s::timestamptz, %(limit)s::int, %(lease)s::int)"
RECORD_EMAIL = "select notify.record_email(%(id)s::bigint, %(now)s::timestamptz, %(code)s::int, %(error)s::text)"

# As the caller: `{person, address, email_mentions, email_my_items, email_alerts, language}`, the settings of the
# caller's own person (the defaults when they saved none). `address`: Cairn has an email address for them (the
# address itself is never given).
MY_SETTINGS = """
with me as (select notify.caller_person() as id)
select jsonb_build_object(
    'person', me.id is not null,
    'address', me.id is not null and party.person_email(me.id) is not null,
    'email_mentions', s.email_mentions, 'email_my_items', s.email_my_items, 'email_alerts', s.email_alerts,
    'language', s.language)
from me cross join lateral notify.settings_of(me.id) s
"""

# As the caller: save the settings of the caller's own person (all four), the same answer as MY_SETTINGS; null for a
# caller with no person. The policy of notify.person_setting keeps the caller to their own row.
SAVE_MY_SETTINGS = """
with me as (select notify.caller_person() as id),
saved as (
    insert into notify.person_setting (person_id, email_mentions, email_my_items, email_alerts, language, updated_at)
    select me.id, %(mentions)s::boolean, %(my_items)s::boolean, %(alerts)s::boolean, %(language)s::text, now()
    from me where me.id is not null
    on conflict (person_id) do update
    set email_mentions = excluded.email_mentions, email_my_items = excluded.email_my_items,
        email_alerts = excluded.email_alerts, language = excluded.language, updated_at = excluded.updated_at
    returning *)
select jsonb_build_object(
    'person', true,
    'address', party.person_email(s.person_id) is not null,
    'email_mentions', s.email_mentions, 'email_my_items', s.email_my_items, 'email_alerts', s.email_alerts,
    'language', s.language)
from saved s
"""

# As the caller (an administrator): queue a test mail to their own person. `{id, state, created_at}`, or
# `{no_person}` / `{no_address}`.
QUEUE_TEST_EMAIL = "select notify.queue_test_email()"

# --- Alerts before a date (migration 0088, ADR 0076) ------------------------------------------------------------------
# As the caller: administrators only, through the policies of notify.date_alert and notify.date_alert_sent.

DATE_ALERTS = "select notify.date_alerts_json()"
DATE_ALERT = "select notify.date_alert_by_code_json(%(code)s)"
ADD_DATE_ALERT = "select notify.add_date_alert(%(body)s::jsonb)"
UPDATE_DATE_ALERT = "select notify.update_date_alert(%(code)s, %(changes)s::jsonb, %(row_version)s::int)"
DELETE_DATE_ALERT = "select notify.delete_date_alert(%(code)s)"
# `{items, thresholds}`: how many items the alert would fire for on that night, among the items the caller reads. No
# write.
PREVIEW_DATE_ALERT = "select notify.date_alert_preview(%(body)s::jsonb, %(day)s::date)"

# The job notify.date_alerts (as the owner of the tables): the alerts that are on, then each alert in its own
# transaction (its time limit, then one statement), and an alert that the time limit stopped.
DATE_ALERTS_ON = "select notify.date_alerts_on()"
DATE_ALERT_TIME_LIMIT = "select set_config('statement_timeout', %(ms)s, true)"
DATE_ALERT_RUN = "select notify.date_alert_run(%(alert)s::uuid, %(day)s::date)"
DATE_ALERT_FAILED = "select notify.date_alert_failed(%(alert)s::uuid, %(message)s)"

# `cairn.notify.api.emit`: events of a module that works without a change set. The number inserted.
EMIT = "select notify.emit(%(events)s::jsonb)"
