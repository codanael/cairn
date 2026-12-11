"""Load the fictional demo estate: `python -m cairn.demo` (run it after `python -m cairn.migrate`).

`python -m cairn.demo --showcase` also loads the showcase part (`demo_showcase.sql`, then `cairn.demo_showcase`):
more items of every kind, sync sources and runs, CVE feeds, SBOMs and exposures, saved searches. It is what the
demo data Job of the Helm chart loads, so that every screen has something to show.

`python -m cairn.demo --large` also loads a large estate of about 5,000 CIs (`demo_large.sql`, names start with
`demo-big-`), for query plan checks on realistic volumes (docs/data-access.md rule 7).

Each SQL file runs in one transaction. Running it again adds nothing: what exists is skipped.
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


class RealDataError(RuntimeError):
    """The database holds CIs that are not demo data."""


def load(database_url: str, large: bool = False, showcase: bool = False, telemetry: Telemetry | None = None) -> int:
    """Insert the demo CIs and relationships that are missing; return how many CIs this call created.

    With `large`, the large estate (about 5,000 more CIs) is loaded too, in its own transaction. With `showcase`, the
    showcase part: its items in one transaction, then the steps of `cairn.demo_showcase` (through the API).
    """
    with psycopg.connect(database_url) as conn:
        real = _scalar(conn, b"select count(*) from cmdb.ci where name not like 'demo-%' and deleted_at is null")
        if real:
            raise RealDataError(f"the database holds {real} CIs that are not demo data; demo data not loaded")
        before = _count(conn)
        conn.execute(DEMO_SQL.read_text(encoding="utf-8").encode())
        conn.commit()
        if showcase:
            conn.execute(SHOWCASE_SQL.read_text(encoding="utf-8").encode())
            conn.commit()
        if large:
            conn.execute(LARGE_SQL.read_text(encoding="utf-8").encode())
            conn.commit()
        created = _count(conn) - before
    if showcase:
        added = demo_showcase.load(database_url, telemetry)
        log.info("demo showcase loaded", extra={"added": dict(added)})
        with psycopg.connect(database_url) as conn:
            created = _count(conn) - before
    return created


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
    args = parser.parse_args(argv)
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
                created = load(settings.database_url, large=args.large, showcase=args.showcase, telemetry=telemetry)
            except RealDataError as exc:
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
