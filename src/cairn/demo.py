"""Load the fictional demo estate: `python -m cairn.demo` (run it after `python -m cairn.migrate`).

One SQL file (`demo_data.sql`) in one transaction. Running it again adds nothing: what exists is skipped.
"""

import logging
import sys
from pathlib import Path

import psycopg

from cairn.config import ConfigError, Settings
from cairn.telemetry import JsonFormatter, Telemetry

log = logging.getLogger("cairn.demo")

DEMO_SQL = Path(__file__).parent / "demo_data.sql"


def load(database_url: str) -> int:
    """Insert the demo CIs and relationships that are missing; return how many CIs this call created."""
    with psycopg.connect(database_url) as conn:
        before = _count(conn)
        conn.execute(DEMO_SQL.read_text(encoding="utf-8").encode())
        return _count(conn) - before


def _count(conn: psycopg.Connection) -> int:
    row = conn.execute(b"select count(*) from cmdb.ci where name like 'demo-%' and deleted_at is null").fetchone()
    if row is None:
        raise RuntimeError("count(*) returned no row")
    return int(row[0])


def main() -> int:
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
            created = load(settings.database_url)
            span.set_attribute("cairn.demo.created", created)
            log.info("demo data loaded: %d new CIs", created)
    finally:
        telemetry.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
