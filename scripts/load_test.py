#!/usr/bin/env python3
"""Load tool: plays many people on a running Cairn API and prints the speed of each route.

A person opens a page: a burst of requests, partly together as a browser sends them, then reads for a while
(`--think`, an assumption, not a measure).

Not part of `make check`. Standard library only. Run it against a throwaway API that holds the large seed
(`python -m cairn.demo --large`), with `CAIRN_AUTH_MODE=open`. It writes to the database (notes, changes, new items
named `load-*`), so never point it at real data. See docs/sizing.md.

    python3 scripts/load_test.py --url http://127.0.0.1:18090 --users 300 --duration 60 --think 30
"""

import argparse
import http.client
import json
import math
import random
import resource
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

# One request: (route name for the report, method, path, body).
Req = tuple[str, str, str, object | None]
# One page: steps run one after the other; the requests of a step run together, as a browser does (up to 6).
Page = list[list[Req]]


@dataclass
class Context:
    """What the pages choose from: ids of items, codes of CVEs."""

    ids: list[str]
    cves: list[str]


@dataclass
class PageKind:
    """One kind of page: its weight in the mix and how to build its requests."""

    name: str
    weight: int
    build: Callable[[random.Random, Context], Page]


def _item(rng: random.Random, ctx: Context) -> Page:
    """The item page as ui/src/app/ci-detail.ts loads it: the item, then its parts together (7 requests); a third of
    the visits open the impact, the graph and the vulnerabilities too (10)."""
    i = rng.choice(ctx.ids)
    base = f"/cis/{i}"
    parts: list[Req] = [
        ("GET /cis/{id}/relationships", "GET", f"{base}/relationships", None),
        ("GET /cis/{id}/history", "GET", f"{base}/history", None),
        ("GET /cis/{id}/contacts/history", "GET", f"{base}/contacts/history", None),
        ("GET /cis/{id}/notes", "GET", f"{base}/notes", None),
        ("GET /classes/{code}/attributes", "GET", "/classes/server/attributes", None),
        ("GET /classes/{code}/relationship-rules", "GET", "/classes/server/relationship-rules", None),
    ]
    page: Page = [[("GET /cis/{id}", "GET", base, None)], parts]
    if rng.random() < 0.33:
        page.append(
            [
                ("GET /cis/{id}/impact", "GET", f"{base}/impact", None),
                ("GET /cis/{id}/graph", "GET", f"{base}/graph", None),
                ("GET /cis/{id}/vulnerabilities", "GET", f"{base}/vulnerabilities", None),
            ]
        )
    return page


def _list(rng: random.Random, ctx: Context) -> Page:
    """The list page: the classes and the first page of items together, then sometimes a typed filter or a search."""
    word = f"demo-big-{rng.choice(['srv', 'vm', 'db', 'app', 'sw'])}-0{rng.randint(0, 9)}"
    page: Page = [[("GET /classes", "GET", "/classes", None), ("GET /cis?q=", "GET", f"/cis?q={word}&limit=50", None)]]
    if rng.random() < 0.3:
        cls = rng.choice(["server", "virtual_machine", "database_instance", "application"])
        where = {"field": "name", "op": "contains", "value": f"-0{rng.randint(0, 9)}"}
        body = {"query": {"class": cls, "where": where, "columns": ["name"]}, "limit": 50}
        page.append([("POST /search/cis", "POST", "/search/cis", body)])
    return page


def _home(rng: random.Random, ctx: Context) -> Page:
    return [
        [
            ("GET /home/attention", "GET", "/home/attention", None),
            ("GET /home/todo", "GET", "/home/todo", None),
            ("GET /home/changes", "GET", "/home/changes", None),
        ]
    ]


def _vulnerabilities(rng: random.Random, ctx: Context) -> Page:
    """The list of CVEs: the ranked list, the trend and the feeds together."""
    return [
        [
            ("GET /vulnerabilities", "GET", "/vulnerabilities?limit=50", None),
            ("GET /vulnerabilities/trend", "GET", "/vulnerabilities/trend", None),
            ("GET /feeds", "GET", "/feeds", None),
        ]
    ]


def _cve(rng: random.Random, ctx: Context) -> Page:
    """One CVE: its detail and the first page of its exposed items together."""
    code = rng.choice(ctx.cves)
    return [
        [
            ("GET /vulnerabilities/detail", "GET", f"/vulnerabilities/detail?id={code}", None),
            ("GET /vulnerabilities/exposed", "GET", f"/vulnerabilities/exposed?id={code}&limit=50", None),
        ]
    ]


def _write(rng: random.Random, ctx: Context) -> Page:
    kind = rng.choice(["note", "note", "change", "create"])
    if kind == "note":
        return [[("POST /cis/{id}/notes", "POST", f"/cis/{rng.choice(ctx.ids)}/notes", {"body": "load test note"})]]
    if kind == "change":
        body = {"criticality": rng.choice(["critical", "high", "medium", "low"])}
        return [[("PATCH /cis/{id}", "PATCH", f"/cis/{rng.choice(ctx.ids)}", body)]]
    return [[("POST /cis", "POST", "/cis", {"class": "server", "name": f"load-{rng.getrandbits(48):x}"})]]


# The mixes, in pages. "daily": a working day, about 94 reads for 6 writes (by page). "cve": the day a new CVE drops,
# everyone reads the CVE pages. Heavy reports (single points of failure, impact of a datacenter) are in no mix:
# see docs/sizing.md.
MIXES = {
    "daily": [
        PageKind("item page", 55, _item),
        PageKind("list page", 20, _list),
        PageKind("home page", 12, _home),
        PageKind("CVE list page", 4, _vulnerabilities),
        PageKind("CVE page", 3, _cve),
        PageKind("write", 6, _write),
    ],
    "cve": [
        PageKind("CVE list page", 40, _vulnerabilities),
        PageKind("CVE page", 40, _cve),
        PageKind("item page", 20, _item),
    ],
}
# For the checks: every kind of page of every mix.
PAGES = {k.name: k for mix in MIXES.values() for k in mix}


def percentile(sorted_values: list[float], share: float) -> float:
    """The value below which `share` (0 to 1) of the sorted values fall (nearest rank)."""
    if not sorted_values:
        return 0.0
    rank = math.ceil(share * len(sorted_values))
    return sorted_values[max(rank, 1) - 1]


@dataclass
class Stats:
    """What one route got: the time of each good answer (2xx) and the count of the others, by status (0: no answer)."""

    seconds: list[float] = field(default_factory=list)
    failed: dict[int, int] = field(default_factory=dict)

    @property
    def errors(self) -> int:
        return sum(self.failed.values())


def _row(name: str, s: Stats) -> str:
    v = sorted(s.seconds)
    return (
        f"{name:40} {len(v):>7} "
        f"{percentile(v, 0.5) * 1000:>8.1f} {percentile(v, 0.95) * 1000:>8.1f} {percentile(v, 0.99) * 1000:>8.1f}"
    )


def summary(stats: dict[str, Stats], elapsed: float, pages: dict[str, Stats] | None = None) -> list[str]:
    """The report. Percentiles (ms) are of good answers only. Errors are printed apart, never in the percentiles."""
    head = f"{'':40} {'good':>7} {'p50 ms':>8} {'p95 ms':>8} {'p99 ms':>8}"
    lines = ["Requests (good answers only; the clock runs from the send to the end of the answer)", head]
    total = Stats()
    for name, s in sorted(stats.items()):
        total.seconds += s.seconds
        lines.append(_row(name, s))
        for status, n in s.failed.items():
            total.failed[status] = total.failed.get(status, 0) + n
    lines.append(_row("all", total))
    lines.append(f"{len(total.seconds) / elapsed:.1f} good requests per second over {elapsed:.1f} s")
    if pages:
        lines += ["", "Pages (time from the first request to the last answer of the burst, good pages only)", head]
        lines += [_row(name, s) for name, s in sorted(pages.items())]
    lines.append("")
    if total.errors:
        lines.append(f"ERRORS: {total.errors} (status 0 means no answer)")
        for name, s in sorted(stats.items()):
            if s.failed:
                lines.append(f"  {name}: " + ", ".join(f"status {k}: {n}" for k, n in sorted(s.failed.items())))
    else:
        lines.append("ERRORS: 0")
    lines.append("A slow answer delays the next page of that person, so under overload these percentiles are too low.")
    return lines


_CLOSED = (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError)


def call(conn: http.client.HTTPConnection, method: str, path: str, body: object | None) -> int:
    """One request on a kept-open connection; the status code (0 when there is no answer).

    A server closes a connection that stayed idle (uvicorn after 5 s). Then, and only then, the request is sent
    once more on a new connection: a connection that was open and closed before any answer. A failed answer (a
    status, a time out) is never sent again."""
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"} if data else {}
    for attempt in (1, 2):
        was_open = conn.sock is not None
        try:
            conn.request(method, path, body=data, headers=headers)
            response = conn.getresponse()
            response.read()
            return response.status
        except _CLOSED:
            conn.close()
            if not was_open or attempt == 2:
                return 0
        except OSError, http.client.HTTPException:
            conn.close()  # the next request opens a new connection
            return 0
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


def pick_cves(host: str, port: int) -> list[str]:
    """Codes of open CVEs, from the ranked list (empty when the data holds none)."""
    conn = http.client.HTTPConnection(host, port, timeout=60)
    conn.request("GET", "/vulnerabilities?limit=200")
    reply = json.loads(conn.getresponse().read())
    conn.close()
    return [item["code"] for item in reply.get("items", [])]


def play_page(conns: list[http.client.HTTPConnection], page: Page, record: Callable[[str, float, int], None]) -> bool:
    """Send the steps of a page: one after the other, the requests of a step together. True when all were good."""
    good = True

    def one(n: int, req: Req) -> None:
        nonlocal good
        name, method, path, body = req
        start = time.perf_counter()
        status = call(conns[n], method, path, body)
        record(name, time.perf_counter() - start, status)
        good = good and 200 <= status < 300

    for step in page:
        if len(step) == 1:
            one(0, step[0])
            continue
        threads = [threading.Thread(target=one, args=(n, req)) for n, req in enumerate(step)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    return good


def user(
    host: str,
    port: int,
    ctx: Context,
    mix: list[PageKind],
    seed: int,
    think: float,
    stop: float,
    stats: dict[str, Stats],
    pages: dict[str, Stats],
    lock: threading.Lock,
) -> None:
    """One person: opens a page (a burst of requests), reads for `think` seconds on average, until `stop`."""
    rng = random.Random(seed)
    conns = [http.client.HTTPConnection(host, port, timeout=60) for _ in range(6)]
    weights = [k.weight for k in mix]

    def record(name: str, took: float, status: int) -> None:
        with lock:
            s = stats.setdefault(name, Stats())
            if 200 <= status < 300:
                s.seconds.append(took)
            else:
                s.failed[status] = s.failed.get(status, 0) + 1

    time.sleep(rng.random() * think)  # spread the start
    while time.monotonic() < stop:
        kind = rng.choices(mix, weights)[0]
        start = time.perf_counter()
        good = play_page(conns, kind.build(rng, ctx), record)
        if good:
            with lock:
                pages.setdefault(kind.name, Stats()).seconds.append(time.perf_counter() - start)
        time.sleep(max(0.0, min(think * (0.5 + rng.random()), stop - time.monotonic())))  # never past `stop`
    for c in conns:
        c.close()


def run(url: str, users: int, duration: float, think: float, mix: str = "daily") -> list[str]:
    """Play `users` people for `duration` seconds; the report lines."""
    parts = urlsplit(url)
    host, port = parts.hostname or "127.0.0.1", parts.port or 80
    ctx = Context(pick_ids(host, port, 1000), pick_cves(host, port))
    if mix == "cve" and not ctx.cves:
        raise SystemExit("no open CVE: load CVE data first (see docs/sizing.md)")
    kinds = [k for k in MIXES[mix] if ctx.cves or "CVE" not in k.name]
    stats: dict[str, Stats] = {}
    pages: dict[str, Stats] = {}
    lock = threading.Lock()
    begin = time.monotonic()
    stop = begin + duration
    threads = [
        threading.Thread(target=user, args=(host, port, ctx, kinds, n, think, stop, stats, pages, lock))
        for n in range(users)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return summary(stats, time.monotonic() - begin, pages)


def raise_file_limit(users: int) -> None:
    """Each person keeps up to 6 connections open: stop with a clear message if the process cannot hold them."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    need = users * 6 + 50
    if soft < need:
        soft = need if hard == resource.RLIM_INFINITY else min(hard, need)
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
    if soft < need:
        raise SystemExit(f"open files limit is {soft}, {users} users need {need}: raise it (ulimit -n {need})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:8080", help="the API, without a sign-in (open mode)")
    parser.add_argument("--users", type=int, default=300)
    parser.add_argument("--duration", type=float, default=60, help="seconds")
    parser.add_argument("--think", type=float, default=30, help="mean reading time of a person after a page, seconds")
    parser.add_argument("--mix", choices=sorted(MIXES), default="daily")
    args = parser.parse_args()
    raise_file_limit(args.users)
    print("\n".join(run(args.url, args.users, args.duration, args.think, args.mix)))


if __name__ == "__main__":
    main()
