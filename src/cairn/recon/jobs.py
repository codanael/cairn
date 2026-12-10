"""Job kinds of the recon module (ADR 0029, ADR 0031, ADR 0032): `recon.run` maps, matches, plans and applies a
loaded run; `recon.cleanup_items` deletes the work rows of old runs; `recon.check_silent` notes the sources with no
successful run for a while (it retires nothing).

`recon.run` runs its steps as SQL function calls, each in its own transaction, opened with the run's roles and subject
as a request of the source would be (`rights.set_caller`, or `cmdb.begin_change` with the origin `sync` for the batches
that write): the source only matches the items it may read, and every write goes through the class rights, the write
scope and the triggers of an API write.

1. `prepare_run`, then `match_run`, `match_deleted`, `plan_run` and `start_apply` in one transaction that holds the
   apply lock (every batch takes it too, so the match sees every item another run wrote). `start_apply` also plans the
   missing records and checks the safety stop. A run waits at `planned` for a person (the safety stop: mode `review`,
   the first run of its source, too many missing records, ...): `approve_run` adds the job again. While another run
   is applying, the job is added again for later, before it matches (or, when that run started in between, its plan
   is rolled back); an applying run whose job gave up gets its job again then.
2. `apply_batch` for each batch, in order, from the last one applied: a job that was stopped goes on from there. A
   batch that a trigger refuses (rights, rules, uniqueness) is applied again record by record: a refused record keeps
   the message, the others are applied. The kinds of batches, in order: write, claims, links, missing, seen.
3. `finish_apply`: the run is `done`, with its counts.

A run of a file (migration 0038) also matches by class and name (`match_file`, after the match). An `atomic` run (all
or nothing) applies every batch and finishes in one transaction (`apply_atomic`): any refusal rolls everything back and
the run fails. A run of the import by hand writes with change sets of origin `csv`, with the person who sent the file
as the actor.

Every step is safe to run again. The job result holds the run id, the state and counts only (jobs are readable by every
role, ADR 0017).
"""

from collections.abc import Mapping

import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from cairn.jobs.api import JobContext, Payload, Result, register
from cairn.recon import store

# Errors a batch may hit because of one record (rules CMD01, rights CMD03, uniqueness CMD05, row level security,
# constraints, values): the batch is applied again record by record. Outside that, a retry gives the same answer, so
# the run fails with the message instead. Other errors (the database is away) fail the job, which is tried again.
_RECORD = {"CMD01", "CMD03", "CMD05", "42501"}
_RECORD_CLASSES = ("22", "23")
_DEFAULT_DAYS = 30
_BATCH_SIZE = 1000
_WAIT_SECONDS = 30


class _Identity(BaseModel):
    state: str
    roles: list[str]
    subject: str | None


class _ApplyInfo(BaseModel):
    state: str
    roles: list[str]
    subject: str | None
    source: str
    uid: str
    applied_batch: int
    batches: dict[str, int]
    opened_by_change_set: bool = False
    atomic: bool = False
    by_hand: bool = False
    started_by: str = ""


# The kinds of batches of a run, in the order they are applied (recon.batch_kind, migration 0037).
_KINDS = ("write", "claims", "links", "missing", "seen")


def _run_id(payload: Payload) -> int:
    run_id = payload.get("run_id")
    if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id < 1:
        raise ValueError("`run_id` must be the id of a run")
    return run_id


def _batch_size(payload: Payload) -> int:
    size = payload.get("batch_size", _BATCH_SIZE)
    if not isinstance(size, int) or isinstance(size, bool) or not 1 <= size <= 10_000:
        raise ValueError("`batch_size` must be a whole number from 1 to 10000")
    return size


def _state(row: object) -> str:
    if not isinstance(row, dict) or not isinstance(row.get("state"), str):
        raise TypeError("expected the state of the run")
    return str(row["state"])


def _record_error(exc: psycopg.Error) -> bool:
    code = exc.sqlstate or ""
    return code in _RECORD or code.startswith(_RECORD_CLASSES)


def _numbers(row: object) -> dict[str, int]:
    counts = row.get("counts") if isinstance(row, dict) else None
    if not isinstance(counts, dict):
        return {}
    return {k: v for k, v in counts.items() if isinstance(v, int) and not isinstance(v, bool)}


async def _fail(ctx: JobContext, run_id: int, exc: psycopg.Error) -> Result:
    # Our own messages and those of the triggers: they name no item and no organization. Only the code is logged.
    message = exc.diag.message_primary or "the run failed"
    ctx.log.warning("sync run failed", extra={"job_id": ctx.job_id, "error_type": exc.sqlstate})
    failed = await ctx.fetch("recon fail run", store.FAIL_RUN, {"run": run_id, "message": message})
    return {"run_id": run_id, "state": str(failed or "failed")}


async def _wait(ctx: JobContext, payload: Payload) -> str:
    """Another run is applying (one at a time, of all sources): the job of this run is added again for later."""
    await ctx.fetch("recon requeue run", store.REQUEUE_RUN, {"payload": Jsonb(dict(payload)), "after": _WAIT_SECONDS})
    return "waiting"


def _slot_busy(row: object) -> bool:
    if not isinstance(row, dict) or not isinstance(row.get("busy"), bool):
        raise TypeError("expected the apply slot")
    return bool(row["busy"])


async def _plan(ctx: JobContext, run_id: int, caller: Mapping[str, object], size: int, payload: Payload) -> str:
    """Map, match and plan the run; then cut it into batches when it may apply. Returns the state."""
    # Matching and planning while another run applies is lost work: its result would be rolled back. An applying run
    # whose job gave up gets its job again here.
    if _slot_busy(await ctx.fetch("recon apply slot", store.APPLY_SLOT, {"run": run_id})):
        return await _wait(ctx, payload)
    async with ctx.transaction("set_caller", store.SET_CALLER, caller) as tx:
        state = _state(await tx.fetch("recon prepare", store.PREPARE_RUN, {"run": run_id}))
    if state != "matching":
        return state
    try:
        # One transaction under the apply lock: no batch of another run commits between the match and start_apply,
        # so the match sees every item another run created.
        async with ctx.transaction("set_caller", store.SET_CALLER, caller) as tx:
            await tx.fetch("recon apply lock", store.APPLY_LOCK)
            state = _state(await tx.fetch("recon match", store.MATCH_RUN, {"run": run_id}))
            if state == "matching":
                state = _state(await tx.fetch("recon match file", store.MATCH_FILE, {"run": run_id}))
            if state == "matching":
                state = _state(await tx.fetch("recon match deleted", store.MATCH_DELETED, {"run": run_id}))
            if state == "matching":
                state = _state(await tx.fetch("recon plan", store.PLAN_RUN, {"run": run_id}))
            if state == "planned":
                state = _state(await tx.fetch("recon start apply", store.START_APPLY, {"run": run_id, "size": size}))
    except psycopg.errors.UniqueViolation as exc:
        if exc.diag.constraint_name != "run_one_applying":
            raise
        # Another run started to apply since the check: the match and the plan are rolled back, and made again later.
        return await _wait(ctx, payload)
    return state


async def _apply(ctx: JobContext, run_id: int) -> str:
    """Apply the batches of the run from the last one applied, then finish it. Returns the state."""
    row = await ctx.fetch("recon apply info", store.RUN_APPLY_INFO, {"run": run_id})
    info = _ApplyInfo.model_validate(row)
    caller = {"roles": info.roles, "subject": info.subject}
    # The import by hand writes as an edit by hand of the person who sent the file (origin csv): its claims are manual.
    change = {
        "actor": info.started_by if info.by_hand else f"source:{info.source}",
        "reason": f"Import by hand, run {run_id}" if info.by_hand else f"Sync run {run_id}",
        "request": info.uid,
        "origin": "csv" if info.by_hand else "sync",
        "subject": info.subject,
        "roles": info.roles,
    }
    if info.atomic:
        # All or nothing: every batch and the end of the run in one transaction; a refusal fails the run.
        async with ctx.transaction("begin_change", store.BEGIN_SYNC_CHANGE, change) as tx:
            return _state(await tx.fetch("recon apply atomic", store.APPLY_ATOMIC, {"run": run_id}))
    kinds = [kind for kind in _KINDS for _ in range(info.batches.get(kind, 0))]
    for batch in range(info.applied_batch + 1, len(kinds) + 1):
        # Claims write no item: no change set. The heartbeat writes no version: with the change set that opened the
        # run, it opens none of its own (apply_batch names that one), so a run that changes nothing leaves no empty
        # change set.
        kind = kinds[batch - 1]
        no_change_set = kind == "claims" or (kind == "seen" and info.opened_by_change_set)
        setup = (
            ("set_caller", store.SET_CALLER, caller)
            if no_change_set
            else ("begin_change", store.BEGIN_SYNC_CHANGE, change)
        )
        args = {"run": run_id, "batch": batch, "one_by_one": False}
        try:
            async with ctx.transaction(*setup) as tx:
                state = _state(await tx.fetch("recon apply batch", store.APPLY_BATCH, args))
        except psycopg.Error as exc:
            if not _record_error(exc):
                raise
            # One record is refused: the same batch, record by record.
            ctx.log.info(
                "sync batch applied record by record", extra={"job_id": ctx.job_id, "error_type": exc.sqlstate}
            )
            async with ctx.transaction(*setup) as tx:
                state = _state(await tx.fetch("recon apply batch", store.APPLY_BATCH, {**args, "one_by_one": True}))
        if state != "applying":
            return state
    async with ctx.transaction("set_caller", store.SET_CALLER, caller) as tx:
        return _state(await tx.fetch("recon finish apply", store.FINISH_APPLY, {"run": run_id}))


@register("recon.run")
async def run_sync(ctx: JobContext, payload: Payload) -> Result:
    """Map, match, plan and apply the run `run_id` (payload) as its source. Optional `batch_size` (default 1000)."""
    run_id = _run_id(payload)
    size = _batch_size(payload)
    row = await ctx.fetch("recon run identity", store.RUN_IDENTITY, {"run": run_id})
    if row is None:
        return {"run_id": run_id, "state": "unknown"}
    who = _Identity.model_validate(row)
    if who.state not in ("loaded", "matching", "applying"):
        return {"run_id": run_id, "state": who.state}
    caller = {"roles": who.roles, "subject": who.subject}
    state = who.state
    result: object = None
    try:
        if state in ("loaded", "matching"):
            state = await _plan(ctx, run_id, caller, size, payload)
        if state == "applying":
            state = await _apply(ctx, run_id)
    except psycopg.Error as exc:
        # A batch refused even record by record, or a rule or right of the run itself: a retry gives the same answer.
        if not _record_error(exc):
            raise
        return await _fail(ctx, run_id, exc)
    if state in ("planned", "done"):
        result = await ctx.fetch("recon run counts", store.RUN_COUNTS, {"run": run_id})
    return {"run_id": run_id, "state": state, "counts": _numbers(result)}


@register("recon.cleanup_items")
async def cleanup_items(ctx: JobContext, payload: Payload) -> Result:
    """Delete the work rows (`recon.run_item`) of runs that ended more than `days` (payload, default 30) days ago."""
    days = payload.get("days", _DEFAULT_DAYS)
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650:
        raise ValueError("`days` must be a whole number from 1 to 3650")
    deleted = await ctx.fetch("recon cleanup run items", store.CLEANUP_RUN_ITEMS, {"days": days})
    return {"deleted": int(deleted) if isinstance(deleted, int) else 0}


@register("recon.check_silent")
async def check_silent(ctx: JobContext, payload: Payload) -> Result:
    """Note the sources that have had no successful run for a while (daily). Only a note: nothing is retired."""
    del payload
    found = await ctx.fetch("recon check silent sources", store.CHECK_SILENT)
    return {k: v for k, v in found.items() if isinstance(v, int)} if isinstance(found, dict) else {}
