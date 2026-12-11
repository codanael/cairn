"""Time limits in tests that do not fail on a busy CI runner.

The CI runners share a host. A short disk stall or a busy neighbour can make one run of a query slow, and a test
with a strict wall-clock limit then fails for no reason. The tests here guard against a slow algorithm (a query
that walks every path, or counts every link): such a query is slow every time, often 10 times over the limit.
So a test runs the timed step again when it is over the limit, a few times at most, and keeps the fastest run.
A real slow query still fails; a single slow run does not.
"""

import time
from collections.abc import Callable


def fastest_ms[T](step: Callable[[], T], limit_ms: float, tries: int = 3) -> tuple[T, float]:
    """Run step until one run takes less than limit_ms, at most tries times.

    Returns the result of the first run and the time of the fastest run, in milliseconds.
    """
    first: tuple[T] | None = None
    best = float("inf")
    for _ in range(tries):
        start = time.perf_counter()
        result = step()
        best = min(best, (time.perf_counter() - start) * 1000)
        if first is None:
            first = (result,)
        if best < limit_ms:
            break
    assert first is not None
    return first[0], best
