"""Shared fixtures. `postgres` gives tests a throwaway PostgreSQL, no network involved."""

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
