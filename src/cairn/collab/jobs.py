"""Job kind of the collab module: `collab.purge` (schedule `collab_purge`, migration 0080, ADR 0068).

Every day, the bytes of the files removed more than `days` days ago (payload, default 30) are deleted; the row of each
file stays, as history. The worker runs as the owner of the tables, so row level security does not apply: the job
sees the files of every organization. Its result is a count only.
"""

from cairn.collab import store
from cairn.jobs.api import JobContext, Payload, Result, register

DEFAULT_DAYS = 30


@register("collab.purge")
async def purge(ctx: JobContext, payload: Payload) -> Result:
    """Delete the bytes of the files removed more than `days` days ago."""
    days = payload.get("days", DEFAULT_DAYS)
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 36500:
        raise ValueError("`days` must be a whole number from 1 to 36500")
    row = await ctx.fetch("collab purge", store.PURGE, {"days": days})
    if not isinstance(row, dict):
        raise TypeError("expected a JSON object")
    ctx.log.info("collab purge done", extra={"collab_purged": row.get("purged")})
    return row
