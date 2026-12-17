"""Phase 7, step 2: the virus scan of a file before it is stored (ADR 0068, src/cairn/collab/scan.py).

A fake ClamAV daemon listens on a local socket and speaks `INSTREAM`:

- it answers `stream: OK`: the file is stored as `clean`, and the daemon got every byte, in slices with their length;
- it answers `stream: Eicar-Signature FOUND`: 422 "refused by the virus scan", nothing is stored;
- it is down (nothing listens), too slow (past the time limit) or answers an error: 503, nothing is stored;
- it accepts the connection and never reads: the scan still fails within the time limit;
- no address is set: the file is stored as `not_scanned`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import socket
import socketserver
import struct
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field, replace

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

from opentelemetry import trace

from cairn.collab import scan
from test_auth import FakeIssuer, TestKey, oidc
from test_collab_attachments import Send, run_files, scalar, upload_path
from test_tenancy_rls import _new_database, build, token

EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


@dataclass
class FakeClamd:
    """A ClamAV daemon that answers `reply` after reading the whole stream, after `delay` seconds."""

    reply: bytes = b"stream: OK"
    delay: float = 0.0
    received: list[bytes] = field(default_factory=list)
    commands: list[bytes] = field(default_factory=list)
    slices: list[int] = field(default_factory=list)


def _serve(fake: FakeClamd) -> tuple[socketserver.ThreadingTCPServer, str]:
    class Handler(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            command = b""
            while not command.endswith(b"\0"):
                command += self.rfile.read(1)
            fake.commands.append(command)
            data = bytearray()
            while True:
                size = struct.unpack("!I", self.rfile.read(4))[0]
                if size == 0:
                    break
                fake.slices.append(size)
                data += self.rfile.read(size)
            fake.received.append(bytes(data))
            if fake.delay:
                time.sleep(fake.delay)
            self.wfile.write(fake.reply + b"\0")

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"127.0.0.1:{server.server_address[1]}"


@pytest.fixture
def clamd() -> Iterator[tuple[FakeClamd, str]]:
    fake = FakeClamd()
    server, address = _serve(fake)
    yield fake, address
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("collab-scan-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "collab_scan")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _scan(data: bytes, address: str | None, timeout: float = 5.0) -> str:
    return asyncio.run(scan.scan(data, address, timeout, trace.get_tracer("test")))


# --- The hook alone --------------------------------------------------------------------------------------------------


def test_the_hook_sends_every_byte_in_slices_and_reads_the_answer(clamd: tuple[FakeClamd, str]) -> None:
    fake, address = clamd
    data = bytes(range(256)) * 1000  # 256,000 bytes: four slices
    assert _scan(data, address) == "clean"
    assert fake.commands == [b"zINSTREAM\0"] and fake.received == [data]
    assert fake.slices == [65536, 65536, 65536, 256000 - 3 * 65536]
    fake.reply = b"stream: Eicar-Signature FOUND"
    with pytest.raises(scan.Infected):
        _scan(EICAR, address)
    fake.reply = b"INSTREAM size limit exceeded. ERROR"
    with pytest.raises(scan.ScanFailed):
        _scan(b"x", address)
    fake.reply, fake.delay = b"stream: OK", 1.0
    with pytest.raises(scan.ScanFailed):
        _scan(b"x", address, timeout=0.2)
    with pytest.raises(scan.ScanFailed):
        _scan(b"x", f"127.0.0.1:{_free_port()}")
    assert _scan(b"x", None) == "not_scanned"


@pytest.fixture
def deaf_clamd() -> Iterator[str]:
    """A daemon that accepts the connection and never reads: the send buffer fills up and stays full."""
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)  # a small window, so the buffer fills fast
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    held: list[socket.socket] = []
    stop = threading.Event()

    def accept() -> None:
        listener.settimeout(0.1)
        while not stop.is_set():
            try:
                held.append(listener.accept()[0])
            except TimeoutError:
                continue
            except OSError:
                return

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    yield f"127.0.0.1:{listener.getsockname()[1]}"
    stop.set()
    thread.join(timeout=2)
    for conn in held:
        conn.close()
    listener.close()


@pytest.mark.xdist_group("scale")  # a wall-clock limit: 3 times the time limit of the scan
def test_a_daemon_that_stops_reading_fails_the_scan_within_the_time_limit(deaf_clamd: str) -> None:
    # Review of step 2: the clean close after the time limit waited for the full send buffer forever, so no 503.
    started = time.monotonic()
    with pytest.raises(scan.ScanFailed):
        _scan(b"x" * (10 * 1024 * 1024), deaf_clamd, timeout=1.0)
    assert time.monotonic() - started < 3.0


# --- Through the API -------------------------------------------------------------------------------------------------


def test_a_clean_file_is_stored_as_clean(database: str, key: TestKey, clamd: tuple[FakeClamd, str]) -> None:
    fake, address = clamd
    e = build(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(_api: object, raw: Send) -> None:
        added = (await raw("POST", upload_path(e.alpha_app, "report.pdf"), token=alma, body=b"%PDF-1.4 ok")).json()
        assert added["scan_state"] == "clean" and added["media_type"] == "application/pdf"

    run_files(replace(oidc(database), clamd_address=address), scenario, FakeIssuer([key]))
    assert fake.received == [b"%PDF-1.4 ok"]
    assert scalar(database, "select scan_state from collab.attachment") == "clean"


def test_a_file_the_scanner_finds_a_virus_in_is_refused_and_nothing_is_stored(
    database: str, key: TestKey, clamd: tuple[FakeClamd, str]
) -> None:
    fake, address = clamd
    fake.reply = b"stream: Eicar-Signature FOUND"
    e = build(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(_api: object, raw: Send) -> None:
        reply = await raw("POST", upload_path(e.alpha_app, "eicar.txt"), token=alma, body=EICAR)
        assert reply.status == 422 and reply.json()["detail"] == "the file was refused by the virus scan"
        assert b"Eicar" not in reply.body

    run_files(replace(oidc(database), clamd_address=address), scenario, FakeIssuer([key]))
    assert fake.received == [EICAR]
    assert scalar(database, "select count(*) from collab.attachment") == 0
    assert scalar(database, "select count(*) from collab.attachment_blob") == 0
    assert scalar(database, "select count(*) from collab.history where kind = 'attachment'") == 0


@pytest.mark.parametrize("how", ["down", "too slow", "error"])
def test_with_the_scanner_down_or_slow_the_answer_is_503_and_nothing_is_stored(
    database: str, key: TestKey, clamd: tuple[FakeClamd, str], how: str
) -> None:
    fake, address = clamd
    if how == "down":
        address = f"127.0.0.1:{_free_port()}"
    elif how == "too slow":
        fake.delay = 1.5
    else:
        fake.reply = b"INSTREAM size limit exceeded. ERROR"
    e = build(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(_api: object, raw: Send) -> None:
        reply = await raw("POST", upload_path(e.alpha_app, "a.txt"), token=alma, body=b"hello")
        assert reply.status == 503, (how, reply.status, reply.body)
        assert "nothing was stored" in str(reply.json()["detail"])

    settings = replace(oidc(database), clamd_address=address, clamd_timeout_ms=300)
    run_files(settings, scenario, FakeIssuer([key]))
    assert scalar(database, "select count(*) from collab.attachment") == 0


def test_without_a_scanner_the_file_is_stored_as_not_scanned(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(_api: object, raw: Send) -> None:
        added = (await raw("POST", upload_path(e.alpha_app, "a.txt"), token=alma, body=b"hello")).json()
        assert added["scan_state"] == "not_scanned"

    run_files(oidc(database), scenario, FakeIssuer([key]))
