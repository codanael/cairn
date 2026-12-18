#!/usr/bin/env python3
"""Load tool: plays many people on a running Cairn API and prints the speed of each route.

Not part of `make check`. Standard library only. Run it against a throwaway API that holds the large seed
(`python -m cairn.demo --large`), with `CAIRN_AUTH_MODE=open`. It writes to the database (notes, changes, new items
named `load-*`), so never point it at real data. See docs/sizing.md.

    python3 scripts/load_test.py --url http://127.0.0.1:18090 --users 300 --duration 60 --think 3
"""

import argparse
import http.client
import json
import math
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit


@dataclass
class Route:
    """One kind of request: its weight in the mix and how to build the call."""

    name: str
    weight: int
    build: Callable[[random.Random, list[str]], tuple[str, str, object | None]]  # (method, path, body)


def _get(path: str) -> Callable[[random.Random, list[str]], tuple[str, str, object | None]]:
    return lambda rng, ids: ("GET", path.format(id=rng.choice(ids)), None)


def _search(rng: random.Random, ids: list[str]) -> tuple[str, str, object | None]:
    word = f"demo-big-{rng.choice(['srv', 'vm', 'db', 'app', 'sw'])}-0{rng.randint(0, 9)}"
    return "GET", f"/cis?q={word}&limit=50", None


def _filter(rng: random.Random, ids: list[str]) -> tuple[str, str, object | None]:
    cls = rng.choice(["server", "virtual_machine", "database_instance", "application"])
    where = {"field": "name", "op": "contains", "value": f"-0{rng.randint(0, 9)}"}
    return "POST", "/search/cis", {"query": {"class": cls, "where": where, "columns": ["name"]}, "limit": 50}


def _note(rng: random.Random, ids: list[str]) -> tuple[str, str, object | None]:
    return "POST", f"/cis/{rng.choice(ids)}/notes", {"body": "load test note"}


def _change(rng: random.Random, ids: list[str]) -> tuple[str, str, object | None]:
    return "PATCH", f"/cis/{rng.choice(ids)}", {"criticality": rng.choice(["critical", "high", "medium", "low"])}


def _create(rng: random.Random, ids: list[str]) -> tuple[str, str, object | None]:
    return "POST", "/cis", {"class": "server", "name": f"load-{rng.getrandbits(48):x}"}


# About 94 reads for 6 writes. Heavy reports (single points of failure, impact of a datacenter) are not in the mix:
# they are timed once, by hand, see docs/sizing.md.
ROUTES = [
    Route("GET /cis?q=", 20, _search),
    Route("GET /cis/{id}", 25, _get("/cis/{id}")),
    Route("GET /cis/{id}/relationships", 10, _get("/cis/{id}/relationships")),
    Route("GET /cis/{id}/impact", 10, _get("/cis/{id}/impact")),
    Route("GET /cis/{id}/dependencies", 5, _get("/cis/{id}/dependencies")),
    Route("GET /cis/{id}/history", 5, _get("/cis/{id}/history")),
    Route("GET /cis/{id}/graph", 4, _get("/cis/{id}/graph")),
    Route("GET /home/attention", 5, lambda rng, ids: ("GET", "/home/attention", None)),
    Route("GET /vulnerabilities", 4, lambda rng, ids: ("GET", "/vulnerabilities?limit=50", None)),
    Route("POST /search/cis", 6, _filter),
    Route("POST /cis/{id}/notes", 3, _note),
    Route("PATCH /cis/{id}", 2, _change),
    Route("POST /cis", 1, _create),
]


def percentile(sorted_values: list[float], share: float) -> float:
    """The value below which `share` (0 to 1) of the sorted values fall (nearest rank)."""
    if not sorted_values:
        return 0.0
    rank = math.ceil(share * len(sorted_values))
    return sorted_values[max(rank, 1) - 1]


@dataclass
class Stats:
    """What one route got: the time of each answer, and the answers that were not 2xx."""

    seconds: list[float] = field(default_factory=list)
    errors: int = 0


def summary(stats: dict[str, Stats], elapsed: float) -> list[str]:
    """The report: one line per route (count, errors, p50, p95, p99 in ms) and a total."""
    lines = [f"{'route':34} {'count':>7} {'errors':>6} {'p50 ms':>8} {'p95 ms':>8} {'p99 ms':>8}"]
    total = Stats()
    for name, s in sorted(stats.items()):
        total.seconds += s.seconds
        total.errors += s.errors
        v = sorted(s.seconds)
        lines.append(
            f"{name:34} {len(v):>7} {s.errors:>6} "
            f"{percentile(v, 0.5) * 1000:>8.1f} {percentile(v, 0.95) * 1000:>8.1f} {percentile(v, 0.99) * 1000:>8.1f}"
        )
    v = sorted(total.seconds)
    lines.append(
        f"{'all':34} {len(v):>7} {total.errors:>6} "
        f"{percentile(v, 0.5) * 1000:>8.1f} {percentile(v, 0.95) * 1000:>8.1f} {percentile(v, 0.99) * 1000:>8.1f}"
    )
    lines.append(f"{len(v) / elapsed:.1f} requests per second over {elapsed:.1f} s")
    return lines


def call(conn: http.client.HTTPConnection, method: str, path: str, body: object | None) -> int:
    """One request on a kept-open connection; the status code (0 when the connection failed)."""
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"} if data else {}
    try:
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        response.read()
        return response.status
    except OSError, http.client.HTTPException:
        conn.close()  # the next request opens a new connection
        return 0


def pick_ids(host: str, port: int, count: int) -> list[str]:
    """Ids of items of the seed to read and change, taken from the list route."""
    conn = http.client.HTTPConnection(host, port, timeout=30)
    ids: list[str] = []
    for cls in ("server", "virtual_machine", "database_instance", "application"):
        conn.request("GET", f"/cis?class={cls}&q=demo-big&limit=200")
        reply = json.loads(conn.getresponse().read())
        ids += [item["id"] for item in reply["items"]]
    conn.close()
    if not ids:
        raise SystemExit("no item named demo-big-*: load the large seed first (python -m cairn.demo --large)")
    random.Random(1).shuffle(ids)
    return ids[:count]


def user(
    host: str,
    port: int,
    ids: list[str],
    seed: int,
    think: float,
    stop: float,
    stats: dict[str, Stats],
    lock: threading.Lock,
) -> None:
    """One person: a request, then a pause of 0.5 to 1.5 times `think`, until `stop`."""
    rng = random.Random(seed)
    conn = http.client.HTTPConnection(host, port, timeout=60)
    weights = [r.weight for r in ROUTES]
    time.sleep(rng.random() * think)  # spread the start
    while time.monotonic() < stop:
        route = rng.choices(ROUTES, weights)[0]
        method, path, body = route.build(rng, ids)
        start = time.perf_counter()
        status = call(conn, method, path, body)
        took = time.perf_counter() - start
        with lock:
            s = stats.setdefault(route.name, Stats())
            s.seconds.append(took)
            s.errors += not 200 <= status < 300
        time.sleep(max(0.0, min(think * (0.5 + rng.random()), stop - time.monotonic())))  # never past `stop`
    conn.close()


def run(url: str, users: int, duration: float, think: float) -> list[str]:
    """Play `users` people for `duration` seconds; the report lines."""
    parts = urlsplit(url)
    host, port = parts.hostname or "127.0.0.1", parts.port or 80
    ids = pick_ids(host, port, 1000)
    stats: dict[str, Stats] = {}
    lock = threading.Lock()
    begin = time.monotonic()
    stop = begin + duration
    threads = [threading.Thread(target=user, args=(host, port, ids, n, think, stop, stats, lock)) for n in range(users)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return summary(stats, time.monotonic() - begin)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:8080", help="the API, without a sign-in (open mode)")
    parser.add_argument("--users", type=int, default=300)
    parser.add_argument("--duration", type=float, default=60, help="seconds")
    parser.add_argument("--think", type=float, default=3, help="mean pause of a person between two requests, seconds")
    args = parser.parse_args()
    print("\n".join(run(args.url, args.users, args.duration, args.think)))


if __name__ == "__main__":
    main()
