"""The log of API calls (ADR 0014): a middleware that notes each write call and each refused call, and a background
writer that stores them in batches, after the response, in its own transactions.

The request never waits for the log and never fails because of it. The middleware puts the call in a bounded
in-memory queue; when the queue is full, the call is dropped and counted. Once the queue is half full, calls without a
known caller (refused tokens, mostly) are dropped first, so a flood of anonymous 401s cannot push out the write calls.
The writer takes up to `BATCH` calls at a time and writes them with one statement. When the database refuses a batch
for its data (a value it cannot store), the writer splits it in halves and tries again, down to single calls, so one
bad call costs one entry. When a batch cannot be written for another reason (database down, a bug), its calls are
dropped and counted too. Every loss is visible: the counter `cairn.api_log.dropped` (attribute `reason`: `full`,
`full_anonymous`, `error` or `shutdown`) and an error log line `api log entries lost` (for a full queue at most one
per `LOSS_LOG_SECONDS`). Calls still in the queue when the process stops are written first, for up to
`STOP_SECONDS` (not when the database was never reached).

A POST that only reads (a search sent as a body, `READ_ONLY_POST` of `cairn.auth.api`) is a read: it is not noted. A
GET marked `LOGGED_GET` (an export by URL, ADR 0055) is noted like a write, and so is every call that writes a file,
whatever its method (an export: the handler asks for it with `keep_in_api_log`, such as the error list of a data
quality rule). Only the code of the handler can ask: nothing the client sends sets it. A handler can also add ids
(UUIDs only) to the path parameters with `refer_in_api_log`, for a route that has its id in the query string (a file
download).

What is kept: time, method, route template, path parameters, status, actor, subject, roles, origin, client id,
request id, trace id, duration and the change set. Never the body, the token, other headers or the query string.
Control characters in texts (a NUL in a path parameter or in `X-Actor`) are stored as U+FFFD.
"""

import asyncio
import contextlib
import logging
import re
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from urllib.parse import unquote

import psycopg
from opentelemetry import trace
from psycopg_pool import AsyncConnectionPool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from cairn.audit import store
from cairn.auth.api import Identity, api_log_references, is_logged_get, is_read_only, kept_in_api_log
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


# Characters PostgreSQL cannot store in text or jsonb (NUL), or that only hide things in a log: control characters,
# and lone surrogates (not valid UTF-8).
_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\ud800-\udfff]")


def clean(value: str) -> str:
    """A text as it goes into the log: control characters become U+FFFD, and it is cut to `_MAX_TEXT` characters."""
    return _UNSAFE.sub("\ufffd", value)[:_MAX_TEXT]


def _short(value: str | None) -> str | None:
    return None if value is None else clean(value)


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
        if call.actor is None and self._queue.qsize() * 2 >= self._queue.maxsize:
            # Half full: keep the room for calls of a known caller (a flood of refused tokens must not push them out).
            self._full("full_anonymous")
            return
        try:
            self._queue.put_nowait(call)
        except asyncio.QueueFull:
            self._full("full")

    def _full(self, reason: str) -> None:
        self._dropped.add(1, {"reason": reason})
        now = time.monotonic()
        if now - self._last_loss_log >= LOSS_LOG_SECONDS:
            self._last_loss_log = now
            log.error("api log entries lost", extra={"api_log_reason": reason, "api_log_count": 1})

    async def flush(self) -> None:
        """Wait until every queued call is written (or dropped). For tests and for `stop`."""
        await self._queue.join()

    async def stop(self) -> None:
        """Write what is queued, for up to `STOP_SECONDS`, then stop the writer; the rest is dropped and counted."""
        self._closed = True
        if self._ever_connected():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.flush(), STOP_SECONDS)
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        left = self._queue.qsize()
        if left:
            self._lost(left, "shutdown")

    def _ever_connected(self) -> bool:
        """False when every connection attempt of the pool failed: then waiting at stop cannot write anything."""
        stats = self._db.pool.get_stats()
        return stats.get("connections_num", 0) > stats.get("connections_errors", 0)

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
        """Write a batch. A batch the database refuses for its data is split in halves, down to single calls."""
        todo = [batch]
        while todo:
            part = todo.pop()
            try:
                await self._db.fetch(
                    "insert api calls", store.INSERT_CALLS, {"calls": store.json_param(batch_json(part))}
                )
            except asyncio.CancelledError:
                self._lost(len(part) + sum(map(len, todo)), "shutdown")
                raise
            except (psycopg.DataError, psycopg.IntegrityError) as exc:
                if len(part) > 1:
                    half = len(part) // 2
                    todo += [part[half:], part[:half]]  # the first half is tried first
                else:
                    self._lost(1, "error", type(exc).__name__)  # only the type: the message may hold values
            except Exception as exc:  # noqa: BLE001 (a failed batch must never stop the writer)
                # Not the data (database down, a bug): the rest of the batch would fail the same way.
                self._lost(len(part) + sum(map(len, todo)), "error", type(exc).__name__)
                return
            else:
                self._written.add(len(part))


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


def _routed(scope: Scope, method: str, status: int) -> bool:
    """True when the route really handled this method. A partial match (a known path with another method, answered
    405) is not logged, like an unknown path: `POST /ui/x` must not show as a call of `/ui/{path:path}`."""
    methods = getattr(scope.get("route"), "methods", None)
    return status != 405 and methods is not None and method in methods


def _trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None


class ApiLogMiddleware:
    """Notes every write call, every refused call, the GETs marked `LOGGED_GET` and every export (`keep_in_api_log`)
    of a matched route, once the response is sent.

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
            if (
                api_log is not None
                and route is not None
                and _routed(scope, method, status)
                and (
                    (method in WRITE_METHODS and not is_read_only(scope.get("route")))
                    or (method == "GET" and is_logged_get(scope.get("route")))
                    or kept_in_api_log(state)
                    or status in REFUSED
                )
            ):
                api_log.record(self._call(scope, state, method, route, status, at, start))

    @staticmethod
    def _call(
        scope: Scope, state: dict[str, object], method: str, route: str, status: int, at: datetime, start: float
    ) -> ApiCall:
        who = state.get("identity")
        # The ids a handler added (`refer_in_api_log`, such as the file of a download), then the route's own.
        params = {**api_log_references(state), **(scope.get("path_params") or {})}
        change_set = state.get("change_set_id")
        call = ApiCall(
            at=at.isoformat(),
            method=method,
            route=clean(route),
            status=status,
            request_id=str(state["request_id"]),
            duration_ms=max(0, round((time.perf_counter() - start) * 1000)),
            origin="ui" if _header(scope, b"x-cairn-origin") == "ui" else "api",
            path_params={clean(str(k)): clean(str(v)) for k, v in params.items()},
            trace_id=_trace_id(),
            change_set_id=change_set if isinstance(change_set, int) else None,
        )
        if isinstance(who, Identity) and who.signed_in:
            return replace(
                call,
                actor=_short(who.actor),
                actor_subject=_short(who.subject),
                roles=sorted(clean(r) for r in who.roles),
                client_id=_short(who.client_id),
            )
        if isinstance(who, Identity) or scope["app"].state.settings.auth_mode == "open":
            return replace(call, actor=_declared_actor(scope))  # sign-in off: the name the caller declares
        return call  # the token was refused: nobody is known
