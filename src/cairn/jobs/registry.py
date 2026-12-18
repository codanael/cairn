"""The job kinds a worker can run: a name and an async handler each.

A module adds its kinds with `@REGISTRY.register("kind")` (through `cairn.jobs.api`) in a module that the worker
imports (see `HANDLER_MODULES` in `cairn.jobs.worker`).
"""

import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass

from opentelemetry.metrics import Meter
from opentelemetry.trace import Tracer

from cairn.config import Settings
from cairn.jobs import store

_KIND = re.compile(r"^[a-z][a-z0-9_.]*$")  # same rule as the `kind` column


@dataclass(frozen=True)
class JobContext:
    """What a handler gets besides its payload."""

    job_id: int
    kind: str
    attempt: int
    log: logging.Logger
    _db: store.Db
    settings: Settings | None = None  # the settings of the worker process; None when a test builds the worker

    async def fetch(self, name: str, sql: str, params: Mapping[str, object] | None = None) -> object | None:
        """Run one statement in its own transaction (span, metric and log, like every SQL call)."""
        return await self._db.fetch(name, sql, params)

    async def analyze_after(self, rows: int, tables: list[str]) -> bool:
        """Refresh the table statistics after a job changed `rows` rows (nothing below 10,000): the planner needs them
        for the next requests. Call it after the job has recorded its end. It never raises: a failure is logged, and
        the work of the job stays done. True when a table was analyzed."""
        try:
            return bool(await self._db.fetch("analyze after", store.ANALYZE_AFTER, {"rows": rows, "tables": tables}))
        except Exception:  # noqa: BLE001 (the job has finished: a refresh must not fail it)
            self.log.exception("analyze after the job failed", extra={"tables": tables})
            return False

    def meter(self, scope: str) -> Meter:
        """A meter of the worker's telemetry, for the metrics of a handler (for example `cairn.notify`)."""
        return self._db.telemetry.meter_provider.get_meter(scope)

    def tracer(self, scope: str) -> Tracer:
        """A tracer of the worker's telemetry, for the spans of a handler inside the span of its job."""
        return self._db.telemetry.tracer_provider.get_tracer(scope)

    @asynccontextmanager
    async def transaction(
        self, setup_name: str, setup_sql: str, setup_params: Mapping[str, object] | None = None
    ) -> AsyncIterator[store.Tx]:
        """A transaction opened like a request: its set-up statement runs first, then the handler's statement.

        A worker runs as the owner of the tables, with no roles: a handler that must act as someone (the identity of
        a sync run: its roles and subject, ADR 0029) opens the transaction with the statement a request would use,
        such as `rights.set_caller` or `cmdb.begin_change`. Rights, the write scope and row level security then
        apply to the statements of the block, as for an API call. Committed at the end of the block, rolled back on an
        error. The set-up is a statement of its own (span, metric and log), like every SQL call.
        """
        async with self._db.transaction() as tx:
            await tx.fetch(setup_name, setup_sql, setup_params)
            yield tx


Payload = Mapping[str, object]
Result = Mapping[str, object] | None
Handler = Callable[[JobContext, Payload], Awaitable[Result]]


class Registry:
    """Job kinds and their handlers."""

    def __init__(self) -> None:
        self._handlers: dict[str, Handler] = {}

    def register(self, kind: str) -> Callable[[Handler], Handler]:
        """Decorator: `handler` runs the jobs of `kind`. A kind is registered once."""
        if not _KIND.match(kind):
            raise ValueError(f"bad job kind {kind!r}: lower-case letters, digits, `_` and `.`")

        def add(handler: Handler) -> Handler:
            if kind in self._handlers:
                raise ValueError(f"job kind {kind!r} is already registered")
            self._handlers[kind] = handler
            return handler

        return add

    def get(self, kind: str) -> Handler | None:
        return self._handlers.get(kind)

    def kinds(self) -> list[str]:
        return sorted(self._handlers)


REGISTRY = Registry()
