"""The load tool (scripts/load_test.py, not part of `make check`): its numbers and its requests, counted, no timing."""

import http.client
import http.server
import importlib.util
import json
import random
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

_path = Path(__file__).resolve().parent.parent / "scripts" / "load_test.py"
_spec = importlib.util.spec_from_file_location("load_test", _path)
assert _spec and _spec.loader
load_test = importlib.util.module_from_spec(_spec)
sys.modules["load_test"] = load_test
_spec.loader.exec_module(load_test)


def test_percentiles_use_the_nearest_rank() -> None:
    values = [float(n) for n in range(1, 101)]
    assert [load_test.percentile(values, s) for s in (0.5, 0.95, 0.99)] == [50.0, 95.0, 99.0]
    assert load_test.percentile([7.0], 0.99) == 7.0
    assert load_test.percentile([], 0.5) == 0.0


def test_the_report_counts_requests_and_errors_per_route() -> None:
    stats = {
        "GET /a": load_test.Stats([0.01, 0.02], 0),
        "GET /b": load_test.Stats([0.1], 1),
    }
    lines = load_test.summary(stats, 2.0)
    assert any(line.startswith("GET /a") and " 2 " in line for line in lines)
    assert any(line.startswith("GET /b") and " 1 " in line for line in lines)
    assert any(line.startswith("all") and " 3 " in line for line in lines)
    assert lines[-1].startswith("1.5 requests per second")


@pytest.fixture
def server() -> Iterator[tuple[int, list[tuple[str, str]]]]:
    seen: list[tuple[str, str]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length", 0))
            if length:
                json.loads(self.rfile.read(length))  # a body must be JSON
            seen.append((self.command, self.path))
            data = b"{}"
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PATCH = _answer  # noqa: N815

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever)
    thread.start()
    yield httpd.server_port, seen
    httpd.shutdown()
    thread.join()
    httpd.server_close()


def test_every_route_of_the_mix_sends_a_valid_request(server: tuple[int, list[tuple[str, str]]]) -> None:
    port, seen = server
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    rng = random.Random(0)
    for route in load_test.ROUTES:
        method, path, body = route.build(rng, ["id-1", "id-2"])
        assert load_test.call(conn, method, path, body) == 200
    conn.close()
    assert len(seen) == len(load_test.ROUTES)
    assert sum(r.weight for r in load_test.ROUTES if r.name.startswith("GET")) > 80  # mostly reads
