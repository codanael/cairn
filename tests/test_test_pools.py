"""The test fixture that makes a pool on the throwaway server wait for its first connection (tests/conftest.py)."""

import asyncio
import time

from psycopg_pool import AsyncConnectionPool

from conftest import Postgres


def test_a_pool_on_the_throwaway_server_opens_with_a_connection_ready(postgres: Postgres) -> None:
    async def go() -> int:
        async with AsyncConnectionPool(f"postgresql://?host={postgres.socket_dir}&dbname=postgres", open=False) as pool:
            return pool.get_stats().get("pool_available", 0)

    assert asyncio.run(go()) >= 1


def test_a_pool_on_another_server_does_not_wait() -> None:
    async def go() -> int:
        url = "postgresql://nobody@127.0.0.1:1/none?connect_timeout=1"
        async with AsyncConnectionPool(url, open=False) as pool:
            return pool.get_stats().get("pool_available", 0)

    start = time.monotonic()
    assert asyncio.run(go()) == 0
    assert time.monotonic() - start < 1.0
