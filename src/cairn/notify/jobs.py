"""Job kinds of the notify module (migration 0082, ADR 0070): `notify.pump`, `notify.cleanup` and `notify.date_alerts`.

`notify.pump` (schedule `notify_pump`, every minute) makes passes of the collector: each pass takes up to `batch`
pending change sets (payload, default 100), builds their events from history and inserts them, in one transaction
(`notify.collect`). A run goes on while a pass took a full batch, for at most `seconds` (payload, default 50), and
never waits: a worker runs one job at a time, so a run that sleeps would hold back every other job. The events of a
pass are matched with the triggers in the same transaction (deliveries, migration 0083). Then the run sends the
deliveries that are due (`cairn.notify.send`), in passes of at most 20, while a pass took a full batch and time is
left. The send passes keep to the same deadline: a pass takes only the calls that fit before it, and gives back what
it did not call, so a run never outlives the 5 minutes lease of a delivery (no double send). Two runs at once are
safe: a change set and a delivery are taken once (`skip locked`). Webhooks go out only when the
worker has its settings and the deployer allowed a host (`CAIRN_WEBHOOK_ALLOWED_HOSTS`, ADR 0071). Then the mails
(`cairn.notify.mail`, ADR 0074) the same way, when the deployer set an SMTP host (`CAIRN_SMTP_HOST`); with none, a
pass queues no email.

`notify.cleanup` (schedule `notify_cleanup`, daily) deletes the events older than the setting `event_days`, the
deliveries sent or failed more than `delivery_days` ago, and the notifications read more than `notification_days` ago
(migration 0085).

The worker runs as the owner of the tables, so row level security does not apply: the jobs see every organization.
Their results are counts only. Metrics: `cairn.events.collected` (by type), `cairn.notifications.created` (by kind)
and `cairn.notify.pass.duration`. The notifications in Cairn of a trigger with the action `notify` are made in the
same transaction as its events (migration 0085), and so are the lines of the mentions of notes (migration 0087,
ADR 0075), which need no trigger.

`notify.date_alerts` (schedule `date_alerts`, every night, migration 0088, ADR 0076) runs each alert before a date that
is on: one call of `notify.date_alert_run` (one set-based statement) in its own transaction with a time limit, as the
data quality rules run. An alert records the items whose date is within a threshold and emits one pending event
`date.approaching` per item; the next pass of the pump takes the pending events (also those of
`cairn.notify.api.emit`), matches them with the triggers and writes the lines of the alerts. The night is the date in
UTC of the clock given to `run_date_alerts`, so a test gives its own clock. An alert whose scope no longer fits the
model is marked "needs a fix" by the database and skipped; one stopped by the time limit is marked here. The result
holds counts of alerts only (every role reads job results; counts of items cover every organization).
"""

import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

import psycopg
from pydantic import BaseModel, TypeAdapter

from cairn import net
from cairn.jobs.api import JobContext, Payload, Result, register
from cairn.notify import mail, send, store

DEFAULT_BATCH = 100
DEFAULT_SECONDS = 50
SEND_BATCH = 20
EMITTED_BATCH = 10_000  # the pending events a pass takes at most (notify.collect, migration 0088)
ALERT_TIME_LIMIT_MS = 60_000
_TOO_SLOW = "the alert took longer than 60 seconds: narrow its scope (a class, a condition)"
_IDS = TypeAdapter(list[uuid.UUID])


def _now() -> datetime:
    return datetime.now(UTC)


class Pass(BaseModel):
    """The result of one pass of the collector."""

    changes: int
    kept: int
    events: int
    by_type: dict[str, int]
    deliveries: int = 0
    notifications: int = 0
    mentions: int = 0
    emails: int = 0
    emitted: int = 0
    date_alerts: int = 0


def _whole(payload: Payload, key: str, default: int, low: int, high: int) -> int:
    value = payload.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f"`{key}` must be a whole number from {low} to {high}")
    return value


async def collect_pass(ctx: JobContext, batch: int = DEFAULT_BATCH) -> Pass:
    """One pass: take up to `batch` pending change sets and insert their events (one statement, one transaction). With
    the email channel on (an SMTP host in the settings), the lines of the pass get their emails in it too."""
    start = time.perf_counter()
    email = ctx.settings is not None and ctx.settings.email_on
    with ctx.tracer("cairn.notify").start_as_current_span("notify pass") as span:
        row = await ctx.fetch("notify collect", store.COLLECT, {"limit": batch, "email": email})
        done = Pass.model_validate(row)
        span.set_attribute("cairn.notify.changes", done.changes)
        span.set_attribute("cairn.notify.events", done.events)
    meter = ctx.meter("cairn.notify")
    meter.create_histogram(
        "cairn.notify.pass.duration", unit="s", description="Duration of one pass of the notify pump"
    ).record(time.perf_counter() - start)
    collected = meter.create_counter("cairn.events.collected", unit="{event}", description="Events made, by type")
    for kind, count in done.by_type.items():
        collected.add(count, {"cairn.event.type": kind})
    if done.notifications or done.mentions or done.date_alerts:
        made = meter.create_counter(
            "cairn.notifications.created", unit="{notification}", description="Notifications in Cairn made, by kind"
        )
        if done.notifications:
            made.add(done.notifications, {"cairn.notification.kind": "trigger"})
        if done.mentions:
            made.add(done.mentions, {"cairn.notification.kind": "mention"})
        if done.date_alerts:
            made.add(done.date_alerts, {"cairn.notification.kind": "date_alert"})
    return done


@register("notify.pump")
async def pump(ctx: JobContext, payload: Payload) -> Result:
    """Passes of the collector while there is work, for at most `seconds`."""
    batch = _whole(payload, "batch", DEFAULT_BATCH, 1, 1000)
    seconds = _whole(payload, "seconds", DEFAULT_SECONDS, 1, 55)
    deadline = time.monotonic() + seconds
    passes = changes = events = 0
    while True:
        done = await collect_pass(ctx, batch)
        passes += 1
        changes += done.changes
        events += done.events
        if (done.changes < batch and done.emitted < EMITTED_BATCH) or time.monotonic() >= deadline:
            break
    guard = ctx.settings.outbound_guard if ctx.settings is not None else net.Guard()
    public_url = ctx.settings.public_url if ctx.settings is not None else None
    sent = send.Sent()
    while True:
        one = await send.send_pass(ctx, guard, _now, public_url, SEND_BATCH, deadline=deadline)
        sent.taken += one.taken
        sent.sent += one.sent
        sent.retry += one.retry + one.refused
        sent.failed += one.failed
        if not one.full or one.released or time.monotonic() >= deadline:
            break
    smtp = mail.Smtp.of(ctx.settings)
    mailed = mail.Mailed()
    while smtp is not None:
        got = await mail.send_pass(ctx, smtp, _now, public_url, SEND_BATCH, deadline=deadline)
        mailed.sent += got.sent
        mailed.retry += got.retry
        mailed.failed += got.failed
        if not got.full or got.released or time.monotonic() >= deadline:
            break
    ctx.log.info(
        "notify pump done",
        extra={
            "notify_passes": passes,
            "notify_changes": changes,
            "notify_events": events,
            "notify_sent": sent.sent,
            "notify_retry": sent.retry,
            "notify_failed": sent.failed,
            "notify_emails_sent": mailed.sent,
            "notify_emails_retry": mailed.retry,
            "notify_emails_failed": mailed.failed,
        },
    )
    result: dict[str, object] = {
        "passes": passes,
        "changes": changes,
        "events": events,
        "sent": sent.sent,
        "retry": sent.retry,
        "failed": sent.failed,
    }
    if smtp is not None:  # the email channel is on: its counts too
        result |= {"emails_sent": mailed.sent, "emails_retry": mailed.retry, "emails_failed": mailed.failed}
    return result


@register("notify.cleanup")
async def cleanup(ctx: JobContext, payload: Payload) -> Result:
    """Delete the events older than `event_days`, the deliveries finished `delivery_days` ago and the notifications read
    `notification_days` ago (settings of the module)."""
    row = await ctx.fetch("notify cleanup", store.CLEANUP)
    done = await ctx.fetch("notify cleanup deliveries", store.CLEANUP_DELIVERIES)
    read = await ctx.fetch("notify cleanup notifications", store.CLEANUP_NOTIFICATIONS)
    if not isinstance(row, dict) or not isinstance(done, dict) or not isinstance(read, dict):
        raise TypeError("expected a JSON object")
    ctx.log.info(
        "notify cleanup done",
        extra={
            "notify_deleted": row.get("deleted"),
            "notify_deliveries_deleted": done.get("deleted"),
            "notify_notifications_deleted": read.get("deleted"),
        },
    )
    return {
        "deleted": row.get("deleted"),
        "deliveries_deleted": done.get("deleted"),
        "notifications_deleted": read.get("deleted"),
    }


class _AlertRun(BaseModel):
    needs_fix: bool = False
    skipped: bool = False  # another run of the alert holds its lock: that run tells what is due
    items: int = 0


async def run_date_alerts(ctx: JobContext, now: Callable[[], datetime] = _now) -> Result:
    """Run every alert before a date that is on, for the night of `now()` (its date in UTC): one statement per alert.
    Returns the counts of alerts: run, needing a fix, and skipped (another run holds the lock of the alert)."""
    day = now().astimezone(UTC).date()
    ids = _IDS.validate_python(await ctx.fetch("date alerts on", store.DATE_ALERTS_ON))
    alerts = broken = items = skipped = 0
    for alert in ids:
        try:
            async with ctx.transaction(
                "date alert time limit", store.DATE_ALERT_TIME_LIMIT, {"ms": str(ALERT_TIME_LIMIT_MS)}
            ) as tx:
                row = await tx.fetch("date alert run", store.DATE_ALERT_RUN, {"alert": alert, "day": day})
        except psycopg.errors.QueryCanceled:
            await ctx.fetch("date alert failed", store.DATE_ALERT_FAILED, {"alert": alert, "message": _TOO_SLOW})
            alerts += 1
            broken += 1
            continue
        if row is None:  # turned off or deleted since the start
            continue
        done = _AlertRun.model_validate(row)
        if done.skipped:
            skipped += 1
            continue
        alerts += 1
        broken += done.needs_fix
        items += done.items
    ctx.log.info(
        "date alerts done",
        extra={
            "notify_alerts": alerts,
            "notify_alerts_broken": broken,
            "notify_alert_items": items,
            "notify_alerts_skipped": skipped,
        },
    )
    return {"day": day.isoformat(), "alerts": alerts, "needs_fix": broken, "skipped": skipped}


@register("notify.date_alerts")
async def date_alerts(ctx: JobContext, payload: Payload) -> Result:
    """The nightly run of the alerts before a date."""
    return await run_date_alerts(ctx)
