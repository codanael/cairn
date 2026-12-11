"""Job kind of the reporting module (ADR 0058): `reporting.quality_run` runs the data quality rules.

The worker connects as the Cairn database user, the owner of the tables, and opens no caller (no
`rights.set_caller`): row level security does not apply to the owner, so a rule sees the whole CMDB and a finding is
true for every organization. No SECURITY DEFINER function is involved. Each finding and each daily count carries the
organization of its item; the policies filter them when people read them.

The handler loops over the rules, never over items: each rule that is on is one call of
`reporting.quality_run_rule` (one set-based statement), in its own transaction with a time limit. A rule that fails
is marked broken by the database; a rule stopped by the time limit is marked broken here. The other rules go on. The
job is safe to run twice: a finding that stays is not written again. Only counts are logged. The result of the job
(`GET /jobs`, which every role reads) holds the counts of rules only: the counts of items cover every organization,
so they go to the log only.
"""

from collections.abc import Mapping

import psycopg
from pydantic import BaseModel

from cairn.jobs.api import JobContext, Payload, Result, register
from cairn.reporting import store

RULE_TIME_LIMIT_MS = 60_000
_TOO_SLOW = "the rule took longer than 60 seconds: narrow its scope (a class, a condition)"


class _Started(BaseModel):
    run_id: int
    rules: list[int]


class _RuleResult(BaseModel):
    broken: bool = False
    errors: int = 0
    added: int = 0
    fixed: int = 0


@register("reporting.quality_run")
async def quality_run(ctx: JobContext, payload: Payload) -> Result:
    """Run every rule that is on; return the run and its counts of rules (no count of items: see the module)."""
    started = _Started.model_validate(await ctx.fetch("quality start", store.QUALITY_START, {"job": ctx.job_id}))
    totals = {"rules": len(started.rules), "broken": 0, "errors": 0, "added": 0, "fixed": 0}
    for rule in started.rules:
        params: Mapping[str, object] = {"run": started.run_id, "rule": rule}
        try:
            async with ctx.transaction(
                "quality time limit", store.QUALITY_TIME_LIMIT, {"ms": str(RULE_TIME_LIMIT_MS)}
            ) as tx:
                row = await tx.fetch("quality run rule", store.QUALITY_RUN_RULE, params)
        except psycopg.errors.QueryCanceled:
            await ctx.fetch("quality rule failed", store.QUALITY_RULE_FAILED, {"rule": rule, "message": _TOO_SLOW})
            totals["broken"] += 1
            continue
        if row is None:  # turned off or deleted since the start
            continue
        result = _RuleResult.model_validate(row)
        totals["broken"] += result.broken
        totals["errors"] += result.errors
        totals["added"] += result.added
        totals["fixed"] += result.fixed
    await ctx.fetch("quality finish", store.QUALITY_FINISH, {"run": started.run_id})
    ctx.log.info(
        "quality run done", extra={"quality_run_id": started.run_id, **{f"quality_{k}": v for k, v in totals.items()}}
    )
    return {"run_id": started.run_id, "rules": totals["rules"], "broken": totals["broken"]}
