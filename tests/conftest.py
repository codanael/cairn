"""Shared fixtures. `postgres` gives tests a throwaway PostgreSQL, no network involved."""

import asyncio
import os
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest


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
    try:
        yield Postgres(sockets, bin_dir)
    finally:
        subprocess.run(
            [bin_dir / "pg_ctl", "-D", str(data), "-m", "immediate", "stop"], check=False, capture_output=True
        )


# How long a pool of a test waits for its first connection to the throwaway server (see below).
FIRST_CONNECTION_SECONDS = 30.0


@pytest.fixture(scope="session", autouse=True)
def pools_wait_for_their_first_connection(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """A pool on the throwaway server opens with its first connection ready, so the first request does not race it.

    The API opens its pool without waiting (`/healthz` must answer while PostgreSQL is down), and a request waits
    5 seconds for a connection. On the shared CI host, opening a new connection sometimes takes longer: the host
    stalls for a few seconds, and two runners failed in the same second. The first request of a test app then got
    503 "database unavailable". Here, a pool that points at a server of these tests (a socket under the pytest
    temporary folder) waits up to FIRST_CONNECTION_SECONDS for its first connection before the test goes on. Pools
    that point elsewhere (the dead and hung servers of some tests) are not touched, and if the connection never
    comes, the test goes on as before and sees what the API does. Product code and its timeouts do not change.
    """
    from psycopg_pool import AsyncConnectionPool

    base = str(tmp_path_factory.getbasetemp())
    original = AsyncConnectionPool.open

    async def open_then_wait(self: AsyncConnectionPool, wait: bool = False, timeout: float = 30.0) -> None:
        await original(self, wait=wait, timeout=timeout)
        if wait or base not in self.conninfo or self.min_size < 1:
            return
        loop = asyncio.get_running_loop()
        deadline = loop.time() + FIRST_CONNECTION_SECONDS
        while self.get_stats().get("pool_available", 0) < 1 and loop.time() < deadline and not self.closed:
            await asyncio.sleep(0.01)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(AsyncConnectionPool, "open", open_then_wait)
        yield
