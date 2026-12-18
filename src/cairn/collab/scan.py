"""The virus scan of a file before it is stored (phase 7 step 2, ADR 0068): ClamAV `INSTREAM` over a socket.

When `CAIRN_CLAMD_ADDRESS` (host:port of a ClamAV daemon on the estate) is set, the upload sends the bytes to the
daemon before the insert: `zINSTREAM`, then slices of at most 64 KiB, each after its length (4 bytes, network order),
then a length of 0. The daemon answers `stream: OK`, or `stream: <name> FOUND`.

- `OK`: the file is stored as `clean`.
- `FOUND`: `Infected`; the API answers 422 and stores nothing.
- No answer within the time limit (30 s by default), the daemon down, or any other answer (an error, a size limit of
  the daemon): `ScanFailed`; the API answers 503 and stores nothing.
- No address set: the file is stored as `not_scanned`, and the screen says "Not scanned".

Scanning before the insert means there is no "pending" state and no infected file in the database. Standard library
only. The name of a virus is not logged: a log line has the outcome only.
"""

import asyncio
import contextlib
import struct
from typing import Literal

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from cairn.config import clamd_host_port

__all__ = ["Infected", "ScanFailed", "scan"]

_SLICE = 64 * 1024
_MAX_REPLY = 4096
_CLOSE_SECONDS = 1.0  # the most a clean close may wait, after the answer

type Bytes = bytes | bytearray | memoryview
ScanState = Literal["clean", "not_scanned"]


class Infected(Exception):
    """The scanner found a virus."""


class ScanFailed(Exception):
    """The scanner is down, too slow, or gave an answer that is not OK nor FOUND."""


async def _exchange(host: str, port: int, data: Bytes) -> bytes:
    reader, writer = await asyncio.open_connection(host, port)
    try:
        writer.write(b"zINSTREAM\0")
        view = memoryview(data)
        for start in range(0, len(view), _SLICE):
            part = view[start : start + _SLICE]
            writer.write(struct.pack("!I", len(part)))
            writer.write(part)
            await writer.drain()
        writer.write(struct.pack("!I", 0))
        await writer.drain()
        reply = bytearray()
        while b"\0" not in reply and len(reply) < _MAX_REPLY:
            got = await reader.read(_MAX_REPLY)
            if not got:
                break
            reply += got
        writer.close()
        # The answer is read: a clean close, but never a long one.
        with contextlib.suppress(OSError, TimeoutError):  # the daemon closed first, or is slow to close
            async with asyncio.timeout(_CLOSE_SECONDS):
                await writer.wait_closed()
    finally:
        # On an error, the time limit or a cancel (and after a slow clean close): drop the connection at once. A clean
        # close waits for the send buffer to empty, and a daemon that stopped reading never empties it. abort() on a
        # transport that is already closed does nothing.
        writer.transport.abort()
    return bytes(reply.split(b"\0", 1)[0]).strip()


async def scan(data: Bytes, address: str | None, timeout_seconds: float, tracer: trace.Tracer) -> ScanState:
    """Scan `data` with the daemon at `address`; `not_scanned` when there is none. Raises Infected or ScanFailed.
    One span per scan (kind CLIENT, with the host and the outcome only)."""
    if address is None:
        return "not_scanned"
    host, port = clamd_host_port(address)
    with tracer.start_as_current_span("clamd scan", kind=trace.SpanKind.CLIENT) as span:
        span.set_attribute("server.address", host)
        span.set_attribute("server.port", port)
        try:
            async with asyncio.timeout(timeout_seconds):
                reply = await _exchange(host, port, data)
        except (OSError, TimeoutError) as exc:
            span.set_status(Status(StatusCode.ERROR))
            span.set_attribute("error.type", type(exc).__name__)
            raise ScanFailed("the virus scan did not answer") from exc
        if reply.endswith(b" OK") or reply == b"OK":
            span.set_attribute("cairn.scan.outcome", "clean")
            return "clean"
        if reply.endswith(b" FOUND"):
            span.set_attribute("cairn.scan.outcome", "infected")
            raise Infected("the file was refused by the virus scan")
        span.set_status(Status(StatusCode.ERROR))
        span.set_attribute("cairn.scan.outcome", "error")
        raise ScanFailed("the virus scan gave an error")
