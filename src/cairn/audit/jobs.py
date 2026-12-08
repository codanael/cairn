"""Job kinds of the audit module: `audit.cleanup_api_log` (schedule `cleanup_api_log`, migration 0012)."""

from cairn.audit import store
from cairn.jobs.api import JobContext, Payload, Result, register

DEFAULT_DAYS = 365


@register("audit.cleanup_api_log")
async def cleanup_api_log(ctx: JobContext, payload: Payload) -> Result:
    """Delete the entries of the log of API calls older than `days` (payload, default 365)."""
    days = payload.get("days", DEFAULT_DAYS)
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 36500:
        raise ValueError("`days` must be a whole number from 1 to 36500")
    row = await ctx.fetch("cleanup api log", store.CLEANUP_CALLS, {"days": days})
    if not isinstance(row, dict):
        raise TypeError("expected a JSON object")
    return row
