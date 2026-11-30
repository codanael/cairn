"""PostgreSQL access shared by the API and the migrate command."""

import asyncio

import psycopg
from opentelemetry.trace import Status, StatusCode, Tracer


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
