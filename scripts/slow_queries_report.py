#!/usr/bin/env python3
"""Report of the slowest screens on a database that holds the scale seed (`python -m cairn.demo --scale`).

It asks the API what each screen asks, in the same process (no network between the report and the API), signed in as
an administrator and as a product owner who owns a few applications, so that row-level security is on for the second
(open mode skips it). For each route it prints the time (p50 and p95 of the timed runs), the pages read (shared
buffers hit + read), the table rows read against the rows the statements returned, and, for the slowest, the plans that
auto_explain wrote to the PostgreSQL log.

It needs a superuser connection (for `pg_stat_statements`), PostgreSQL started with
`shared_preload_libraries = 'pg_stat_statements,auto_explain'`, `compute_query_id = on`, `auto_explain.log_min_duration`,
`auto_explain.log_nested_statements = on`, `auto_explain.log_analyze` and `auto_explain.log_buffers` (the plans are left
out when `--plan-log` is not given). It changes the database: it turns row-level checks on, adds one grant, and with
`--sboms` uploads four SBOMs. Never run it on real data. Run `analyze` before. Takes some minutes; run it again at each
review (docs/sizing.md). Not part of `make check`.

    CAIRN_DATABASE_URL=postgresql://postgres:pw@localhost:5432/cairn python3 scripts/slow_queries_report.py \\
        --plan-log /var/log/postgresql/pg.log --sboms
"""

import argparse
import asyncio
import gzip
import math
import os
import re
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from cairn.app import create_app  # noqa: E402
from cairn.config import Settings  # noqa: E402
from cairn.demo import check_demo_only  # noqa: E402
from test_auth import FakeIssuer, TestKey, call, claims, mint  # noqa: E402

LIMIT_S = 300.0  # a single request stops here and is reported as "did not end"
SLOW_S = 10.0  # a first run slower than this is not repeated more than twice


@dataclass
class Route:
    name: str
    method: str
    path: str
    body: object = None


@dataclass
class Result:
    persona: str
    route: Route
    status: int = 0
    times: list[float] = field(default_factory=list)
    ended: bool = True
    calls: int = 0  # statements the API sent (top level)
    nested: int = 0  # statements run inside functions (a call of a helper function counts here)
    pages: int = 0
    disk_pages: int = 0
    rows_read: int = 0
    rows_returned: int = 0
    db_ms: float = 0.0
    plans: list[str] = field(default_factory=list)

    def pct(self, share: float) -> float:
        values = sorted(self.times)
        return values[min(len(values) - 1, math.ceil(share * len(values)) - 1)] if values else float("nan")


class Stats:
    """The counters of PostgreSQL around one route: pg_stat_statements and the table statistics."""

    def __init__(self, conn: psycopg.Connection, plan_log: Path | None) -> None:
        self.conn, self.plan_log, self.offset = conn, plan_log, 0

    def start(self) -> None:
        self.conn.execute("select pg_stat_statements_reset()")
        self.conn.execute("select pg_stat_force_next_flush()")
        self.offset = self.plan_log.stat().st_size if self.plan_log else 0
        self.tuples = self._tuples()

    def _tuples(self) -> int:
        row = self.conn.execute(
            "select coalesce(sum(seq_tup_read + coalesce(idx_tup_fetch, 0)), 0)::bigint from pg_stat_user_tables"
        ).fetchone()
        return int(row[0]) if row else 0

    def stop(self, result: Result) -> None:
        # The statistics of idle connections reach the shared counters after about a second.
        time.sleep(1.5)
        row = self.conn.execute(
            "select coalesce(sum(calls) filter (where toplevel), 0)::bigint,"
            " coalesce(sum(calls) filter (where not toplevel), 0)::bigint,"
            " coalesce(sum(shared_blks_hit + shared_blks_read) filter (where toplevel), 0)::bigint,"
            " coalesce(sum(shared_blks_read) filter (where toplevel), 0)::bigint,"
            " coalesce(sum(rows) filter (where toplevel), 0)::bigint,"
            " coalesce(sum(total_exec_time) filter (where toplevel), 0)::float8 from pg_stat_statements"
            " where dbid = (select oid from pg_database where datname = current_database())"
            " and query not like '%%pg_stat%%' and query not like 'SET %%'"
        ).fetchone()
        assert row is not None
        result.calls, result.nested, result.pages, result.disk_pages, result.rows_returned, result.db_ms = (
            int(row[0]),
            int(row[1]),
            int(row[2]),
            int(row[3]),
            int(row[4]),
            float(row[5]),
        )
        result.rows_read = self._tuples() - self.tuples
        if self.plan_log:
            with self.plan_log.open("rb") as fh:
                fh.seek(self.offset)
                text = fh.read().decode("utf-8", "replace")
            blocks = re.split(r"\n(?=\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+ \S+ \[)", text)
            plans = [b for b in blocks if "plan:" in b]
            result.plans = sorted(plans, key=_duration, reverse=True)[:2]


def _duration(block: str) -> float:
    found = re.search(r"duration: ([\d.]+) ms", block)
    return float(found.group(1)) if found else 0.0


type Api = Callable[..., Awaitable[object]]


async def measure(
    app: object, stats: Stats, persona: str, token: str, route: Route, runs: int, ids: dict[str, str]
) -> Result:
    result = Result(persona, route)

    async def one() -> tuple[int, float]:
        t = time.perf_counter()
        answer = await asyncio.wait_for(
            call(app, route.method, route.path, token=token, body=route.body),  # type: ignore[arg-type]
            LIMIT_S,
        )
        return answer.status, time.perf_counter() - t

    stats.start()
    try:
        result.status, first = await one()
    except TimeoutError:
        result.ended = False
        return result
    stats.stop(result)
    result.times.append(first)
    for _ in range(runs - 1 if first < SLOW_S else 1):
        try:
            _, t = await one()
        except TimeoutError:
            result.ended = False
            break
        result.times.append(t)
    return result


def routes(ids: dict[str, str]) -> list[Route]:
    """Every list, item page, dashboard, search, report and CVE screen, one route each (a screen asks several)."""
    r: list[Route] = [
        Route("home attention", "GET", "/home/attention"),
        Route("home todo", "GET", "/home/todo"),
        Route("home changes", "GET", "/home/changes"),
        Route("class list", "GET", "/classes"),
        Route("item list, search by name", "GET", "/cis?q=demo-big-srv-0&limit=50"),
        Route("item list, class server", "GET", "/cis?class=server&limit=50"),
        Route("item list, class virtual_machine", "GET", "/cis?class=virtual_machine&limit=50"),
        Route("item list, criticality critical", "GET", "/cis?criticality=critical&limit=50"),
        Route("item list, no filter, second page", "GET", "/cis?limit=50&offset=50"),
        Route(
            "search, name contains",
            "POST",
            "/search/cis",
            {
                "query": {
                    "class": "virtual_machine",
                    "where": {"field": "name", "op": "contains", "value": "-0001"},
                    "columns": ["name"],
                },
                "limit": 50,
            },
        ),
        Route("dashboards", "GET", "/dashboards"),
        Route("saved queries", "GET", "/saved-queries"),
        Route("location tree", "GET", "/locations/tree"),
        Route("organization tree", "GET", "/organizations/tree"),
        Route("people", "GET", "/people?limit=50"),
        Route("teams", "GET", "/teams?limit=50"),
        Route("quality summary", "GET", "/quality/summary"),
        Route("quality rules", "GET", "/quality-rules"),
        Route("report: single points of failure", "GET", "/reports/single-points-of-failure"),
        Route("report: end of support", "GET", "/reports/end-of-support?within_days=365&limit=50"),
        Route("report: duplicates", "GET", "/reports/duplicates?class=server&limit=50"),
        Route("software list", "GET", "/software?limit=50"),
        Route("software list, search", "GET", "/software?q=org.demo.core&limit=50"),
        Route("CVE list", "GET", "/vulnerabilities?limit=50"),
        Route("CVE list, critical", "GET", "/vulnerabilities?severity=critical&limit=50"),
        Route("CVE trend", "GET", "/vulnerabilities/trend"),
        Route("feeds", "GET", "/feeds"),
        Route("patches", "GET", "/patches?limit=50"),
        Route("CVE page: detail, most exposed", "GET", f"/vulnerabilities/detail?id={ids['cve_top']}"),
        Route("CVE page: exposed items, most exposed", "GET", f"/vulnerabilities/exposed?id={ids['cve_top']}&limit=50"),
        Route("CVE page: detail, middle", "GET", f"/vulnerabilities/detail?id={ids['cve_mid']}"),
        Route("CVE page: exposed items, middle", "GET", f"/vulnerabilities/exposed?id={ids['cve_mid']}&limit=50"),
    ]
    for kind in ("datacenter", "server", "vm", "app", "inst", "svc"):
        i = ids.get(kind)
        if not i:
            continue
        for part in ("", "/relationships", "/impact", "/graph", "/vulnerabilities", "/dependencies", "/software"):
            r.append(Route(f"item page {kind}: {part or 'item'}", "GET", f"/cis/{i}{part}"))
    return r


async def setup(app: object, admin: str, ids: dict[str, str], conn: psycopg.Connection) -> dict[str, str]:
    """Ids of sample items and CVEs; row-level checks on; a write grant for the product owner on its team."""

    async def get(path: str) -> object:
        answer = await call(app, "GET", path, token=admin)  # type: ignore[arg-type]
        assert answer.status == 200, (path, answer.status, answer.body)
        return answer.body

    def first(sql: str) -> str:
        row = conn.execute(sql.encode()).fetchone()
        return str(row[0]) if row else ""

    by_class = (
        "select c.id from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id where k.code = '{}' and c.deleted_at is null"
        " and c.name like 'demo-big-%' order by c.name offset {} limit 1"
    )
    ids["datacenter"] = first(by_class.format("datacenter", 0))
    ids["server"] = first(by_class.format("server", 100))
    ids["vm"] = first(by_class.format("virtual_machine", 1000))
    ids["app"] = first(by_class.format("application", 0))
    ids["inst"] = first(by_class.format("application_instance", 0))
    ids["svc"] = first(by_class.format("business_service", 0))
    ids["cve_top"] = first(
        "select v.code from vuln.vulnerability v join vuln.exposure e on e.vuln_id = v.id group by v.code"
        " order by count(*) desc limit 1"
    )
    ids["cve_mid"] = first(
        "select code from (select v.code, row_number() over (order by count(*) desc) as rn from vuln.vulnerability v"
        " join vuln.exposure e on e.vuln_id = v.id group by v.code) t order by rn offset 2000 limit 1"
    )
    po_party = first("select id from party.party where keycloak_subject = 'demo-sub-po'")
    po_org = first("select id from party.party where kind = 'organization' and name = 'demo-org-team-po'")
    if po_party and po_org:
        answer = await call(
            app,
            "POST",
            "/grants",
            token=admin,
            body={"organization_id": po_org, "level": "write", "party_id": po_party},  # type: ignore[arg-type]
        )
        assert answer.status in (200, 201, 409), answer.body  # 409: the grant exists from an earlier run
    for path in ("/write-scope", "/read-scope"):
        answer = await call(app, "PUT", path, token=admin, body={"checked": True})  # type: ignore[arg-type]
        assert answer.status == 200, answer.body
    return ids


async def import_sboms(app: object, admin: str, conn: psycopg.Connection, out: list[str]) -> None:
    """Upload the four real SBOMs through the normal route, to four test instances picked at random (a second import of the same file is a no-op)."""
    rows = conn.execute(
        b"select c.id from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id and k.code = 'application_instance'"
        b" where c.name like 'demo-big-app-%-test' and c.deleted_at is null order by md5(c.name || clock_timestamp()::text) limit 4"
    ).fetchall()
    out += [
        "",
        "| SBOM | size (MiB) | status | seconds | components | not identified |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for (ci_id,), name in zip(rows, ("cairn", "keycloak", "postgres", "lgtm"), strict=False):
        raw = gzip.decompress((ROOT / "tests/data/vuln/real-sboms" / f"{name}.json.gz").read_bytes())
        t = time.perf_counter()
        answer = await call(app, "POST", f"/cis/{ci_id}/sbom", token=admin, body=raw.decode())  # type: ignore[arg-type]
        spent = time.perf_counter() - t
        body = answer.body if isinstance(answer.body, dict) else {}
        out.append(
            f"| {name} | {len(raw) / 1048576:.2f} | {answer.status} | {spent:.2f} | {body.get('item_count', '-')}"
            f" | {body.get('unidentified_count', '-')} |"
        )


def render(results: list[Result], plans: int) -> list[str]:
    lines = [
        "| persona | route | status | p50 s | p95 s | runs | statements | nested calls | pages | from disk | rows read | rows returned |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for x in sorted(results, key=lambda x: x.pct(0.95) if x.ended else math.inf, reverse=True):
        if x.ended:
            lines.append(
                f"| {x.persona} | {x.route.name} | {x.status} | {x.pct(0.5):.3f} | {x.pct(0.95):.3f} | {len(x.times)}"
                f" | {x.calls} | {x.nested} | {x.pages} | {x.disk_pages} | {x.rows_read} | {x.rows_returned} |"
            )
        else:
            lines.append(f"| {x.persona} | {x.route.name} | - | did not end in {LIMIT_S:.0f} s | | | | | | | | |")
    for x in sorted(results, key=lambda x: x.pct(0.95) if x.ended else math.inf, reverse=True)[:plans]:
        for plan in x.plans:
            lines += [
                "",
                f"Plan of the slowest statement of {x.persona} / {x.route.name}:",
                "```",
                *plan.splitlines()[:60],
                "```",
            ]
    return lines


async def main_async(args: argparse.Namespace) -> list[str]:
    url = os.environ["CAIRN_DATABASE_URL"]
    key = TestKey.make("report-key")
    issuer = FakeIssuer([key])
    settings = Settings(
        database_url=url,
        auth_mode="oidc",
        oidc_issuer="https://sso.example.test/realms/cairn",
        oidc_audience="cairn",
        oidc_client_id="cairn-ui",
    )
    app = create_app(settings, None, http_get=issuer.get)

    def token(user: str, sub: str, *roles: str) -> str:
        return mint(key, claims(exp=int(time.time()) + 86400, realm_access={"roles": list(roles)}, preferred_username=user, sub=sub))

    admin, owner = token("admin", "sub-admin", "admin"), token("demo-person-po", "demo-sub-po", "product-owner")
    out: list[str] = []
    with psycopg.connect(url, autocommit=True) as conn:
        check_demo_only(conn)  # before setup(): it turns on checks for the whole installation
        load = os.getloadavg()
        out.append(f"Load average at the start: {load[0]:.1f} {load[1]:.1f} {load[2]:.1f}")
        async with app.router.lifespan_context(app):  # type: ignore[attr-defined]
            scopes: dict[str, bool] = {}
            for path in ("/write-scope", "/read-scope"):
                got = await call(app, "GET", path, token=admin)  # type: ignore[arg-type]
                scopes[path] = isinstance(got.body, dict) and bool(got.body.get("checked"))
            try:
                await run(app, args, admin, owner, conn, out)
            finally:
                for path in ("/read-scope", "/write-scope"):  # reading first: it needs the write check on
                    await call(app, "PUT", path, token=admin, body={"checked": scopes[path]})  # type: ignore[arg-type]
        load = os.getloadavg()
        out.append(f"\nLoad average at the end: {load[0]:.1f} {load[1]:.1f} {load[2]:.1f}")
    return out


async def run(
    app: object, args: argparse.Namespace, admin: str, owner: str, conn: psycopg.Connection, out: list[str]
) -> None:
    ids = await setup(app, admin, {}, conn)
    stats = Stats(conn, args.plan_log)
    results: list[Result] = []
    for persona, tok in () if args.only_sboms else (("administrator", admin), ("product owner", owner)):
        for route in routes(ids):
            results.append(await measure(app, stats, persona, tok, route, args.runs, ids))
            print(f"{persona}: {route.name}: {results[-1].pct(0.95):.3f} s", file=sys.stderr, flush=True)
    out += [] if args.only_sboms else render(results, args.plans)
    if args.sboms or args.only_sboms:
        await import_sboms(app, admin, conn, out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=15, help="timed runs of each route (default 15)")
    parser.add_argument("--plans", type=int, default=8, help="how many of the slowest routes print their plans")
    parser.add_argument("--plan-log", type=Path, help="the PostgreSQL log file that holds the auto_explain plans")
    parser.add_argument("--sboms", action="store_true", help="also import the four real SBOMs and time each")
    parser.add_argument("--only-sboms", action="store_true", help="skip the routes, only import and time the SBOMs")
    args = parser.parse_args()
    print("\n".join(asyncio.run(main_async(args))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
