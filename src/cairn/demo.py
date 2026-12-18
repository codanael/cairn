"""Load the fictional demo estate: `python -m cairn.demo` (run it after `python -m cairn.migrate`).

`python -m cairn.demo --showcase` also loads the showcase part (`demo_showcase.sql`, then `cairn.demo_showcase`):
more items of every kind, sync sources and runs, CVE feeds, SBOMs and exposures, saved searches. It is what the
demo data Job of the Helm chart loads, so that every screen has something to show.

`python -m cairn.demo --large` also loads a large estate of about 5,000 CIs (`demo_large.sql`, names start with
`demo-big-`), for query plan checks on realistic volumes (docs/data-access.md rule 7).

`python -m cairn.demo --scale` loads the goal size instead (docs/sizing.md): 50,000 items (`demo_scale.sql`), 1,000,000
library versions and 1,000,000 "application holds library" lines, and 100,000 CVEs (`demo_scale_vuln.sql`), then
runs the match. `--scale-param name=value` changes a size (see `SCALE_DEFAULTS`). It excludes `--large`.

Each SQL file runs in one transaction. Running it again adds nothing: what exists is skipped. The exception is
`--scale`: it refuses to run on a database that already holds `demo-big-*` items (a second `--scale`, or after
`--large`); use an empty database.
It refuses to run on a database that holds real CIs (any CI whose name does not start with `demo-`), so a
wrong Helm value cannot mix fake data into a real CMDB.
"""

import argparse
import logging
import sys
from pathlib import Path

import psycopg

from cairn import demo_showcase
from cairn.config import ConfigError, Settings
from cairn.telemetry import JsonFormatter, Telemetry

log = logging.getLogger("cairn.demo")

DEMO_SQL = Path(__file__).parent / "demo_data.sql"
LARGE_SQL = Path(__file__).parent / "demo_large.sql"
SHOWCASE_SQL = Path(__file__).parent / "demo_showcase.sql"
SCALE_SQL = Path(__file__).parent / "demo_scale.sql"
SCALE_VULN_SQL = Path(__file__).parent / "demo_scale_vuln.sql"
SCALE_UPGRADE_SQL = Path(__file__).parent / "demo_scale_upgrade.sql"

# Sizes of the scale seed; each is a `demo.scale_<name>` setting read by the two SQL files.
SCALE_DEFAULTS = {
    "items": 50000,
    "apps": 3000,
    "packages": 100000,
    "versions_per": 10,
    "list_items": 333,
    "cves": 100000,
    "cves_estate": 20000,
    "filler_ranges": 2,
}


class RealDataError(RuntimeError):
    """The database holds CIs that are not demo data."""


class AlreadyLoadedError(RuntimeError):
    """The scale seed cannot be loaded over `demo-big-*` items that exist."""


def check_demo_only(conn: psycopg.Connection) -> None:
    """Raise `RealDataError` when the database holds a CI that is not demo data (call it before any change)."""
    real = _scalar(conn, b"select count(*) from cmdb.ci where name not like 'demo-%' and deleted_at is null")
    if real:
        raise RealDataError(f"the database holds {real} CIs that are not demo data; demo data not loaded")


def load(
    database_url: str,
    large: bool = False,
    showcase: bool = False,
    telemetry: Telemetry | None = None,
    scale: dict[str, int] | None = None,
) -> int:
    """Insert the demo CIs and relationships that are missing; return how many CIs this call created.

    With `large`, the large estate (about 5,000 more CIs) is loaded too, in its own transaction. With `showcase`, the
    showcase part: its items in one transaction, then the steps of `cairn.demo_showcase` (through the API). With
    `scale` (sizes over `SCALE_DEFAULTS`), the scale seed, its match and `analyze`, each in its own transaction.
    """
    with psycopg.connect(database_url) as conn:
        check_demo_only(conn)
        if scale is not None and _scalar(conn, b"select count(*) from cmdb.ci where name like 'demo-big-%'"):
            raise AlreadyLoadedError(
                "the database already holds demo-big-* items (a scale or large load); "
                "--scale needs a database without them: create an empty one and run it there"
            )
        before = _count(conn)
        conn.execute(DEMO_SQL.read_text(encoding="utf-8").encode())
        conn.commit()
        if showcase:
            conn.execute(SHOWCASE_SQL.read_text(encoding="utf-8").encode())
            conn.commit()
        if large:
            conn.execute(LARGE_SQL.read_text(encoding="utf-8").encode())
            conn.commit()
        if scale is not None:
            load_scale(conn, {**SCALE_DEFAULTS, **scale})
        created = _count(conn) - before
    if showcase:
        added = demo_showcase.load(database_url, telemetry)
        log.info("demo showcase loaded", extra={"added": dict(added)})
        with psycopg.connect(database_url) as conn:
            created = _count(conn) - before
    return created


def load_scale(conn: psycopg.Connection, sizes: dict[str, int]) -> None:
    """Load the estate, then the libraries and CVEs, then match them and refresh the statistics."""
    for path in (SCALE_SQL, SCALE_VULN_SQL):
        for name, value in sizes.items():
            conn.execute("select set_config(%s, %s, false)", (f"demo.scale_{name}", str(value)))
        conn.execute(path.read_text(encoding="utf-8").encode())
        conn.commit()
        log.info("scale seed part loaded", extra={"file": path.name})
    conn.execute("analyze")
    conn.commit()
    match_all(conn)


def upgrade_scale(conn: psycopg.Connection, lists_pct: int, items_pct: int = 80) -> None:
    """One upgrade run on the loaded scale seed (`demo_scale_upgrade.sql`), then the match again."""
    check_demo_only(conn)
    conn.execute("select set_config('demo.scale_upgrade_lists_pct', %s, false)", (str(lists_pct),))
    conn.execute("select set_config('demo.scale_upgrade_items_pct', %s, false)", (str(items_pct),))
    conn.execute(SCALE_UPGRADE_SQL.read_text(encoding="utf-8").encode())
    conn.commit()
    match_all(conn)


def match_all(conn: psycopg.Connection) -> None:
    """Run the match job and the steps after it in SQL, as the job does (src/cairn/vuln/jobs.py)."""
    conn.execute("select vuln.start_match()")
    conn.execute("select vuln.run_match(true)")
    conn.commit()
    conn.execute("analyze vuln.exposure, vuln.version_match")
    while _scalar(conn, b"select vuln.refresh_reach('-infinity'::timestamptz, 5000)"):
        conn.commit()
    conn.commit()
    conn.execute("analyze vuln.ci_reach")
    conn.execute("select vuln.snapshot(current_date)")
    conn.commit()


def _count(conn: psycopg.Connection) -> int:
    return _scalar(conn, b"select count(*) from cmdb.ci where name like 'demo-%' and deleted_at is null")


def _scalar(conn: psycopg.Connection, query: bytes) -> int:
    row = conn.execute(query).fetchone()
    if row is None:
        raise RuntimeError("count(*) returned no row")
    return int(row[0])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m cairn.demo", description="Load the fictional demo estate.")
    parser.add_argument(
        "--large", action="store_true", help="also load the large estate (about 5,000 CIs) for query plan checks"
    )
    parser.add_argument(
        "--showcase",
        action="store_true",
        help="also load the showcase: items of every kind, sync runs, CVE feeds and SBOMs, saved searches",
    )
    parser.add_argument("--scale", action="store_true", help="load the goal size: 50,000 items, 1M libraries, CVEs")
    parser.add_argument(
        "--scale-param", action="append", default=[], metavar="NAME=N", help="change a scale size, e.g. items=5000"
    )
    parser.add_argument(
        "--scale-upgrade", type=int, metavar="PCT", help="only run an upgrade run on PCT percent of the scale lists"
    )
    args = parser.parse_args(argv)
    if args.scale_upgrade is not None:
        with psycopg.connect(Settings.from_env().database_url) as conn:
            try:
                upgrade_scale(conn, args.scale_upgrade)
            except RealDataError as exc:
                log.error("%s", exc)
                return 3
        return 0
    if args.scale and args.large:
        parser.error("--scale and --large exclude each other: both use the names demo-big-*")
    scale = {k: int(v) for k, _, v in (p.partition("=") for p in args.scale_param)}
    if not set(scale) <= set(SCALE_DEFAULTS):
        parser.error(f"--scale-param names are {', '.join(SCALE_DEFAULTS)}")
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JsonFormatter())
        log.addHandler(handler)
        log.propagate = False
        log.error("%s", exc)
        return 2
    telemetry = Telemetry.create(settings)
    try:
        with telemetry.tracer_provider.get_tracer("cairn.demo").start_as_current_span("demo data") as span:
            try:
                created = load(
                    settings.database_url,
                    large=args.large,
                    showcase=args.showcase,
                    telemetry=telemetry,
                    scale=scale if args.scale else None,
                )
            except (RealDataError, AlreadyLoadedError) as exc:
                log.error("%s", exc)
                return 3
            span.set_attribute("cairn.demo.created", created)
            span.set_attribute("cairn.demo.large", args.large)
            span.set_attribute("cairn.demo.showcase", args.showcase)
            log.info("demo data loaded: %d new CIs", created)
    finally:
        telemetry.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
