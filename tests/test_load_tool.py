"""The load tool (scripts/load_test.py, not part of `make check`): its numbers and its requests, counted, no timing."""

import http.client
import http.server
import importlib.util
import json
import random
import resource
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


def test_the_report_keeps_errors_out_of_the_percentiles() -> None:
    stats = {
        "GET /a": load_test.Stats([0.01, 0.02], {}),
        "GET /b": load_test.Stats([0.1], {503: 4, 0: 1}),
    }
    lines = load_test.summary(stats, 2.0)
    assert any(line.startswith("GET /a") and " 2 " in line for line in lines)
    assert any(line.startswith("GET /b") and " 1 " in line and "100.0" in line for line in lines)
    assert any(line.startswith("all") and " 3 " in line for line in lines)
    assert "ERRORS: 5 (status 0 means no answer)" in lines
    assert "  GET /b: status 0: 1, status 503: 4" in lines
    assert lines[1 + 1 + 2 + 1].startswith("1.5 good requests per second")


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


def test_every_page_sends_valid_requests_in_steps_of_at_most_6(server: tuple[int, list[tuple[str, str]]]) -> None:
    port, seen = server
    ctx = load_test.Context(["id-1", "id-2"], ["CVE-2090-000001"])
    conns = [http.client.HTTPConnection("127.0.0.1", port, timeout=10) for _ in range(6)]
    for kind in load_test.PAGES.values():
        for seed in range(30):  # every branch of a page
            page = kind.build(random.Random(seed), ctx)
            assert all(1 <= len(step) <= 6 for step in page)
            seen.clear()
            got: list[int] = []
            assert load_test.play_page(conns, page, lambda name, took, status, got=got: got.append(status))
            assert len(seen) == sum(len(step) for step in page) == len(got)
    # a page of the item is a burst of 7 to 10 requests, as the item page of the UI sends
    sizes = {sum(len(step) for step in load_test.PAGES["item page"].build(random.Random(n), ctx)) for n in range(30)}
    assert min(sizes) == 7 and max(sizes) == 10
    for c in conns:
        c.close()


def test_the_daily_mix_is_mostly_reads() -> None:
    reads = sum(k.weight for k in load_test.MIXES["daily"] if k.name != "write")
    assert reads >= 90


class _Closing(http.server.BaseHTTPRequestHandler):
    """Answers, then closes the connection (as uvicorn does after an idle time), or fails every time."""

    protocol_version = "HTTP/1.1"
    calls: list[str]
    mode = "close_after_answer"

    def do_GET(self) -> None:  # noqa: N802
        self.calls.append(self.path)
        if self.mode == "never_answer":
            self.close_connection = True
            return
        status = 503 if self.mode == "fail" else 200
        self.send_response(status)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")
        if self.mode == "close_after_answer":
            self.close_connection = True

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


def _closing_server(mode: str) -> tuple[http.server.ThreadingHTTPServer, list[str]]:
    calls: list[str] = []
    handler = type("H", (_Closing,), {"calls": calls, "mode": mode})
    return http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler), calls


@pytest.mark.parametrize(
    ("mode", "statuses", "sent"),
    [
        ("close_after_answer", [200, 200], 2),  # the closed idle connection is opened again: no error
        ("fail", [503, 503], 2),  # a failed answer is never sent again
        ("never_answer", [0, 0], 2),  # no answer on a new connection: not sent again
    ],
)
def test_a_closed_idle_connection_is_opened_again_once_and_a_failed_answer_never(
    mode: str, statuses: list[int], sent: int
) -> None:
    httpd, calls = _closing_server(mode)
    thread = threading.Thread(target=httpd.serve_forever)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
        got = [load_test.call(conn, "GET", "/x", None) for _ in range(2)]
        conn.close()
    finally:
        httpd.shutdown()
        thread.join()
        httpd.server_close()
    assert got == statuses
    assert len(calls) == sent


def test_the_tool_raises_its_file_limit_or_stops_with_a_message() -> None:
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    load_test.raise_file_limit(10)  # needs 110 files: always enough, and never lowers the limit
    assert resource.getrlimit(resource.RLIMIT_NOFILE)[0] >= soft
    if hard != resource.RLIM_INFINITY:
        with pytest.raises(SystemExit, match="ulimit -n"):
            load_test.raise_file_limit(hard)
