"""Job kinds of the notify module (migration 0082, ADR 0070): `notify.pump` and `notify.cleanup`.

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
"""

import time
from datetime import UTC, datetime

from pydantic import BaseModel

from cairn import net
from cairn.jobs.api import JobContext, Payload, Result, register
from cairn.notify import mail, send, store

DEFAULT_BATCH = 100
DEFAULT_SECONDS = 50
SEND_BATCH = 20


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
    if done.notifications or done.mentions:
        made = meter.create_counter(
            "cairn.notifications.created", unit="{notification}", description="Notifications in Cairn made, by kind"
        )
        if done.notifications:
            made.add(done.notifications, {"cairn.notification.kind": "trigger"})
        if done.mentions:
            made.add(done.mentions, {"cairn.notification.kind": "mention"})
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
        if done.changes < batch or time.monotonic() >= deadline:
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
