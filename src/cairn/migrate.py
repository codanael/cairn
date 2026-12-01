"""Apply pending versioned SQL migrations: `python -m cairn.migrate`.

Files are `migrations/<version>_<name>.sql`, applied in version order. Each file runs in its own
transaction together with its bookkeeping row, after taking a PostgreSQL advisory lock, so two copies
started at the same time apply every migration exactly once and a failed file leaves nothing behind.
"""

import logging
import re
import sys
from pathlib import Path

import psycopg
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode, Tracer

from cairn.config import ConfigError, Settings
from cairn.telemetry import JsonFormatter, Telemetry

log = logging.getLogger("cairn.migrate")

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_LOCK_KEY = 0x43414952  # "CAIR": one lock for the whole migration run
_NAME = re.compile(r"^(\d{4,})_[a-z0-9_]+\.sql$")

_BOOKKEEPING = """
create table if not exists public.schema_migration (
    version    text primary key,
    applied_at timestamptz not null default now()
)
"""


def discover(directory: Path = MIGRATIONS_DIR) -> list[tuple[str, Path]]:
    """Return (version, file) pairs in version order; reject files that break the naming rule."""
    found: list[tuple[str, Path]] = []
    for path in sorted(directory.glob("*.sql")):
        match = _NAME.match(path.name)
        if match is None:
            raise ValueError(f"bad migration file name: {path.name} (want 0001_some_name.sql)")
        found.append((match.group(1), path))
    versions = [v for v, _ in found]
    if len(set(versions)) != len(versions):
        raise ValueError("two migrations share a version")
    return found


def migrate(database_url: str, directory: Path = MIGRATIONS_DIR, tracer: Tracer | None = None) -> list[str]:
    """Apply pending migrations; return the versions applied by this call (empty on a second run).

    With a `tracer`, each migration file runs in its own span (file name only: no SQL text, no secrets).
    """
    migrations = discover(directory)
    tracer = tracer or trace.get_tracer("cairn.migrate")
    applied_now: list[str] = []
    with psycopg.connect(database_url, autocommit=True) as conn:
        # Session-level lock: a second copy waits here until the first finished, then finds nothing to do.
        conn.execute("select pg_advisory_lock(%s)", (_LOCK_KEY,))
        try:
            conn.execute(_BOOKKEEPING)
            done = {row[0] for row in conn.execute("select version from public.schema_migration")}
            for version, path in migrations:
                if version in done:
                    continue
                with tracer.start_as_current_span("postgresql migration") as span:
                    span.set_attribute("db.system.name", "postgresql")
                    span.set_attribute("cairn.migration.file", path.name)
                    try:
                        with conn.transaction():
                            conn.execute(path.read_text(encoding="utf-8").encode())
                            conn.execute("insert into public.schema_migration (version) values (%s)", (version,))
                    except Exception:
                        span.set_status(Status(StatusCode.ERROR))
                        raise
                log.info("applied migration %s", path.name)
                applied_now.append(version)
        finally:
            conn.execute("select pg_advisory_unlock(%s)", (_LOCK_KEY,))
    return applied_now


def main() -> int:
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        # No settings, so no telemetry yet: still log one JSON line, as the API does.
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JsonFormatter())
        log.addHandler(handler)
        log.propagate = False
        log.error("%s", exc)
        return 2
    telemetry = Telemetry.create(settings)  # same JSON logs, and the same OTLP export, as the API
    try:
        with telemetry.tracer_provider.get_tracer("cairn.migrate").start_as_current_span("migrate") as span:
            applied = migrate(settings.database_url, tracer=telemetry.tracer_provider.get_tracer("cairn.migrate"))
            span.set_attribute("cairn.migration.applied", len(applied))
            log.info("migrations applied: %d", len(applied))
    finally:
        telemetry.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
