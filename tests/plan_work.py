"""Cost guards that do not depend on the speed of the machine.

A test that guards against a slow algorithm (a walk of every path, a count of every link) used to check a
wall-clock limit. On the shared CI runners, with the tests in parallel, the same query took from 160 ms to 260 ms,
so a limit of 200 ms failed at random. The work a query does is the same on every machine: the number of data pages
(blocks) it reads, which EXPLAIN (ANALYZE, BUFFERS) counts. A slow algorithm reads many times more pages, so a limit
on pages catches it every time, and a busy runner never trips it.
"""

from typing import Any

import psycopg


def blocks(conn: psycopg.Connection[Any], statement: bytes, params: tuple[object, ...] = ()) -> int:
    """Pages (shared blocks, from cache or disk) that one run of `statement` reads, functions it calls included.

    Parallel workers are off for the run, so the count does not depend on how many workers the server could start.
    """
    conn.execute(b"set max_parallel_workers_per_gather = 0")
    try:
        row = conn.execute(b"explain (analyze, buffers, format json) " + statement, params).fetchone()
    finally:
        conn.execute(b"reset max_parallel_workers_per_gather")
    assert row is not None
    plan: dict[str, Any] = row[0][0]["Plan"]
    return int(plan["Shared Hit Blocks"]) + int(plan["Shared Read Blocks"])
