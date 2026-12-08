"""PostgreSQL access shared by the API and the migrate command."""

import asyncio
from collections.abc import Collection

import psycopg
from fastapi import HTTPException, status
from opentelemetry.trace import Status, StatusCode, Tracer
from psycopg_pool import PoolTimeout


async def ping(database_url: str, timeout_seconds: float, tracer: Tracer) -> bool:
    """True if PostgreSQL answers `select 1` within `timeout_seconds`, False otherwise (never raises).

    The call is one client span; its attributes carry no connection string, parameter or secret.
    """
    with tracer.start_as_current_span("postgresql ping") as span:
        span.set_attribute("db.system.name", "postgresql")
        span.set_attribute("db.operation.name", "select")
        try:
            async with asyncio.timeout(timeout_seconds):
                async with await psycopg.AsyncConnection.connect(
                    database_url, connect_timeout=max(1, round(timeout_seconds))
                ) as conn:
                    cur = await conn.execute("select 1")
                    ok = await cur.fetchone() == (1,)
        except (TimeoutError, psycopg.Error, OSError) as exc:
            span.set_status(Status(StatusCode.ERROR))
            span.set_attribute("error.type", type(exc).__name__)
            return False
        if not ok:
            span.set_status(Status(StatusCode.ERROR))
        return ok


def http_error(exc: BaseException, rule_sqlstates: Collection[str] = ()) -> HTTPException | None:
    """The HTTP answer for a database error, or None when it has none (the error is then a bug: 500).

    Duplicates are 409, unknown references 422, an unreachable database 503. A deadlock (40P01) or a serialization
    failure (40001) is 409 too: another change ran at the same time, and the same request sent again may work. An
    error raised with one of `rule_sqlstates` (a module's own rule, with a message written for people) is 422 with that
    message.
    """
    if isinstance(exc, PoolTimeout):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable")
    if isinstance(exc, psycopg.errors.DeadlockDetected | psycopg.errors.SerializationFailure):
        return HTTPException(
            status.HTTP_409_CONFLICT, "another change was made at the same time: read the data again and retry"
        )
    if isinstance(exc, psycopg.errors.UniqueViolation):
        return HTTPException(status.HTTP_409_CONFLICT, "already exists")
    if isinstance(exc, psycopg.errors.ForeignKeyViolation):
        return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown reference")
    if isinstance(exc, psycopg.Error):
        if exc.sqlstate is not None and exc.sqlstate in rule_sqlstates:
            return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, exc.diag.message_primary)
        if isinstance(exc, psycopg.OperationalError):
            return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable")
    return None
