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

from cairn.config import ConfigError, Settings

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


def migrate(database_url: str, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending migrations; return the versions applied by this call (empty on a second run)."""
    migrations = discover(directory)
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
                with conn.transaction():
                    conn.execute(path.read_text(encoding="utf-8").encode())
                    conn.execute("insert into public.schema_migration (version) values (%s)", (version,))
                log.info("applied migration %s", path.name)
                applied_now.append(version)
        finally:
            conn.execute("select pg_advisory_unlock(%s)", (_LOCK_KEY,))
    return applied_now


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        log.error("%s", exc)
        return 2
    applied = migrate(settings.database_url)
    log.info("migrations applied: %d", len(applied))
    return 0


if __name__ == "__main__":
    sys.exit(main())
