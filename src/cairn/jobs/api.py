"""Public interface of the jobs module: the HTTP router, and the registry other modules use to add job kinds.

A module adds a kind like this, in a module listed in `cairn.jobs.worker.HANDLER_MODULES`:

    from cairn.jobs.api import JobContext, Payload, Result, register

    @register("my_module.refresh")
    async def refresh(ctx: JobContext, payload: Payload) -> Result: ...

Schedules are rows of `jobs.job_schedule`, added by the module's migration.

A handler that must act as someone (rights, write scope, row level security) opens its transaction with a set-up
statement, as a request does: `async with ctx.transaction("set_caller", SQL, params) as tx: await tx.fetch(...)`.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import unquote

import psycopg
from fastapi import APIRouter, Header, HTTPException, Path, Query, Request, status
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from cairn.auth.api import identity
from cairn.db import http_error
from cairn.jobs import store
from cairn.jobs.registry import REGISTRY, Handler, JobContext, Payload, Registry, Result
from cairn.jobs.store import Tx

__all__ = ["REGISTRY", "Handler", "JobContext", "Payload", "Registry", "Result", "Tx", "register", "router"]

register = REGISTRY.register

router = APIRouter(tags=["jobs"])

JobState = Literal["queued", "running", "done", "failed"]
_NAME_PATTERN = r"^[a-z][a-z0-9_]*$"


class Job(BaseModel):
    id: int
    kind: str = Field(description="What the job does, e.g. `cleanup_old_jobs`")
    payload: dict[str, JsonValue]
    state: JobState = Field(description="`queued` (waiting or waiting to retry), `running`, `done` or `failed`")
    attempts: int = Field(description="Runs started so far")
    max_attempts: int
    run_after: datetime = Field(description="A queued job does not start before this time")
    locked_by: str | None = Field(description="The worker that runs it, while `running`")
    started_at: datetime | None = Field(description="Start of the last attempt")
    heartbeat_at: datetime | None
    finished_at: datetime | None
    result: JsonValue = Field(description="What the job returned, when `done`")
    error: str | None = Field(description="The error of the last attempt that failed")
    schedule: str | None = Field(description="The schedule that made the job")
    created_by: str = Field(description="`scheduler`, or who asked to run it")
    created_at: datetime
    late: bool = Field(
        description="Waiting 10 minutes past `run_after`, or `running` with no heartbeat for 2 minutes."
        " A late job is always in `GET /jobs?attention=true`"
    )


class LastJob(BaseModel):
    id: int
    state: JobState
    created_at: datetime
    finished_at: datetime | None
    error: str | None


class Schedule(BaseModel):
    name: str
    kind: str
    description: str
    payload: dict[str, JsonValue]
    cron: str | None = Field(description="5-field cron expression, UTC; null when `interval_seconds` is set")
    interval_seconds: int | None = Field(description="Seconds between two runs; null when `cron` is set")
    enabled: bool
    next_run_at: datetime | None = Field(description="The next time it runs; null when off or not computed yet")
    last_run_at: datetime | None = Field(description="The last time it fired on its own")
    updated_by: str | None
    updated_at: datetime
    last_job: LastJob | None = Field(description="Its most recent job, scheduled or run by hand")


class ScheduleEvent(BaseModel):
    id: int
    schedule: str
    action: Literal["enabled", "disabled", "run_now"] = Field(
        description="`enabled` or `disabled` (turned on or off), `run_now` (a job was added by hand)"
    )
    actor: str = Field(description="Who made the change")
    at: datetime
    job_id: int | None = Field(description="The job a `run_now` added; null once that job is deleted")


class SchedulePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(description="False: the schedule no longer starts jobs on its own")


_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Only an administrator runs or turns schedules on and off (sign-in on)"},
    404: {"description": "No such schedule"},
}

Actor = Annotated[
    str | None,
    Header(
        alias="X-Actor",
        description="Who makes the change, when sign-in is off (ignored when on); may be percent-encoded UTF-8",
    ),
]
ScheduleName = Annotated[str, Path(max_length=100, pattern=_NAME_PATTERN)]


def _actor(request: Request, value: str | None) -> str:
    """Signed in, the actor is the token's user; with sign-in off, whatever the caller declares (CMDB module too)."""
    who = identity(request).actor
    if who is not None:
        return who
    if value is None or not value.strip():
        return "anonymous"
    try:
        return unquote(value, errors="strict").strip() if "%" in value else value.strip()
    except UnicodeDecodeError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "X-Actor must be UTF-8") from exc


@asynccontextmanager
async def _db(request: Request) -> AsyncIterator[store.Db]:
    """The statement runner of this app. Database errors become HTTP answers as in the CMDB module (`http_error`)."""
    try:
        yield store.Db(request.app.state.pool, request.app.state.telemetry)
    except (PoolTimeout, psycopg.Error) as exc:
        answer = http_error(exc)
        if answer is None:
            raise
        raise answer from exc


def _admin_only(request: Request, what: str) -> None:
    """Refuse a caller who is not an administrator (ADR 0010), before any lookup; with sign-in off everyone may."""
    who = identity(request)
    if who.mode != "open" and "admin" not in who.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"only an administrator can {what}")


def _or_404(row: object | None) -> object:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "schedule not found")
    return row


def _as_list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise TypeError("expected a JSON array")
    return value


@router.get("/jobs", operation_id="list_jobs")
async def list_jobs(
    request: Request,
    state: Annotated[JobState | None, Query(description="Only jobs in this state")] = None,
    kind: Annotated[str | None, Query(description="Only jobs of this kind", max_length=100)] = None,
    attention: Annotated[
        bool,
        Query(
            description=(
                "Only the jobs that are late (see `late`) or that failed and still need a look: a failed job is"
                " given for 7 days after `finished_at`, and not once a later job of the same schedule is `done`."
                " `state` is not used then"
            )
        ),
    ] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[Job]:
    """The most recent jobs, newest first."""
    async with _db(request) as db:
        if attention:
            row = await db.fetch("list jobs", store.LIST_ATTENTION_JOBS, {"kind": kind or None, "limit": limit})
        else:
            row = await db.fetch("list jobs", store.LIST_JOBS, {"state": state, "kind": kind or None, "limit": limit})
    return [Job.model_validate(v) for v in _as_list(row)]


@router.get("/jobs/schedules", operation_id="list_schedules")
async def list_schedules(request: Request) -> list[Schedule]:
    """Every schedule, by name, each with its most recent job."""
    async with _db(request) as db:
        row = await db.fetch("list schedules", store.LIST_SCHEDULES)
    return [Schedule.model_validate(v) for v in _as_list(row)]


@router.post("/jobs/schedules/{name}/run", operation_id="run_schedule", status_code=201, responses=_ERRORS)
async def run_schedule(name: ScheduleName, request: Request, x_actor: Actor = None) -> Job:
    """Add a job of this schedule to the queue now, also when the schedule is off. Its next run does not change.
    Administrators only (sign-in on)."""
    _admin_only(request, "run a schedule")
    actor = _actor(request, x_actor)
    async with _db(request) as db:
        row = await db.fetch("run schedule", store.RUN_SCHEDULE, {"name": name, "actor": actor})
    return Job.model_validate(_or_404(row))


@router.patch("/jobs/schedules/{name}", operation_id="update_schedule", responses=_ERRORS)
async def update_schedule(name: ScheduleName, body: SchedulePatch, request: Request, x_actor: Actor = None) -> Schedule:
    """Turn a schedule on or off. Turned on again, it runs at its next time from now; missed runs are skipped.
    Administrators only (sign-in on)."""
    _admin_only(request, "turn a schedule on or off")
    actor = _actor(request, x_actor)
    async with _db(request) as db:
        row = await db.fetch(
            "update schedule", store.SET_SCHEDULE_ENABLED, {"name": name, "enabled": body.enabled, "actor": actor}
        )
    return Schedule.model_validate(_or_404(row))


@router.get(
    "/jobs/schedules/{name}/events",
    operation_id="list_schedule_events",
    responses={404: {"description": "No such schedule, and no history"}},
)
async def list_schedule_events(
    name: ScheduleName, request: Request, limit: Annotated[int, Query(ge=1, le=200)] = 20
) -> list[ScheduleEvent]:
    """The history of a schedule, newest first: who turned it on or off, and who ran it by hand.

    The history stays after the schedule is deleted.
    """
    async with _db(request) as db:
        row = await db.fetch("list schedule events", store.LIST_SCHEDULE_EVENTS, {"name": name, "limit": limit})
    return [ScheduleEvent.model_validate(v) for v in _as_list(_or_404(row))]
