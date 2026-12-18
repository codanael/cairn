"""Phase 7, step 5: the guard of the calls out of Cairn (`cairn.net`, ADR 0071), with no database.

- Off by default: with no allowed host, nothing may be called.
- A host not in `CAIRN_WEBHOOK_ALLOWED_HOSTS`, plain `http`, a port not allowed, a user name in the URL are refused
  on save (`check_url`), with a plain message.
- Always refused, also when the deployer allows them: loopback, 169.254.169.254 and link-local, unspecified,
  multicast, IPv4 hidden in IPv6 (`::ffff:127.0.0.1`), IP addresses in an unusual form (`2130706433`, `0x7f.1`,
  `0177.0.0.1`, `127.1`), the database host and the networks of `CAIRN_WEBHOOK_DENIED_NETS`.
- An allowed name that resolves to a refused address is refused (the resolver is given by the test); the name is
  resolved once and the connection goes to the checked address, with the name kept for the certificate check.
- A local HTTPS server (the test-only certificate of tests/data/tls for `other.example`) gets the call; a redirect is
  not followed; a certificate for another host is refused; `HTTPS_PROXY` is not used; a server that never answers
  stops the call at the time limit.
"""

import contextlib
import http.server
import socket
import ssl
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from cairn import net
from cairn.config import ConfigError, Settings

TLS = Path(__file__).parent / "data" / "tls"
HOST_CERT = TLS / "test-only-other-cert.pem"  # for other.example
HOST_KEY = TLS / "test-only-other-key.pem"
IP_CERT = TLS / "test-only-cert.pem"  # for 127.0.0.1 only
IP_KEY = TLS / "test-only-key.pem"
PUBLIC = "203.0.113.7"  # TEST-NET-3: the address the test resolver gives to other.example


def guard(**extra: object) -> net.Guard:
    values: dict[str, object] = {
        "allowed_hosts": "other.example .corp.example 10.20.0.0/16",
        "ca_bundle": str(HOST_CERT),
    }
    values |= extra
    return net.Guard.build(**values)  # type: ignore[arg-type]


def refused(g: net.Guard, url: str) -> str:
    with pytest.raises(net.Refused) as caught:
        g.check_url(url)
    return caught.value.code


def test_webhooks_are_off_until_the_deployer_allows_a_host() -> None:
    assert not net.Guard().on
    assert refused(net.Guard(), "https://other.example/hook") == "off"
    assert not Settings(database_url="postgresql://db/cairn").outbound_guard.on
    assert not Settings.from_env({"CAIRN_DATABASE_URL": "postgresql://db/cairn"}).outbound_guard.on


def test_a_host_not_listed_plain_http_a_port_and_a_user_name_are_refused() -> None:
    g = guard()
    assert g.check_url("https://other.example/hook?x=1").path == "/hook?x=1"
    assert g.check_url("https://OTHER.example./hook").host == "other.example"  # a trailing dot is the same name
    assert g.check_url("https://hooks.corp.example:8443/h").port == 8443
    assert refused(g, "https://corp.example/h") == "host"  # a suffix allows the names under it only
    assert refused(g, "https://evil.example/hook") == "host"
    assert refused(g, "https://other.example.evil.example/hook") == "host"
    assert refused(g, "http://other.example/hook") == "scheme"
    assert refused(g, "ftp://other.example/hook") == "scheme"
    assert refused(g, "https://other.example:80/hook") == "port"
    assert refused(g, "https://user:pw@other.example/hook") == "userinfo"
    assert refused(g, "https://user@other.example/hook") == "userinfo"
    assert refused(g, "https://other.example/a b") == "url"
    assert refused(g, "https://10.30.0.1/hook") == "host"  # not in the allowed network
    assert g.check_url("https://10.20.1.2/hook").address is not None
    assert refused(guard(ports="9443"), "https://other.example:443/h") == "port"
    assert guard(ports="9443").check_url("https://other.example:9443/h").port == 9443
    with pytest.raises(net.Refused) as caught:
        g.check_url("https://evil.example/secret-path?token=abc")
    assert "secret-path" not in str(caught.value) and "abc" not in str(caught.value)


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/h",
        "https://127.8.9.10/h",
        "https://169.254.169.254/latest/meta-data",
        "https://169.254.1.1/h",
        "https://0.0.0.0/h",
        "https://224.0.0.1/h",
        "https://255.255.255.255/h",
        "https://[::1]/h",
        "https://[::]/h",
        "https://[fe80::1]/h",
        "https://[ff02::1]/h",
        "https://[::ffff:127.0.0.1]/h",
        "https://[::ffff:169.254.169.254]/h",
        "https://[::127.0.0.1]/h",
        "https://[64:ff9b::a9fe:a9fe]/h",
        "https://[2002:7f00:1::1]/h",
    ],
)
def test_refused_addresses_stay_refused_when_the_deployer_allows_every_address(url: str) -> None:
    g = net.Guard.build(allowed_hosts="0.0.0.0/0 ::/0")
    assert refused(g, url) == "address"


@pytest.mark.parametrize(
    "host", ["2130706433", "0x7f000001", "0x7f.1", "0177.0.0.1", "127.1", "017700000001", "1.2.3.0x4"]
)
def test_ip_addresses_in_an_unusual_form_are_refused(host: str) -> None:
    g = net.Guard.build(allowed_hosts="0.0.0.0/0 other.example")
    assert refused(g, f"https://{host}/h") in ("host", "address")
    with pytest.raises(ValueError, match="not a host name"):
        net.parse_allowed_hosts(host if "x" in host else host + ".0x1")


def test_the_database_host_and_the_denied_networks_are_refused() -> None:
    g = guard(
        database_url="postgresql://cairn:pw@db.corp.example:5432,10.20.0.5:5433/cairn", denied_nets="10.20.9.0/24"
    )
    assert g.denied_hosts == ("db.corp.example", "10.20.0.5")
    assert refused(g, "https://db.corp.example/h") == "address"
    assert refused(g, "https://10.20.0.5/h") == "address"
    assert refused(g, "https://10.20.9.9/h") == "address"
    # A name that resolves to the address of the database.
    target = g.check_url("https://hooks.corp.example/h")

    def resolver(host: str, port: int) -> list[str]:
        return {"hooks.corp.example": ["10.20.0.6"], "db.corp.example": ["10.20.0.6"]}[host]

    with pytest.raises(net.Refused, match="database"):
        g.addresses(target, resolver)


def test_an_allowed_name_that_resolves_to_a_refused_address_is_refused() -> None:
    g = guard(denied_nets="172.30.0.0/16")
    target = g.check_url("https://other.example/hook")
    for answer in (["127.0.0.1"], ["169.254.169.254"], ["::ffff:127.0.0.1"], ["fe80::1%eth0"], ["172.30.4.4"],
                   [PUBLIC, "127.0.0.1"]):  # fmt: skip
        with pytest.raises(net.Refused) as caught:
            g.addresses(target, lambda host, port, a=answer: a)  # type: ignore[misc]
        assert caught.value.code == "address", answer
    assert g.addresses(target, lambda host, port: [PUBLIC, PUBLIC]) == [PUBLIC]

    def broken(host: str, port: int) -> list[str]:
        raise socket.gaierror("no such name")

    with pytest.raises(net.CallError) as failed:
        g.addresses(target, broken)
    assert failed.value.code == "dns"


def test_bad_settings_are_refused_at_start() -> None:
    base = {"CAIRN_DATABASE_URL": "postgresql://db/cairn"}
    for name, value in (
        ("CAIRN_WEBHOOK_ALLOWED_HOSTS", "*"),
        ("CAIRN_WEBHOOK_ALLOWED_HOSTS", "hooks..example"),
        ("CAIRN_WEBHOOK_DENIED_NETS", "not-a-net"),
        ("CAIRN_WEBHOOK_ALLOWED_PORTS", "0"),
        ("CAIRN_PUBLIC_URL", "ftp://cairn.example"),
    ):
        with pytest.raises(ConfigError, match=name):
            Settings.from_env({**base, name: value})
    s = Settings.from_env(
        {
            **base,
            "CAIRN_WEBHOOK_ALLOWED_HOSTS": "hooks.corp.example, .ops.example 10.1.0.0/16",
            "CAIRN_WEBHOOK_DENIED_NETS": "172.30.0.0/16",
            "CAIRN_WEBHOOK_ALLOWED_PORTS": "443,9443",
            "CAIRN_PUBLIC_URL": "https://cairn.corp.example/",
        }
    )
    assert s.outbound_guard.allowed_names == ("hooks.corp.example", ".ops.example")
    assert s.outbound_guard.allowed_ports == frozenset({443, 9443})
    assert s.public_url == "https://cairn.corp.example"
    assert s.outbound_guard.denied_hosts == ("db",)


# --- A real call to a local HTTPS server ----------------------------------------------------------------------------


@dataclass
class Server:
    port: int
    calls: list[tuple[str, dict[str, str], bytes]] = field(default_factory=list)
    status: int = 204
    headers: dict[str, str] = field(default_factory=dict)


@pytest.fixture
def server() -> Iterator[Server]:
    yield from _serve(HOST_CERT, HOST_KEY)


@pytest.fixture
def ip_server() -> Iterator[Server]:
    yield from _serve(IP_CERT, IP_KEY)


def _serve(cert: Path, key: Path) -> Iterator[Server]:
    state = Server(port=0)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 (the name http.server calls)
            length = int(self.headers.get("Content-Length", "0"))
            state.calls.append((self.path, dict(self.headers.items()), self.rfile.read(length)))
            self.send_response(state.status)
            for k, v in state.headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(cert, key)
    srv.socket = context.wrap_socket(srv.socket, server_side=True)
    state.port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield state
    finally:
        srv.shutdown()
        srv.server_close()


def to_server(port: int, seen: list[str]) -> net.Connect:
    """The connector of the test: the checked public address goes to the local server."""

    def connect(address: str, p: int, timeout: float) -> socket.socket:
        seen.append(address)
        assert address == PUBLIC and p == 443
        return socket.create_connection(("127.0.0.1", port), timeout=timeout)

    return connect


def public(host: str, port: int) -> list[str]:
    return [PUBLIC]


def test_a_call_goes_to_the_checked_address_with_the_name_for_tls(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")  # never used
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:9")
    resolved: list[str] = []

    def once(host: str, port: int) -> list[str]:
        resolved.append(host)
        return [PUBLIC]

    seen: list[str] = []
    reply = net.post(
        guard(), "https://other.example/hook/t0k3n?x=1", b'{"a":1}', {"Content-Type": "application/json"},
        resolver=once, connect=to_server(server.port, seen),
    )  # fmt: skip
    assert reply.status == 204 and reply.address == PUBLIC
    assert resolved == ["other.example"] and seen == [PUBLIC]
    path, headers, body = server.calls[0]
    assert path == "/hook/t0k3n?x=1" and body == b'{"a":1}'
    assert headers["Host"] == "other.example" and headers["Content-Type"] == "application/json"


def test_a_redirect_is_an_answer_and_is_not_followed(server: Server) -> None:
    server.status = 302
    server.headers = {"Location": "https://169.254.169.254/latest/meta-data"}
    seen: list[str] = []
    reply = net.post(
        guard(), "https://other.example/hook", b"{}", {}, resolver=public, connect=to_server(server.port, seen)
    )
    assert reply.status == 302 and len(server.calls) == 1 and seen == [PUBLIC]


def test_a_certificate_for_another_host_or_an_unknown_authority_is_refused(ip_server: Server, server: Server) -> None:
    for target, ca in ((ip_server, str(HOST_CERT)), (server, None)):
        with pytest.raises(net.CallError) as failed:
            net.post(guard(ca_bundle=ca), "https://other.example/hook", b"{}", {}, resolver=public,
                     connect=to_server(target.port, []))  # fmt: skip
        assert failed.value.code == "tls"
    assert ip_server.calls == [] and server.calls == []


def test_a_server_that_never_answers_stops_at_the_time_limit() -> None:
    quiet = socket.create_server(("127.0.0.1", 0))
    port = quiet.getsockname()[1]
    try:
        start = time.monotonic()
        with pytest.raises(net.CallError) as failed:
            net.post(guard(), "https://other.example/hook", b"{}", {}, resolver=public,
                     connect=to_server(port, []), connect_seconds=0.3, total_seconds=0.6)  # fmt: skip
        assert failed.value.code == "timeout"
        assert time.monotonic() - start < 5
    finally:
        quiet.close()


def test_a_refused_address_is_never_connected(server: Server) -> None:
    seen: list[str] = []
    with pytest.raises(net.Refused):
        net.post(guard(), "https://other.example/hook", b"{}", {}, resolver=lambda h, p: ["127.0.0.1"],
                 connect=to_server(server.port, seen))  # fmt: skip
    with pytest.raises(net.Refused):
        net.post(guard(), "http://other.example/hook", b"{}", {}, resolver=public, connect=to_server(server.port, seen))
    assert seen == [] and server.calls == []


# --- Review of step 5: the database in every form, and one deadline for the whole call ------------------------------


DB = "10.20.0.5"  # the address of the database in these tests (inside the allowed network 10.20.0.0/16)


@pytest.mark.parametrize(
    "url",
    [
        f"https://[::ffff:{DB}]/h",  # IPv4-mapped
        "https://[64:ff9b::a14:5]/h",  # NAT64
        "https://[64:ff9b:1::a14:5]/h",  # NAT64, local use (RFC 8215)
        "https://[2002:a14:5::1]/h",  # 6to4
    ],
)
def test_the_database_address_hidden_in_an_ipv6_literal_is_refused(url: str) -> None:
    g = net.Guard.build(allowed_hosts="0.0.0.0/0 ::/0", database_url=f"postgresql://cairn@{DB}/cairn")
    assert refused(g, url) == "address"
    assert g.check_url("https://[::ffff:10.20.0.6]/h").address is not None  # another address is fine


@pytest.mark.parametrize("answer", [f"::ffff:{DB}", "64:ff9b::a14:5", "64:ff9b:1::a14:5", DB])
def test_a_name_that_resolves_to_the_database_in_an_ipv6_form_is_refused(answer: str) -> None:
    g = guard(database_url="postgresql://cairn@db.corp.example/cairn")
    names = {"db.corp.example": [DB], "hooks.corp.example": [PUBLIC, answer]}
    with pytest.raises(net.Refused, match="database"):
        g.addresses(g.check_url("https://hooks.corp.example/h"), lambda host, port: names[host])


def test_an_ip_literal_that_is_the_resolved_database_name_is_refused() -> None:
    g = guard(database_url="postgresql://cairn@db.corp.example/cairn")
    target = g.check_url("https://10.20.0.6/h")  # no network on save: not known yet
    with pytest.raises(net.Refused, match="database"):
        g.addresses(target, lambda host, port: {"db.corp.example": ["10.20.0.6"]}[host])
    g2 = guard(database_url="postgresql://cairn@db.corp.example/cairn")
    assert g2.addresses(g2.check_url("https://10.20.0.7/h"), lambda host, port: ["10.20.0.6"]) == ["10.20.0.7"]


def test_a_database_name_that_does_not_resolve_stops_every_call_of_the_guard() -> None:
    calls: list[str] = []

    def broken(host: str, port: int) -> list[str]:
        calls.append(host)
        if host == "db.corp.example":
            raise socket.gaierror("no such name")
        return [PUBLIC]

    g = guard(database_url="postgresql://cairn@db.corp.example/cairn")
    for url in ("https://other.example/h", "https://10.20.1.1/h"):
        with pytest.raises(net.CallError) as failed:
            g.addresses(g.check_url(url), broken)
        assert failed.value.code == "database_dns"
    assert calls == ["db.corp.example"]  # resolved once per guard
    # A new guard (the next run of the job) tries again.
    fresh = guard(database_url="postgresql://cairn@db.corp.example/cairn")
    assert fresh.addresses(fresh.check_url("https://other.example/h"), lambda host, port: {
        "db.corp.example": ["10.20.0.6"], "other.example": [PUBLIC]}[host]) == [PUBLIC]  # fmt: skip
    # No name of the database (a local socket): nothing to resolve.
    local = guard(database_url="postgresql:///cairn?host=/var/run/postgresql")
    assert local.denied_hosts == ()
    assert local.addresses(local.check_url("https://other.example/h"), public) == [PUBLIC]


@pytest.mark.parametrize(
    ("dsn", "hosts"),
    [
        ("postgresql://cairn:pw@db.corp.example:5432,10.20.0.5:5433/cairn", ("db.corp.example", "10.20.0.5")),
        ("postgresql:///cairn?host=db2.corp.example", ("db2.corp.example",)),
        ("postgresql://cairn@/cairn?host=db3.corp.example&port=5432", ("db3.corp.example",)),
        ("host=db4.corp.example,10.20.0.8 port=5432 dbname=cairn user=cairn", ("db4.corp.example", "10.20.0.8")),
        ("host=db5.corp.example hostaddr=10.20.0.9 dbname=cairn", ("db5.corp.example", "10.20.0.9")),
        ("postgresql://cairn@db6.corp.example/cairn?hostaddr=10.20.0.10", ("db6.corp.example", "10.20.0.10")),
        ("postgresql://[fd00::5]:5432/cairn", ("fd00::5",)),
        ("host=/var/run/postgresql dbname=cairn", ()),
        ("postgresql://%2Fvar%2Frun%2Fpostgresql/cairn", ()),
    ],
)
def test_the_hosts_of_the_database_in_every_form_of_a_connection_string(dsn: str, hosts: tuple[str, ...]) -> None:
    g = net.Guard.build(allowed_hosts="0.0.0.0/0 ::/0 .corp.example", database_url=dsn)
    assert g.denied_hosts == hosts
    for host in hosts:
        url = f"https://[{host}]/h" if ":" in host else f"https://{host}/h"
        assert refused(g, url) == "address"


def _dribbler(stop: threading.Event) -> tuple[socket.socket, threading.Thread]:
    """A server that accepts TCP and then sends the start of a TLS record byte by byte, slower than the wait of
    a read never: a timeout of the socket alone never fires. It gives up after 20 seconds."""
    srv = socket.create_server(("127.0.0.1", 0))
    srv.settimeout(0.05)

    def serve() -> None:
        peers: list[socket.socket] = []
        end = time.monotonic() + 20
        record = b"\x16\x03\x03\x40\x00"  # a handshake record of 16 kB: the client waits for all of it
        sent: dict[int, int] = {}
        while not stop.is_set() and time.monotonic() < end:
            with contextlib.suppress(TimeoutError, OSError):
                peers.append(srv.accept()[0])
            for p in peers:
                n = sent.get(p.fileno(), 0)
                with contextlib.suppress(OSError):
                    p.sendall(record[n : n + 1] if n < len(record) else b"\x00")
                sent[p.fileno()] = n + 1
            time.sleep(0.05)
        for p in peers:
            p.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return srv, thread


@pytest.mark.xdist_group("scale")  # a measure of wall-clock time
def test_a_slow_connection_and_a_tls_handshake_that_dribbles_on_two_addresses_stop_at_the_total_limit() -> None:
    stop = threading.Event()
    srv, thread = _dribbler(stop)
    port = srv.getsockname()[1]
    seen: list[tuple[str, float]] = []

    def connect(address: str, p: int, timeout: float) -> socket.socket:
        """A slow TCP connection: it takes most of the time it may have."""
        seen.append((address, timeout))
        time.sleep(timeout * 0.9)
        return socket.create_connection(("127.0.0.1", port), timeout=timeout)

    try:
        start = time.monotonic()
        with pytest.raises(net.CallError) as failed:
            net.post(guard(), "https://other.example/hook", b"{}", {}, resolver=lambda h, p: [PUBLIC, "203.0.113.8"],
                     connect=connect, connect_seconds=1.2, total_seconds=2.0)  # fmt: skip
        took = time.monotonic() - start
        assert failed.value.code == "timeout"
        assert took < 10, took  # the server holds an uncut call for 20 s; a busy machine can stand still for seconds
        assert [address for address, _ in seen] == [PUBLIC, "203.0.113.8"]
        # The second address gets what is left of the total (the first took at least 0.9 * 1.2 s), not 1.2 s more.
        assert seen[1][1] <= 2.0 - 0.9 * seen[0][1], seen
    finally:
        stop.set()
        thread.join(5)
        srv.close()
