"""Job kinds of the notify module (migration 0082, ADR 0070): `notify.pump` and `notify.cleanup`.

`notify.pump` (schedule `notify_pump`, every minute) makes passes of the collector: each pass takes up to `batch`
pending change sets (payload, default 100), builds their events from history and inserts them, in one transaction
(`notify.collect`). A run goes on while a pass took a full batch, for at most `seconds` (payload, default 50), and
never waits: a worker runs one job at a time, so a run that sleeps would hold back every other job. Step 5 adds the
sending of deliveries to the same pass. Two runs at once are safe: a change set is taken once (`skip locked`).

`notify.cleanup` (schedule `notify_cleanup`, daily) deletes the events older than the setting `event_days`.

The worker runs as the owner of the tables, so row level security does not apply: the jobs see every organization.
Their results are counts only. Metrics: `cairn.events.collected` (by type) and `cairn.notify.pass.duration`.
"""

import time

from pydantic import BaseModel

from cairn.jobs.api import JobContext, Payload, Result, register
from cairn.notify import store

DEFAULT_BATCH = 100
DEFAULT_SECONDS = 50


class Pass(BaseModel):
    """The result of one pass of the collector."""

    changes: int
    kept: int
    events: int
    by_type: dict[str, int]


def _whole(payload: Payload, key: str, default: int, low: int, high: int) -> int:
    value = payload.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f"`{key}` must be a whole number from {low} to {high}")
    return value


async def collect_pass(ctx: JobContext, batch: int = DEFAULT_BATCH) -> Pass:
    """One pass: take up to `batch` pending change sets and insert their events (one statement, one transaction)."""
    start = time.perf_counter()
    with ctx.tracer("cairn.notify").start_as_current_span("notify pass") as span:
        row = await ctx.fetch("notify collect", store.COLLECT, {"limit": batch})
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
    ctx.log.info(
        "notify pump done", extra={"notify_passes": passes, "notify_changes": changes, "notify_events": events}
    )
    return {"passes": passes, "changes": changes, "events": events}


@register("notify.cleanup")
async def cleanup(ctx: JobContext, payload: Payload) -> Result:
    """Delete the events older than the setting `event_days`."""
    row = await ctx.fetch("notify cleanup", store.CLEANUP)
    if not isinstance(row, dict):
        raise TypeError("expected a JSON object")
    ctx.log.info("notify cleanup done", extra={"notify_deleted": row.get("deleted")})
    return row
