"""Job kinds of the recon module (ADR 0029): `recon.run` maps, matches and plans a loaded run; `recon.cleanup_items`
deletes the work rows of old runs.

`recon.run` runs three steps, each one SQL function call in its own transaction, opened with the run's roles and
subject (`rights.set_caller`), as a request of the source would be: the source only matches the items it may read, and
the plan checks its class rights and write scope. Every step is safe to run again, so a retry starts over from the
state of the run. The run stops at `planned`: nothing is written to items. The job result holds the run id, the state
and counts only (jobs are readable by every role, ADR 0017).
"""

import psycopg
from pydantic import BaseModel

from cairn.jobs.api import JobContext, Payload, Result, register
from cairn.recon import store

# Errors of the rules (CMD01), of rights (CMD03) and of row level security: a retry gives the same answer, so the run
# fails with the message instead. Other errors (the database is away) fail the job, which is tried again.
_FINAL = {"CMD01", "CMD03", "42501"}
_DEFAULT_DAYS = 30


class _Identity(BaseModel):
    state: str
    roles: list[str]
    subject: str | None


def _run_id(payload: Payload) -> int:
    run_id = payload.get("run_id")
    if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id < 1:
        raise ValueError("`run_id` must be the id of a run")
    return run_id


def _state(row: object) -> str:
    if not isinstance(row, dict) or not isinstance(row.get("state"), str):
        raise TypeError("expected the state of the run")
    return str(row["state"])


@register("recon.run")
async def run_sync(ctx: JobContext, payload: Payload) -> Result:
    """Map, match and plan the run `run_id` (payload) as its source; stop at `planned`."""
    run_id = _run_id(payload)
    row = await ctx.fetch("recon run identity", store.RUN_IDENTITY, {"run": run_id})
    if row is None:
        return {"run_id": run_id, "state": "unknown"}
    who = _Identity.model_validate(row)
    if who.state not in ("loaded", "matching"):
        return {"run_id": run_id, "state": who.state}
    caller = {"roles": who.roles, "subject": who.subject}
    result: object = None
    try:
        for name, sql in (
            ("recon prepare", store.PREPARE_RUN),
            ("recon match", store.MATCH_RUN),
            ("recon plan", store.PLAN_RUN),
        ):
            async with ctx.transaction("set_caller", store.SET_CALLER, caller) as tx:
                result = await tx.fetch(name, sql, {"run": run_id})
            state = _state(result)
            if state not in ("matching", "planned"):
                return {"run_id": run_id, "state": state}
    except psycopg.Error as exc:
        if exc.sqlstate not in _FINAL:
            raise
        # Our own messages: they name no item and no organization. Only the code is logged.
        message = exc.diag.message_primary or "the run failed"
        ctx.log.warning("sync run failed", extra={"job_id": ctx.job_id, "error_type": exc.sqlstate})
        failed = await ctx.fetch("recon fail run", store.FAIL_RUN, {"run": run_id, "message": message})
        return {"run_id": run_id, "state": str(failed or "failed")}
    counts = result.get("counts") if isinstance(result, dict) else None
    numbers = {k: v for k, v in counts.items() if isinstance(v, int)} if isinstance(counts, dict) else {}
    return {"run_id": run_id, "state": "planned", "counts": numbers}


@register("recon.cleanup_items")
async def cleanup_items(ctx: JobContext, payload: Payload) -> Result:
    """Delete the work rows (`recon.run_item`) of runs that ended more than `days` (payload, default 30) days ago."""
    days = payload.get("days", _DEFAULT_DAYS)
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650:
        raise ValueError("`days` must be a whole number from 1 to 3650")
    deleted = await ctx.fetch("recon cleanup run items", store.CLEANUP_RUN_ITEMS, {"days": days})
    return {"deleted": int(deleted) if isinstance(deleted, int) else 0}
