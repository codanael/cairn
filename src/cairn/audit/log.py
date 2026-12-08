"""The log of API calls (ADR 0014): a middleware that notes each write call and each refused call, and a background
writer that stores them in batches, after the response, in its own transactions.

The request never waits for the log and never fails because of it. The middleware puts the call in a bounded
in-memory queue; when the queue is full, the call is dropped and counted. The writer takes up to `BATCH` calls at a
time and writes them with one statement. When a batch cannot be written (database down, a bug), its calls are
dropped and counted too. Every loss is visible: the counter `cairn.api_log.dropped` (attribute `reason`: `full`,
`error` or `shutdown`) and an error log line `api log entries lost` (at most one per `LOSS_LOG_SECONDS` for a full
queue). Calls still in the queue when the process stops are written first, for up to `STOP_SECONDS`.

What is kept: time, method, route template, path parameters, status, actor, subject, roles, origin, client id,
request id, trace id, duration and the change set. Never the body, the token, other headers or the query string.
"""

import asyncio
import contextlib
import logging
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from urllib.parse import unquote

from opentelemetry import trace
from psycopg_pool import AsyncConnectionPool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from cairn.audit import store
from cairn.auth.api import Identity
from cairn.telemetry import LOGGER_NAME, Telemetry

log = logging.getLogger(f"{LOGGER_NAME}.audit")

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
REFUSED = frozenset({401, 403})
BATCH = 200  # calls written by one statement at most
STOP_SECONDS = 3.0  # time given to write the queue when the process stops
LOSS_LOG_SECONDS = 60.0  # at most one log line per minute about a full queue
CONNECT_SECONDS = 2.0  # wait for a pooled connection; the request is not waiting
_MAX_TEXT = 200  # characters kept of an actor, client id or path parameter


@dataclass(frozen=True)
class ApiCall:
    """One logged call, as stored in `audit.api_call`."""

    at: str
    method: str
    route: str
    status: int
    request_id: str
    duration_ms: int
    origin: str = "api"
    path_params: dict[str, str] = field(default_factory=dict)
    actor: str | None = None
    actor_subject: str | None = None
    roles: list[str] = field(default_factory=list)
    client_id: str | None = None
    trace_id: str | None = None
    change_set_id: int | None = None


def _short(value: str | None) -> str | None:
    return None if value is None else value[:_MAX_TEXT]


class ApiLog:
    """The queue and its writer. `start` in the app's lifespan, `stop` at its end."""

    def __init__(self, pool: AsyncConnectionPool, telemetry: Telemetry, *, capacity: int = 10_000) -> None:
        self._db = store.Db(pool, telemetry, timeout=CONNECT_SECONDS)
        self._queue: asyncio.Queue[ApiCall] = asyncio.Queue(maxsize=capacity)
        self._task: asyncio.Task[None] | None = None
        self._closed = False
        self._last_loss_log = float("-inf")
        meter = telemetry.meter_provider.get_meter("cairn.audit")
        self._written = meter.create_counter(
            "cairn.api_log.written", unit="{call}", description="Calls written to the log of API calls"
        )
        self._dropped = meter.create_counter(
            "cairn.api_log.dropped",
            unit="{call}",
            description="Calls lost before the log of API calls",
        )

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="api-log-writer")

    def record(self, call: ApiCall) -> None:
        """Queue a call; never raises and never waits. A full queue drops the call and counts it."""
        if self._closed:
            self._lost(1, "shutdown")
            return
        try:
            self._queue.put_nowait(call)
        except asyncio.QueueFull:
            self._dropped.add(1, {"reason": "full"})
            now = time.monotonic()
            if now - self._last_loss_log >= LOSS_LOG_SECONDS:
                self._last_loss_log = now
                log.error("api log entries lost", extra={"api_log_reason": "full", "api_log_count": 1})

    async def flush(self) -> None:
        """Wait until every queued call is written (or dropped). For tests and for `stop`."""
        await self._queue.join()

    async def stop(self) -> None:
        """Write what is queued, for up to `STOP_SECONDS`, then stop the writer; the rest is dropped and counted."""
        self._closed = True
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.flush(), STOP_SECONDS)
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        left = self._queue.qsize()
        if left:
            self._lost(left, "shutdown")

    def _lost(self, count: int, reason: str, error_type: str | None = None) -> None:
        self._dropped.add(count, {"reason": reason})
        extra: dict[str, object] = {"api_log_reason": reason, "api_log_count": count}
        if error_type is not None:
            extra["error_type"] = error_type
        log.error("api log entries lost", extra=extra)

    async def _run(self) -> None:
        while True:
            batch = [await self._queue.get()]
            while len(batch) < BATCH and not self._queue.empty():
                batch.append(self._queue.get_nowait())
            try:
                await self._write(batch)
            finally:
                for _ in batch:
                    self._queue.task_done()

    async def _write(self, batch: list[ApiCall]) -> None:
        try:
            await self._db.fetch("insert api calls", store.INSERT_CALLS, {"calls": store.json_param(batch_json(batch))})
        except asyncio.CancelledError:
            self._lost(len(batch), "shutdown")
            raise
        except Exception as exc:  # noqa: BLE001 (a failed batch must never stop the writer)
            # Only the type: the message may hold values.
            self._lost(len(batch), "error", type(exc).__name__)
        else:
            self._written.add(len(batch))


def batch_json(batch: list[ApiCall]) -> list[dict[str, object]]:
    return [asdict(call) for call in batch]


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return str(value.decode("latin-1"))
    return None


def _declared_actor(scope: Scope) -> str | None:
    """The `X-Actor` of a caller with sign-in off, decoded like the change headers (percent-encoded UTF-8)."""
    raw = _header(scope, b"x-actor")
    if raw is None or not raw.strip():
        return None
    try:
        text = unquote(raw, errors="strict") if "%" in raw else raw
    except UnicodeDecodeError:
        text = raw
    return _short(text.strip())


def _trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None


class ApiLogMiddleware:
    """Notes every write call and every refused call of a matched route, once the response is sent.

    It gives each request an id (`request.state.request_id`), which the CMDB module stores in the change set, and
    reads the caller (`request.state.identity`, set by the sign-in) and the committed change set
    (`request.state.change_set_id`). Add it before `ObservabilityMiddleware`, so the call carries the trace id.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        api_log: ApiLog | None = getattr(scope["app"].state, "api_log", None)
        state = scope.setdefault("state", {})
        state["request_id"] = uuid.uuid4()
        at = datetime.now(UTC)
        start = time.perf_counter()
        status = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            method: str = scope["method"]
            route: str | None = getattr(scope.get("route"), "path", None)
            if api_log is not None and route is not None and (method in WRITE_METHODS or status in REFUSED):
                api_log.record(self._call(scope, state, method, route, status, at, start))

    @staticmethod
    def _call(
        scope: Scope, state: dict[str, object], method: str, route: str, status: int, at: datetime, start: float
    ) -> ApiCall:
        who = state.get("identity")
        params = scope.get("path_params") or {}
        change_set = state.get("change_set_id")
        call = ApiCall(
            at=at.isoformat(),
            method=method,
            route=route[:_MAX_TEXT],
            status=status,
            request_id=str(state["request_id"]),
            duration_ms=max(0, round((time.perf_counter() - start) * 1000)),
            origin="ui" if _header(scope, b"x-cairn-origin") == "ui" else "api",
            path_params={str(k): str(_short(str(v))) for k, v in params.items()},
            trace_id=_trace_id(),
            change_set_id=change_set if isinstance(change_set, int) else None,
        )
        if isinstance(who, Identity) and who.signed_in:
            return replace(
                call,
                actor=_short(who.actor),
                actor_subject=_short(who.subject),
                roles=sorted(who.roles),
                client_id=_short(who.client_id),
            )
        if isinstance(who, Identity) or scope["app"].state.settings.auth_mode == "open":
            return replace(call, actor=_declared_actor(scope))  # sign-in off: the name the caller declares
        return call  # the token was refused: nobody is known
