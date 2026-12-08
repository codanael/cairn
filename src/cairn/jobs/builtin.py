"""Built-in job kinds: `noop` (does nothing, to test a worker) and `cleanup_old_jobs`."""

from cairn.jobs import store
from cairn.jobs.registry import REGISTRY, JobContext, Payload, Result

DEFAULT_DAYS = 30


@REGISTRY.register("noop")
async def noop(ctx: JobContext, payload: Payload) -> Result:
    """Does nothing and ends well."""
    return {}


@REGISTRY.register("cleanup_old_jobs")
async def cleanup_old_jobs(ctx: JobContext, payload: Payload) -> Result:
    """Delete finished jobs older than `days` (payload, default 30). Failed jobs stay."""
    days = payload.get("days", DEFAULT_DAYS)
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650:
        raise ValueError("`days` must be a whole number from 1 to 3650")
    row = await ctx.fetch("cleanup old jobs", store.CLEANUP_OLD_JOBS, {"days": days})
    if not isinstance(row, dict):
        raise TypeError("expected a JSON object")
    return row
