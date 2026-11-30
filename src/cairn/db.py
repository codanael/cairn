"""PostgreSQL access shared by the API and the migrate command."""

import asyncio

import psycopg


async def ping(database_url: str, timeout_seconds: float) -> bool:
    """True if PostgreSQL answers `select 1` within `timeout_seconds`, False otherwise (never raises)."""
    try:
        async with asyncio.timeout(timeout_seconds):
            async with await psycopg.AsyncConnection.connect(
                database_url, connect_timeout=max(1, round(timeout_seconds))
            ) as conn:
                cur = await conn.execute("select 1")
                return await cur.fetchone() == (1,)
    except TimeoutError, psycopg.Error, OSError:
        return False
