"""Shared fixtures. `postgres` gives tests a throwaway PostgreSQL, no network involved."""

import asyncio
import os
import shutil
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

pytest_plugins = ["docs_guard"]


@dataclass(frozen=True)
class Postgres:
    """A running throwaway server, reachable only through a unix socket."""

    socket_dir: Path
    bin_dir: Path

    def psql(self, sql: str) -> str:
        """Run one SQL statement and return the bare result."""
        out = subprocess.run(
            [
                self.bin_dir / "psql",
                "-h",
                str(self.socket_dir),
                "-d",
                "postgres",
                "-At",
                "-v",
                "ON_ERROR_STOP=1",
                "-c",
                sql,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        return out.stdout.strip()


def in_project_image() -> bool:
    """True inside the project check image, where every tool must be present."""
    return os.environ.get("CAIRN_CHECK_IMAGE") == "1"


def _bin_dir() -> Path | None:
    initdb = shutil.which("initdb", path=os.environ.get("PG_BIN") or None) or shutil.which("initdb")
    return Path(initdb).parent if initdb else None


# The throwaway server of this worker, once a test started it.
_running: list[Postgres] = []


@pytest.fixture(scope="session")
def postgres(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Postgres]:
    bin_dir = _bin_dir()
    if bin_dir is None:
        if in_project_image():
            pytest.fail("PostgreSQL binaries are missing from the check image")
        pytest.skip("PostgreSQL binaries not found (set PG_BIN, or run make check)")
    root = tmp_path_factory.mktemp("pg")
    data, sockets = root / "data", root / "sock"
    sockets.mkdir()
    subprocess.run(
        [bin_dir / "initdb", "-D", str(data), "-A", "trust", "-E", "UTF8", "--no-sync"],
        check=True,
        capture_output=True,
    )
    # Dynamic shared memory in files of the data folder, not in /dev/shm: the check container has a small /dev/shm
    # that other jobs of the shared runner can fill, and parallel queries then fail with "No space left on device".
    options = (
        f"-c listen_addresses='' -c unix_socket_directories={sockets} -c fsync=off -c dynamic_shared_memory_type=mmap"
    )
    subprocess.run(
        [bin_dir / "pg_ctl", "-D", str(data), "-w", "-o", options, "-l", str(root / "log"), "start"],
        check=True,
        capture_output=True,
    )
    server = Postgres(sockets, bin_dir)
    _running.append(server)
    try:
        yield server
    finally:
        _running.remove(server)
        subprocess.run(
            [bin_dir / "pg_ctl", "-D", str(data), "-m", "immediate", "stop"], check=False, capture_output=True
        )


# How long a pool of a test waits for its connections to the throwaway server (see below).
FIRST_CONNECTION_SECONDS = 30.0
# How many connections such a pool opens before the test goes on (at most its max_size): one for a request, one for
# the writer of the API log, one more.
READY_CONNECTIONS = 3


@pytest.fixture(scope="session", autouse=True)
def pools_wait_for_their_first_connection(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """A pool on the throwaway server opens with its connections ready, so no request waits for a new one.

    The API opens its pool without waiting (`/healthz` must answer while PostgreSQL is down), and a request waits
    5 seconds for a connection. On the shared CI host, opening a new connection sometimes takes longer: the host
    stalls for a few seconds, and two runners failed in the same second. The first request of a test app then got
    503 "database unavailable". Here, a pool that points at a server of these tests (a socket under the pytest
    temporary folder) waits up to FIRST_CONNECTION_SECONDS for its first connection before the test goes on. Pools
    that point elsewhere (the dead and hung servers of some tests) are not touched, and if the connection never
    comes, the test goes on as before and sees what the API does. Product code and its timeouts do not change.

    One connection was not enough: a test's second request found it taken by the writer of the API log, the pool
    opened another, that took more than 5 seconds in a stall, and the request got 503 (tests/test_copy_ci.py, on
    2026-12-12). So the pool opens READY_CONNECTIONS (at most its max_size) and waits for them.
    """
    from psycopg_pool import AsyncConnectionPool

    base = str(tmp_path_factory.getbasetemp())
    original = AsyncConnectionPool.open

    async def open_then_wait(self: AsyncConnectionPool, wait: bool = False, timeout: float = 30.0) -> None:
        await original(self, wait=wait, timeout=timeout)
        if wait or base not in self.conninfo or self.min_size < 1:
            return
        ready = min(READY_CONNECTIONS, self.max_size)
        if self.min_size < ready:
            await self.resize(ready, self.max_size)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + FIRST_CONNECTION_SECONDS
        while self.get_stats().get("pool_available", 0) < ready and loop.time() < deadline and not self.closed:
            await asyncio.sleep(0.01)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(AsyncConnectionPool, "open", open_then_wait)
        yield


@pytest.fixture(scope="module", autouse=True)
def databases_are_dropped_after_each_test_file() -> Iterator[None]:
    """Each test file drops the databases it created, so the server holds a few at a time.

    Without this, the databases of a whole run (one or more per test, never dropped) took more than 6 GB.
    """
    yield
    for server in _running:
        names = server.psql(
            # The copy sources below stay for the next test files of this worker.
            "select quote_ident(datname) from pg_database"
            " where not datistemplate and datname not in ('postgres', 'cairn_migrated', 'cairn_large')"
        )
        for name in names.split():
            server.psql(f"drop database {name} with (force)")


def _is_ours(base: str, url: str) -> bool:
    return base in str(conninfo_to_dict(url).get("host", ""))


def _replace_with_copy(url: str, source: str) -> bool:
    """Swap the database of `url` for a copy of `source`, if nothing uses it and it holds nothing; else False."""
    name = str(conninfo_to_dict(url)["dbname"])
    with psycopg.connect(url, autocommit=True) as conn:
        row = conn.execute(
            b"select (select count(*) from pg_class c join pg_namespace n on n.oid = c.relnamespace"
            b"         where n.nspname not like 'pg\\_%' and n.nspname <> 'information_schema')"
            b"     + (select count(*) from pg_stat_activity"
            b"         where datname = current_database() and pid <> pg_backend_pid())"
        ).fetchone()
    if row is None or row[0] != 0:
        return False
    with psycopg.connect(make_conninfo(url, dbname="postgres"), autocommit=True) as conn:
        conn.execute(f'drop database "{name}"'.encode())
        conn.execute(f'create database "{name}" template "{source}" strategy file_copy'.encode())
    return True


@pytest.fixture(scope="session", autouse=True)
def new_databases_are_copies_of_a_migrated_one(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Migrating a new database (60 migrations, ~0.5-1 s) and loading the large demo estate (~10 s) happen once per
    worker; later databases are file copies of those (`create database ... template`).

    Only for the default migrations on an empty database of these tests' server, with no other connection: a test
    that migrates part of the way, with its own folder or tracer, a load with other options, or a database it already
    changed runs the real code. The return values are the real ones.
    """
    from cairn import demo, migrate

    base = str(tmp_path_factory.getbasetemp())
    real_migrate, real_load = migrate.migrate, demo.load
    every_version = [version for version, _ in migrate.discover()]
    large_count: list[int] = []

    def ensure(url: str, template: str, build: Callable[[str], object]) -> None:
        with psycopg.connect(make_conninfo(url, dbname="postgres"), autocommit=True) as conn:
            if conn.execute(b"select 1 from pg_database where datname = %s", (template,)).fetchone():
                return
            source = "cairn_migrated" if template == "cairn_large" else "template1"
            conn.execute(f'create database "{template}" template "{source}"'.encode())
        build(make_conninfo(url, dbname=template))

    def fast_migrate(database_url: str, directory: Path = migrate.MIGRATIONS_DIR, tracer: object = None) -> list[str]:
        if directory != migrate.MIGRATIONS_DIR or tracer is not None or not _is_ours(base, database_url):
            return real_migrate(database_url, directory, tracer)  # type: ignore[arg-type]
        ensure(database_url, "cairn_migrated", real_migrate)
        if not _replace_with_copy(database_url, "cairn_migrated"):
            return real_migrate(database_url, directory, tracer)  # type: ignore[arg-type]
        return list(every_version)

    def fast_load(database_url: str, large: bool = False, **other: Any) -> int:
        if other or not large or not _is_ours(base, database_url) or not _only_migrated(database_url, every_version):
            return real_load(database_url, large, **other)

        def build(url: str) -> None:
            large_count.append(real_load(url, large=True))

        ensure(database_url, "cairn_migrated", real_migrate)
        ensure(database_url, "cairn_large", build)
        name = str(conninfo_to_dict(database_url)["dbname"])
        with psycopg.connect(make_conninfo(database_url, dbname="postgres"), autocommit=True) as conn:
            busy = conn.execute(b"select count(*) from pg_stat_activity where datname = %s", (name,)).fetchone()
            if busy is None or busy[0] != 0 or not large_count:
                return real_load(database_url, large)
            conn.execute(f'drop database "{name}"'.encode())
            conn.execute(f'create database "{name}" template "cairn_large" strategy file_copy'.encode())
        return large_count[0]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(migrate, "migrate", fast_migrate)
        patch.setattr(demo, "load", fast_load)
        yield


def _only_migrated(url: str, every_version: list[str]) -> bool:
    """True for a database with every migration and nothing written since: no CI, no audit row, no job."""
    with psycopg.connect(url) as conn:
        versions = [r[0] for r in conn.execute(b"select version from public.schema_migration order by version")]
        if versions != sorted(every_version):
            return False
        row = conn.execute(b"select count(*) from cmdb.ci").fetchone()
    return row is not None and row[0] == 0


# Seconds of a whole file, when it is far above the rest (measured on CI). A file not listed weighs
# DEFAULT_TEST_SECONDS per test: a new file still lands in a shard. Keys are file names, or "file::test_name".
SHARD_SECONDS: dict[str, float] = {
    "test_recon_apply_scale.py": 128,
    "test_vuln_page_scale.py": 63,
    "test_vuln_match_scale.py": 30,
    "test_vuln_nvd_scale.py": 22,
    "test_deploy_postgres.py": 30,
    "test_ui_checks.py": 58,
}
DEFAULT_TEST_SECONDS = 0.5
SHARD_WORKERS = 4  # pytest-xdist workers of `make test`


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--shard",
        default=os.environ.get("CAIRN_TEST_SHARD", ""),
        help="N/M: run only the N-th of M parts of the tests (CI runs them in parallel jobs). Default: all tests.",
    )


def group_of(item: pytest.Item) -> str | None:
    """The xdist group name of a test: `xdist_group("x")` or `xdist_group(name="x")`."""
    mark = item.get_closest_marker("xdist_group")
    if mark is None:
        return None
    return str(mark.args[0] if mark.args else mark.kwargs.get("name", item.path.name))


def parse_shard(option: str) -> tuple[int, int] | None:
    """`N/M` as (N, M); None when empty. A wrong value is a usage error: no run may end green with no test."""
    if not option:
        return None
    try:
        number, count = (int(part) for part in option.split("/"))
    except ValueError:
        number, count = 0, 0
    if not 1 <= number <= count:
        raise pytest.UsageError(f"--shard {option!r} (or CAIRN_TEST_SHARD): use N/M with 1 <= N <= M, like 2/3")
    return number, count


def pytest_configure(config: pytest.Config) -> None:
    # Here, and not in the xdist workers: a wrong value stops the run before any worker starts.
    parse_shard(str(config.getoption("shard")))


def pytest_report_header(config: pytest.Config) -> str | None:
    option = str(config.getoption("shard"))
    return f"cairn test shard: {option}" if option else None


def shard_of(items: list[pytest.Item], count: int) -> dict[str, int]:
    """Map each test id to a shard number (0-based): the same tests always land in the same shard.

    A unit goes whole to one shard: an xdist group (its tests must not run side by side), or else a file (its tests
    share module fixtures). Units go from the heaviest to the lightest, each to the shard
    that ends first (greedy, stable).
    """
    units: dict[str, list[pytest.Item]] = {}
    for item in items:
        group = group_of(item)
        units.setdefault(f"group:{group}" if group else f"file:{item.path.name}", []).append(item)
    per_file = {name: sum(1 for i in items if i.path.name == name) for name in {i.path.name for i in items}}

    def seconds(item: pytest.Item) -> float:
        file = item.path.name
        test = SHARD_SECONDS.get(f"{file}::{item.name}")
        if test is not None:
            return test
        return SHARD_SECONDS[file] / per_file[file] if file in SHARD_SECONDS else DEFAULT_TEST_SECONDS

    load = [0.0] * count
    longest = [0.0] * count
    placed: dict[str, int] = {}
    weight = {key: sum(map(seconds, group)) for key, group in units.items()}

    def finish(shard: int, add: float) -> float:
        # A unit runs on one worker: a shard ends after its longest unit, and after the rest shared by the others.
        top = max(longest[shard], add)
        return max(top, (load[shard] + add - top) / (SHARD_WORKERS - 1))

    for key in sorted(units, key=lambda k: (-weight[k], k)):
        shard = min(range(count), key=lambda n: (finish(n, weight[key]), n))
        load[shard] += weight[key]
        longest[shard] = max(longest[shard], weight[key])
        placed.update({item.nodeid: shard for item in units[key]})
    return placed


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """The longest test first: pytest-xdist hands out its group before the rest, and the run ends sooner.

    Each test of an end-to-end file with no xdist group of its own joins the group of its file: the tests of a file
    share a database and a browser session (module fixtures), and many read what an earlier test changed. Without a
    group, `--dist loadgroup` sends them to other workers, each with its own copy of the fixtures. pytest-xdist reads
    the groups once collection is finished, so a mark added here counts (tests/test_xdist_groups.py checks it).
    """
    items.sort(key=lambda item: item.path.name != "test_recon_apply_scale.py")
    for item in items:
        if e2e_needs_group(item):
            item.add_marker(pytest.mark.xdist_group(item.path.stem))
    chosen = parse_shard(str(config.getoption("shard")))
    if chosen:
        number, count = chosen
        placed = shard_of(items, count)
        items[:] = [item for item in items if placed[item.nodeid] == number - 1]


def e2e_needs_group(item: pytest.Item) -> bool:
    """True for a test of a tests/test_e2e_*.py file with no xdist group."""
    return item.path.name.startswith("test_e2e_") and item.get_closest_marker("xdist_group") is None
