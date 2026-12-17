"""The job worker: `python -m cairn.jobs.worker` (same image as the API, another command).

A worker loops: it takes back stale jobs and fires due schedules (every `tick_seconds`), then takes one queued job,
runs it, and stores its result or error. It keeps no state of its own: run as many copies as needed. On SIGTERM it
ends the job it runs, then stops; a job cut short is taken back by another worker once its heartbeat is stale.
"""

import asyncio
import contextlib
import importlib
import json
import logging
import os
import signal
import socket
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

import psycopg
from opentelemetry.trace import SpanKind, Status, StatusCode
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from pydantic import BaseModel, JsonValue, TypeAdapter, ValidationError

from cairn.config import ConfigError, Settings
from cairn.jobs import cron, store
from cairn.jobs.registry import REGISTRY, JobContext, Registry
from cairn.telemetry import LOGGER_NAME, JsonFormatter, Telemetry

log = logging.getLogger(f"{LOGGER_NAME}.jobs")

# Modules whose import registers job kinds. A module that adds kinds adds itself here.
HANDLER_MODULES = (
    "cairn.jobs.builtin",
    "cairn.audit.jobs",
    "cairn.recon.jobs",
    "cairn.vuln.jobs",
    "cairn.reporting.jobs",
    "cairn.collab.jobs",
    "cairn.notify.jobs",
)

SCHEDULER_LOCK = 0x4A4F4253  # "JOBS": one advisory lock for the scheduler tick of all workers
_ERROR_MAX = 2000  # characters of an error kept in the job row
_RESULT = TypeAdapter(dict[str, JsonValue])


@dataclass(frozen=True)
class WorkerSettings:
    """Timings of the loop, in seconds."""

    poll_seconds: float = 2.0  # wait between two looks at an empty queue
    tick_seconds: float = 15.0  # how often to fire due schedules and take back stale jobs
    heartbeat_seconds: float = 15.0  # how often a running job says it is alive
    stale_seconds: float = 120.0  # a running job without a heartbeat for this long is taken back
    backoff_seconds: float = 30.0  # wait before the first retry; doubles at each attempt, at most one hour
    error_seconds: float = 5.0  # wait after an unexpected error in the loop, before the next try


class _Claimed(BaseModel):
    id: int
    kind: str
    payload: dict[str, JsonValue]
    attempts: int
    max_attempts: int


class _Due(BaseModel):
    name: str
    cron: str | None
    interval_seconds: int | None
    slot: str | None  # kept as the database wrote it, to compare it back exactly


class _DueList(BaseModel):
    now: datetime
    due: list[_Due]


def worker_id() -> str:
    """The pod name (the host name on OpenShift) and the process id."""
    return f"{socket.gethostname()}:{os.getpid()}"


def _checked_result(result: object) -> dict[str, JsonValue]:
    """The result of a handler as a JSON object; a TypeError or ValueError when it is not one."""
    if result is None:
        return {}
    if not isinstance(result, Mapping):
        raise TypeError(f"a job must return a mapping or None, not {type(result).__name__}")
    try:
        checked = _RESULT.validate_python(dict(result), strict=True)
        json.dumps(checked, allow_nan=False)  # NaN and infinity are not JSON: PostgreSQL would refuse them
    except (ValidationError, ValueError) as exc:
        where = ""
        if isinstance(exc, ValidationError) and exc.errors():
            path = [str(p) for p in exc.errors()[0]["loc"] if p not in ("dict", "list")]
            where = f": bad value at `{'.'.join(path)}`" if path else ""
        raise TypeError(f"the job result is not a JSON object{where}") from None
    return checked


def _error_text(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    return text[:_ERROR_MAX]


class Worker:
    """Runs jobs of the kinds in `registry`. Every step is safe to run in many workers at the same time."""

    def __init__(
        self,
        pool: AsyncConnectionPool,
        telemetry: Telemetry,
        registry: Registry = REGISTRY,
        name: str | None = None,
        settings: WorkerSettings | None = None,
        app_settings: Settings | None = None,
    ) -> None:
        self.db = store.Db(pool, telemetry)
        self.app_settings = app_settings  # given to handlers (JobContext.settings): webhooks read their guard there
        self.registry = registry
        self.name = name or worker_id()
        self.settings = settings or WorkerSettings()
        self._tracer = telemetry.tracer_provider.get_tracer("cairn.jobs")
        meter = telemetry.meter_provider.get_meter("cairn.jobs")
        self._duration = meter.create_histogram("cairn.job.duration", unit="s", description="Duration of job runs")
        self._fired = meter.create_counter("cairn.job.scheduled", unit="{job}", description="Jobs added by schedules")

    async def reclaim(self) -> int:
        """Take back running jobs whose heartbeat stopped; return how many."""
        n = await self.db.fetch(
            "reclaim stale jobs", store.RECLAIM_STALE, {"stale_s": self.settings.stale_seconds}, quiet=True
        )
        count = int(n) if isinstance(n, int) else 0
        if count:
            log.warning("stale jobs taken back", extra={"job_count": count})
        return count

    async def tick(self) -> int:
        """Fire the schedules that are due; return how many jobs were added (0 when another worker is ticking)."""
        async with self.db.transaction() as tx:
            row = await tx.fetch("due schedules", store.DUE_SCHEDULES, {"key": SCHEDULER_LOCK}, quiet=True)
            if row is None:
                return 0
            due = _DueList.model_validate(row)
            plan: list[dict[str, object]] = []
            for s in due.due:
                slot = datetime.fromisoformat(s.slot) if s.slot else None
                try:
                    following = cron.next_run(s.cron, s.interval_seconds, due.now, slot)
                except cron.CronError as exc:
                    log.error("schedule skipped: %s", exc, extra={"job_schedule": s.name})
                    continue
                plan.append({"name": s.name, "slot": s.slot, "next_run_at": following.isoformat()})
            if not plan:
                return 0
            fired = await tx.fetch("fire schedules", store.FIRE_SCHEDULES, {"plan": store.json_param(plan)})
        count = int(fired) if isinstance(fired, int) else 0
        if count:
            self._fired.add(count)
            log.info("scheduled jobs added", extra={"job_count": count})
        return count

    async def run_once(self) -> bool:
        """Take one due job and run it. False when no job of a known kind is due."""
        row = await self.db.fetch(
            "claim job", store.CLAIM_JOB, {"kinds": self.registry.kinds(), "worker": self.name}, quiet=True
        )
        if row is None:
            return False
        job = _Claimed.model_validate(row)
        handler = self.registry.get(job.kind)
        attrs: dict[str, str | int] = {"cairn.job.kind": job.kind}
        extra = {"job_id": job.id, "job_kind": job.kind, "job_attempt": job.attempts}
        start = time.perf_counter()
        with self._tracer.start_as_current_span(f"job {job.kind}", kind=SpanKind.CONSUMER) as span:
            span.set_attribute("cairn.job.kind", job.kind)
            span.set_attribute("cairn.job.id", job.id)
            span.set_attribute("cairn.job.attempt", job.attempts)
            log.info("job started", extra=extra)
            beat = asyncio.create_task(self._heartbeat(job.id))
            try:
                if handler is None:  # only claimed kinds are known, but the registry may change in tests
                    raise LookupError(f"no handler for job kind {job.kind!r}")
                ctx = JobContext(job.id, job.kind, job.attempts, log, self.db, self.app_settings)
                # Checked here, so that a result that is not JSON fails the job like an error of the handler.
                result = _checked_result(await handler(ctx, job.payload))
            except Exception as exc:
                span.set_status(Status(StatusCode.ERROR))
                span.set_attribute("error.type", type(exc).__name__)
                state = await self.db.fetch(
                    "fail job",
                    store.FAIL_JOB,
                    {
                        "id": job.id,
                        "worker": self.name,
                        "error": _error_text(exc),
                        "backoff_s": self.settings.backoff_seconds,
                    },
                )
                outcome = str(state) if state is not None else "lost"
                # The error text may hold data: it is stored with the job, only its type is logged.
                log.warning("job failed", extra={**extra, "job_state": outcome, "error_type": type(exc).__name__})
            else:
                state = await self.db.fetch(
                    "finish job",
                    store.FINISH_JOB,
                    {"id": job.id, "worker": self.name, "result": store.json_param(result)},
                )
                outcome = str(state) if state is not None else "lost"
                log.info("job done", extra={**extra, "job_state": outcome})
            finally:
                beat.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await beat
            elapsed = time.perf_counter() - start
            span.set_attribute("cairn.job.outcome", outcome)
            if outcome == "lost":
                log.warning("job was taken back while it ran; its outcome is dropped", extra=extra)
        self._duration.record(elapsed, {**attrs, "cairn.job.outcome": outcome})
        return True

    async def _heartbeat(self, job_id: int) -> None:
        while True:
            await asyncio.sleep(self.settings.heartbeat_seconds)
            try:
                mine = await self.db.fetch(
                    "job heartbeat", store.HEARTBEAT, {"id": job_id, "worker": self.name}, quiet=True
                )
            except psycopg.Error, PoolTimeout:
                log.warning("job heartbeat failed", extra={"job_id": job_id})
                continue
            if mine is None:
                log.warning("job is no longer this worker's", extra={"job_id": job_id})
                return

    async def run(self, stop: asyncio.Event) -> None:
        """Loop until `stop` is set. Errors are logged and the loop waits, then goes on: they never end the loop."""
        log.info("worker started", extra={"worker": self.name, "job_kinds": self.registry.kinds()})
        next_tick = 0.0
        while not stop.is_set():
            ran = False
            wait = self.settings.poll_seconds
            try:
                if time.monotonic() >= next_tick:
                    next_tick = time.monotonic() + self.settings.tick_seconds
                    await self.reclaim()
                    await self.tick()
                ran = await self.run_once()
            except (psycopg.Error, PoolTimeout) as exc:
                log.error("database error in the worker loop", extra={"error_type": type(exc).__name__})
                wait = self.settings.error_seconds
            except Exception as exc:  # noqa: BLE001 (one bad job or bug must not stop the worker)
                # Only the type is logged: the message may hold data.
                log.error("unexpected error in the worker loop", extra={"error_type": type(exc).__name__})
                wait = self.settings.error_seconds
            if not ran:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), wait)
        log.info("worker stopped", extra={"worker": self.name})


def load_handlers() -> None:
    for module in HANDLER_MODULES:
        importlib.import_module(module)


async def serve(settings: Settings, telemetry: Telemetry) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    async with AsyncConnectionPool(
        settings.database_url, min_size=1, max_size=4, open=False, kwargs={"connect_timeout": 5}
    ) as pool:
        await Worker(pool, telemetry, app_settings=settings).run(stop)


def main() -> int:
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        # One line on stderr, then the logger as it was: a process that goes on (a test) keeps its log pipeline.
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JsonFormatter())
        propagate = log.propagate
        log.addHandler(handler)
        log.propagate = False
        try:
            log.error("%s", exc)
        finally:
            log.removeHandler(handler)
            log.propagate = propagate
        return 2
    load_handlers()
    telemetry = Telemetry.create(settings)
    try:
        asyncio.run(serve(settings, telemetry))
    finally:
        telemetry.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
