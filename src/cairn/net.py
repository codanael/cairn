"""Calls out of Cairn to an address that an administrator gives: the guard against calls to the wrong place (SSRF)
and one HTTPS POST that keeps to it (ADR 0071). Standard library only.

On premises every target is an internal address, so "refuse private addresses" is the wrong rule. The rule is an
allow list that the deployer sets, plus addresses that are always refused:

1. `CAIRN_WEBHOOK_ALLOWED_HOSTS`: host names (`hooks.corp.example`), suffixes (`.corp.example`: the names under it)
   and networks (`10.20.0.0/16`: addresses written as numbers in the URL). Empty by default: no call goes out. An
   administrator of the application cannot widen it.
2. Always refused, also when allowed: loopback, link-local (169.254.0.0/16 with the metadata address 169.254.169.254,
   fe80::/10), unspecified (0.0.0.0/8, ::), multicast, reserved and broadcast addresses, IPv4 addresses hidden in an
   IPv6 one (::ffff:127.0.0.1, 64:ff9b::/96, 6to4, Teredo, ::/96), the host of `CAIRN_DATABASE_URL` (its name and
   its addresses) and the networks of `CAIRN_WEBHOOK_DENIED_NETS` (the service network of the cluster).
3. `https` only; port 443 or 8443, or the ports of `CAIRN_WEBHOOK_ALLOWED_PORTS`; no user name or password in the
   URL; an IP address only in its usual form (never `2130706433`, `0x7f.1` or `127.1`, which some resolvers read as
   127.0.0.1). A trailing dot of a name (`hooks.corp.example.`) is the same name.
4. The name is resolved once and every address is checked (one refused address refuses the call); the connection goes
   to a checked address, and TLS checks the certificate against the host name of the URL. So a resolver that answers
   differently the second time cannot move the call.
5. No redirect is followed (an answer 3xx is an answer), no proxy is used (`http.client` never reads `HTTPS_PROXY`),
   TLS is always checked (system authorities, plus `CAIRN_CA_BUNDLE`). 5 seconds to connect, 10 seconds in all. The
   answer is read up to 4 kB and dropped.

`Guard.check_url` is the check without the network (on save: a plain message); `post` checks again and calls. Neither
logs anything: the caller logs the host and the status only, never the path, the query or the body.
"""

import contextlib
import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from urllib.parse import urlsplit

__all__ = [
    "DEFAULT_PORTS",
    "MAX_ANSWER",
    "CallError",
    "Connect",
    "Guard",
    "Network",
    "Refused",
    "Reply",
    "Resolver",
    "Target",
    "parse_allowed_hosts",
    "parse_networks",
    "parse_ports",
    "post",
]

Network = ipaddress.IPv4Network | ipaddress.IPv6Network
Address = ipaddress.IPv4Address | ipaddress.IPv6Address
# The addresses of a name, as text (`getaddrinfo`); a test gives its own.
Resolver = Callable[[str, int], Sequence[str]]
# A TCP connection to a checked address: (address, port, timeout in seconds); a test gives its own.
Connect = Callable[[str, int, float], socket.socket]

DEFAULT_PORTS = frozenset({443, 8443})
MAX_ANSWER = 4096  # bytes of an answer that are read, then dropped
CONNECT_SECONDS = 5.0
TOTAL_SECONDS = 10.0

_ALWAYS_REFUSED: tuple[Network, ...] = tuple(
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",  # this network, with the unspecified 0.0.0.0
        "127.0.0.0/8",  # loopback
        "169.254.0.0/16",  # link-local: metadata services (169.254.169.254)
        "224.0.0.0/4",  # multicast
        "240.0.0.0/4",  # reserved, with the broadcast 255.255.255.255
        "::/128",  # unspecified
        "::1/128",  # loopback
        "::/96",  # IPv4-compatible (deprecated): ::127.0.0.1
        "fe80::/10",  # link-local
        "fec0::/10",  # site-local (deprecated)
        "ff00::/8",  # multicast
    )
)
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_NUMERIC_LAST_LABEL = re.compile(r"^(?:[0-9]+|0x[0-9a-f]*)$")


class Refused(ValueError):
    """The address may not be called. `code` is short and stable (for a delivery); the message is plain English for a
    person, and never holds the path, the query or a secret."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class CallError(Exception):
    """The call failed on the way: `code` is one of `dns`, `connect`, `tls`, `timeout` or `io`."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Target:
    """A checked URL: the host as written (lower case, no trailing dot), the port, the path with its query."""

    host: str
    port: int
    path: str
    address: Address | None  # the host is an IP address


@dataclass(frozen=True)
class Reply:
    status: int
    address: str = field(repr=False)  # the address that was called (for tests)


def _name(host: str) -> str:
    return host.lower().removesuffix(".")


def _name_ok(name: str) -> bool:
    labels = name.split(".")
    return 0 < len(name) <= 253 and all(_LABEL.match(label) for label in labels)


def parse_allowed_hosts(text: str | Iterable[str]) -> tuple[tuple[str, ...], tuple[Network, ...]]:
    """The names and suffixes, and the networks, of `CAIRN_WEBHOOK_ALLOWED_HOSTS` (separated by commas or spaces). A
    ValueError says which entry is wrong."""
    entries = re.split(r"[\s,]+", text) if isinstance(text, str) else list(text)
    names: list[str] = []
    nets: list[Network] = []
    for raw in entries:
        entry = raw.strip()
        if not entry:
            continue
        if re.match(r"^[0-9a-fA-F:.]+(/[0-9]+)?$", entry) and (":" in entry or not re.search(r"[a-fA-F]", entry)):
            try:
                nets.append(ipaddress.ip_network(entry, strict=False))
            except ValueError:
                raise ValueError(f"{entry!r} is not a host name, a suffix (.corp.example) or a network") from None
            continue
        name = _name(entry)
        if not _name_ok(name.removeprefix(".")) or _NUMERIC_LAST_LABEL.match(name.rsplit(".", 1)[-1]):
            raise ValueError(f"{entry!r} is not a host name, a suffix (.corp.example) or a network")
        names.append(name)
    return tuple(names), tuple(nets)


def parse_networks(text: str | Iterable[str]) -> tuple[Network, ...]:
    """The networks of `CAIRN_WEBHOOK_DENIED_NETS` (CIDR, separated by commas or spaces)."""
    entries = re.split(r"[\s,]+", text) if isinstance(text, str) else list(text)
    found: list[Network] = []
    for raw in entries:
        if raw.strip():
            try:
                found.append(ipaddress.ip_network(raw.strip(), strict=False))
            except ValueError:
                raise ValueError(f"{raw.strip()!r} is not a network such as 172.30.0.0/16") from None
    return tuple(found)


def parse_ports(text: str | Iterable[int | str]) -> frozenset[int]:
    """The ports of `CAIRN_WEBHOOK_ALLOWED_PORTS`; empty text: 443 and 8443."""
    entries = re.split(r"[\s,]+", text) if isinstance(text, str) else [str(p) for p in text]
    found = set()
    for raw in entries:
        if raw.strip():
            if not raw.strip().isdigit() or not 1 <= int(raw.strip()) <= 65535:
                raise ValueError(f"{raw.strip()!r} is not a port from 1 to 65535")
            found.add(int(raw.strip()))
    return frozenset(found) or DEFAULT_PORTS


def database_hosts(database_url: str) -> tuple[str, ...]:
    """The hosts of a PostgreSQL connection URI (several hosts are separated by commas); none for a local socket."""
    parts = urlsplit(database_url)
    netloc = parts.netloc.rpartition("@")[2]
    hosts = []
    for one in netloc.split(","):
        host = one[1:].partition("]")[0] if one.startswith("[") else one.partition(":")[0]
        if host and not host.startswith("/") and not host.startswith("%2"):
            hosts.append(_name(host))
    return tuple(hosts)


def _embedded_v4(address: Address) -> list[Address]:
    """The IPv4 addresses that an IPv6 address carries (mapped, NAT64, 6to4, Teredo): each is checked too."""
    if not isinstance(address, ipaddress.IPv6Address):
        return []
    found: list[Address] = []
    if address.ipv4_mapped is not None:
        found.append(address.ipv4_mapped)
    if address in _NAT64:
        found.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    if address.sixtofour is not None:
        found.append(address.sixtofour)
    if address.teredo is not None:
        found.extend(address.teredo)
    return found


def _refused_why(address: Address, denied: Sequence[Network]) -> str | None:
    for one in (address, *_embedded_v4(address)):
        if (
            one.is_loopback
            or one.is_link_local
            or one.is_multicast
            or one.is_unspecified
            or (isinstance(one, ipaddress.IPv4Address) and one.is_reserved)
            or any(one in n for n in _ALWAYS_REFUSED if n.version == one.version)
        ):
            return "a loopback, link-local, multicast or reserved address is never called"
        if any(one in n for n in denied if n.version == one.version):
            return "this address is in a network that is never called (CAIRN_WEBHOOK_DENIED_NETS)"
    return None


def _system_resolver(host: str, port: int) -> Sequence[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    return [str(info[4][0]) for info in infos]


def _system_connect(address: str, port: int, timeout: float) -> socket.socket:
    return socket.create_connection((address, port), timeout=timeout)


def _resolve(resolver: Resolver, host: str, port: int, timeout: float) -> list[str]:
    """`resolver(host, port)` in a thread of its own, for at most `timeout` seconds (`getaddrinfo` has no limit)."""
    box: list[Sequence[str] | BaseException] = []

    def run() -> None:
        try:
            box.append(resolver(host, port))
        except BaseException as exc:  # noqa: BLE001 (given back to the caller below)
            box.append(exc)

    worker = threading.Thread(target=run, name="cairn-resolve", daemon=True)
    worker.start()
    worker.join(timeout)
    if not box:
        raise CallError("dns", "the name did not resolve in time")
    found = box[0]
    if isinstance(found, BaseException):
        raise CallError("dns", "the name does not resolve") from None
    return list(dict.fromkeys(found))


@dataclass(frozen=True)
class Guard:
    """Where a call may go. Built from the settings (`cairn.config.Settings.outbound_guard`); empty: nowhere."""

    allowed_names: tuple[str, ...] = ()
    allowed_nets: tuple[Network, ...] = ()
    denied_nets: tuple[Network, ...] = ()
    allowed_ports: frozenset[int] = DEFAULT_PORTS
    denied_hosts: tuple[str, ...] = ()  # the hosts of the database
    ca_bundle: str | None = None

    @classmethod
    def build(
        cls,
        allowed_hosts: str | Iterable[str] = (),
        denied_nets: str | Iterable[str] = (),
        ports: str | Iterable[int | str] = (),
        database_url: str = "",
        ca_bundle: str | None = None,
    ) -> Guard:
        names, nets = parse_allowed_hosts(allowed_hosts)
        return cls(
            allowed_names=names,
            allowed_nets=nets,
            denied_nets=parse_networks(denied_nets),
            allowed_ports=parse_ports(ports),
            denied_hosts=database_hosts(database_url) if database_url else (),
            ca_bundle=ca_bundle,
        )

    @property
    def on(self) -> bool:
        """False when the deployer allowed no host: no call goes out."""
        return bool(self.allowed_names or self.allowed_nets)

    def _name_allowed(self, name: str) -> bool:
        return any(name == a or (a.startswith(".") and name.endswith(a)) for a in self.allowed_names)

    def check_url(self, url: str) -> Target:
        """The URL as a target, or Refused with a plain message. No network: the name is not resolved here."""
        if not self.on:
            raise Refused("off", "webhooks are off: the deployer has allowed no host (CAIRN_WEBHOOK_ALLOWED_HOSTS)")
        if len(url) > 2000 or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
            raise Refused("url", "the address holds a space or a control character, or is longer than 2,000")
        parts = urlsplit(url)
        if parts.scheme.lower() != "https":
            raise Refused("scheme", "the address must start with https://")
        if "@" in parts.netloc or parts.username is not None or parts.password is not None:
            raise Refused("userinfo", "the address may not hold a user name or a password")
        if parts.fragment:
            raise Refused("url", "the address may not hold a fragment (#)")
        try:
            port = parts.port or 443
        except ValueError:
            raise Refused("port", "the port of the address is not a number from 1 to 65535") from None
        if port not in self.allowed_ports:
            ports = ", ".join(str(p) for p in sorted(self.allowed_ports))
            raise Refused("port", f"the port must be one of {ports}")
        raw = parts.hostname or ""
        if not raw:
            raise Refused("host", "the address has no host")
        if "%" in raw:
            raise Refused("host", "an address with a zone (%) is never called")
        host = _name(raw)
        address: Address | None
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is None:
            if not _name_ok(host) or _NUMERIC_LAST_LABEL.match(host.rsplit(".", 1)[-1]):
                raise Refused("host", "the host is not a valid name, or an IP address written in an unusual form")
            if host in self.denied_hosts:
                raise Refused("address", "the host of the database is never called")
            if not self._name_allowed(host):
                raise Refused("host", f"the host {host} is not allowed (CAIRN_WEBHOOK_ALLOWED_HOSTS)")
        else:
            why = _refused_why(address, self.denied_nets)
            if why:
                raise Refused("address", why)
            if str(address) in self.denied_hosts:
                raise Refused("address", "the host of the database is never called")
            if not any(address in n for n in self.allowed_nets if n.version == address.version):
                raise Refused("host", f"the address {address} is not allowed (CAIRN_WEBHOOK_ALLOWED_HOSTS)")
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        return Target(host=host, port=port, path=path, address=address)

    def addresses(
        self, target: Target, resolver: Resolver | None = None, timeout: float = CONNECT_SECONDS
    ) -> list[str]:
        """The checked addresses of `target`, resolved once. Refused when any address is refused, or is one of the
        database; CallError `dns` when the name does not resolve."""
        if target.address is not None:
            return [str(target.address)]
        resolve = resolver or _system_resolver
        found = _resolve(resolve, target.host, target.port, timeout)
        if not found:
            raise CallError("dns", "the name has no address")
        database: set[Address] = set()
        for host in self.denied_hosts:
            try:
                database.add(ipaddress.ip_address(host))
            except ValueError:
                with contextlib.suppress(CallError):
                    database.update(
                        ipaddress.ip_address(a.partition("%")[0]) for a in _resolve(resolve, host, 5432, timeout)
                    )
        checked = []
        for text in found:
            try:
                address = ipaddress.ip_address(text.partition("%")[0])
            except ValueError:
                raise Refused("address", "the name resolves to something that is not an address") from None
            why = _refused_why(address, self.denied_nets)
            if why:
                raise Refused("address", f"the name resolves to a refused address: {why}")
            if address in database:
                raise Refused("address", "the name resolves to the address of the database, which is never called")
            checked.append(str(address))
        return checked

    @cached_property
    def tls(self) -> ssl.SSLContext:
        """TLS as every call uses it: certificates and host names checked, the system authorities plus the file of
        `CAIRN_CA_BUNDLE`, TLS 1.2 at least."""
        context = ssl.create_default_context()
        if self.ca_bundle:
            context.load_verify_locations(cafile=self.ca_bundle)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        return context


class _PinnedHTTPS(http.client.HTTPSConnection):
    """An HTTPS connection to one checked address, with the host name of the URL for SNI and the certificate check.
    No tunnel, no proxy: `connect` is ours."""

    def __init__(self, target: Target, address: str, connect: Connect, tls: ssl.SSLContext, timeout: float) -> None:
        super().__init__(target.host, target.port, timeout=timeout, context=tls)
        self._address = address
        self._open = connect
        self._tls = tls

    def connect(self) -> None:
        raw = self._open(self._address, self.port, float(self.timeout or CONNECT_SECONDS))
        try:
            self.sock = self._tls.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def post(
    guard: Guard,
    url: str,
    body: bytes,
    headers: Mapping[str, str],
    *,
    resolver: Resolver | None = None,
    connect: Connect | None = None,
    connect_seconds: float = CONNECT_SECONDS,
    total_seconds: float = TOTAL_SECONDS,
) -> Reply:
    """POST `body` to `url` after the checks of `guard` (Refused), resolved once, to a checked address (CallError on
    the way). Gives the status of the answer, whatever it is: a redirect is not followed."""
    start = time.monotonic()
    target = guard.check_url(url)
    addresses = guard.addresses(target, resolver, min(connect_seconds, total_seconds))
    opener = connect or _system_connect
    last: CallError | None = None
    for address in addresses:
        left = total_seconds - (time.monotonic() - start)
        if left <= 0:
            raise CallError("timeout", "no answer in time")
        conn = _PinnedHTTPS(target, address, opener, guard.tls, min(connect_seconds, left))
        try:
            conn.connect()
        except ssl.SSLError:
            conn.close()
            raise CallError("tls", "the TLS check failed (certificate, host name or protocol)") from None
        except TimeoutError:
            conn.close()
            last = CallError("timeout", "no connection in time")
            continue
        except OSError:
            conn.close()
            last = CallError("connect", "the connection was refused or failed")
            continue
        return _exchange(conn, target, address, body, headers, start + total_seconds)
    raise last or CallError("connect", "no address could be reached")


def _exchange(
    conn: _PinnedHTTPS, target: Target, address: str, body: bytes, headers: Mapping[str, str], deadline: float
) -> Reply:
    """Send the request on an open connection and read the status and at most MAX_ANSWER bytes, before `deadline`.
    A timer shuts the socket at the deadline, so a server that answers byte by byte cannot hold the call longer."""
    sock = conn.sock
    late = threading.Event()

    def stop() -> None:
        late.set()
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)

    left = deadline - time.monotonic()
    if left <= 0:
        conn.close()
        raise CallError("timeout", "no answer in time")
    timer = threading.Timer(left, stop)
    timer.daemon = True
    timer.start()
    try:
        sock.settimeout(left)
        conn.putrequest("POST", target.path, skip_accept_encoding=True)
        for name, value in headers.items():
            conn.putheader(name, value)
        conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        answer = conn.getresponse()
        answer.read(MAX_ANSWER)
        return Reply(status=answer.status, address=address)
    except (TimeoutError, ssl.SSLError, OSError, http.client.HTTPException) as exc:
        if late.is_set() or isinstance(exc, TimeoutError):
            raise CallError("timeout", "no answer in time") from None
        raise CallError("io", "the connection broke before a whole answer") from None
    finally:
        timer.cancel()
        conn.close()
