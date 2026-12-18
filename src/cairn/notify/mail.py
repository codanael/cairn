"""The sender of the mails of the notify module (phase 7 step 8, migration 0086, ADR 0074), run by the job
`notify.pump`. Standard library only: `smtplib` and `email.message`, the blocking calls in a thread.

The SMTP server is the deployer's (`CAIRN_SMTP_HOST`, `CAIRN_SMTP_PORT` 587, `CAIRN_SMTP_TLS`, `CAIRN_SMTP_USER`,
`CAIRN_SMTP_FROM`); with no host the email channel is off and nothing is queued. The password is the secret named
`smtp-password` (`cairn.secrets.read_secret`: `CAIRN_SECRET_SMTP_PASSWORD` or a file), read at each mail, only when a
user is set. TLS is `starttls` (the default) or `tls`, always checked (system authorities plus `CAIRN_CA_BUNDLE`,
TLS 1.2 at least, the host name of the certificate); `none` is accepted only for a server on this machine. Time
limits: `CONNECT_SECONDS` for each wait, and every mail ends within `TOTAL_SECONDS`, in every step: the timer starts
before anything else, the connection never waits past it, and when it ends it shuts the TCP socket (a copy of it, which
still works after TLS took the first one). The name of this side in EHLO is the domain of the sender (no name lookup of
its own). A name lookup that hangs cannot hold the pass: it waits at most the time limit and a second for the thread,
and the thread stops before it connects.

A pass takes the emails that are due (`notify.take_emails`: `skip locked` and a lease), builds each mail in the
language of its person (`cairn.notify.texts`, plain text, the policy `email.policy.SMTP`: a header with a line end is
refused, and every text of the data is on one line already), sends it, and records the SMTP answer
(`notify.record_email`): 2xx sent; 4xx, a broken connection, a time limit or a setting to fix (`tls`, `secret_missing`,
`starttls_missing`, `auth_missing`, ...) tried again on the schedule of webhooks; 5xx and an address Cairn does not send
to (`bad_address`: not plain ASCII, or with `<`, `>`, a space, a comma or a quote) failed at once. It keeps to the
deadline of its run as the sender of webhooks does (`cairn.notify.send`) and gives back what it did not send.

The address of a person is read when the mail is sent and is only given to the SMTP server: never stored in a
delivery, never in a log line, a span or an error message. No text of an exception is ever kept (one of smtplib may
hold the address or the password): only a short code, and no exception leaves a pass. Logs and spans hold the
delivery id, the attempt, the host of the server, the SMTP code and a short error code.
"""

import asyncio
import re
import smtplib
import socket
import ssl
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formatdate, make_msgid
from typing import Literal

from opentelemetry.trace import SpanKind, Status, StatusCode
from pydantic import BaseModel

from cairn import net
from cairn.config import Settings, SmtpTls
from cairn.jobs.api import JobContext
from cairn.notify import store, texts
from cairn.secrets import read_secret

__all__ = [
    "CALL_SECONDS",
    "CONNECT_SECONDS",
    "PASSWORD_SECRET",
    "TOTAL_SECONDS",
    "Mailed",
    "Smtp",
    "address_ok",
    "message",
    "send_pass",
]

PASSWORD_SECRET = "smtp-password"  # noqa: S105 (the name of the secret, not a secret)
CONNECT_SECONDS = 10.0
TOTAL_SECONDS = 30.0
LEASE_SECONDS = 300
CALL_MARGIN = 2.0  # after the time limit of one mail: the thread gives its answer, then the record
CALL_SECONDS = TOTAL_SECONDS + CALL_MARGIN  # the longest one mail takes: the call, then its record
MAX_PASS_SECONDS = LEASE_SECONDS - 60

Clock = Callable[[], datetime]
Monotonic = Callable[[], float]
Outcome = Literal["sent", "retry", "failed"]


@dataclass(frozen=True)
class Smtp:
    """The SMTP server of the deployer, from the settings; a test gives its own secrets."""

    host: str
    port: int
    tls: SmtpTls
    sender: str
    user: str | None = None
    ca_bundle: str | None = None
    environ: Mapping[str, str] | None = None
    secrets_dir: str | None = None
    seconds: float = TOTAL_SECONDS  # the time limit of one mail; a test gives a short one

    @property
    def call_seconds(self) -> float:
        return self.seconds + CALL_MARGIN

    @classmethod
    def of(cls, settings: Settings | None) -> Smtp | None:
        """The server of these settings; None when the email channel is off (no host)."""
        if settings is None or settings.smtp_host is None or settings.smtp_from is None:
            return None
        return cls(settings.smtp_host, settings.smtp_port, settings.smtp_tls, settings.smtp_from,
                   settings.smtp_user, settings.ca_bundle)  # fmt: skip


class _Taken(BaseModel):
    id: int
    attempt: int
    test: bool
    to: str | None
    language: texts.Language
    lines: list[texts.Line]
    more: int

    def __repr__(self) -> str:  # never the address, also not in a traceback
        return f"_Taken(id={self.id}, attempt={self.attempt})"

    __str__ = __repr__


@dataclass
class Mailed:
    """What a pass did: emails taken, and their outcomes."""

    taken: int = 0
    full: bool = False  # it took as many as it asked for: there may be more
    released: int = 0  # taken, not sent before the deadline, given back
    sent: int = 0
    retry: int = 0
    failed: int = 0


@dataclass(frozen=True)
class _Answer:
    code: int | None
    error: str | None


def message(sender: str, to: str, mail: texts.Mail) -> EmailMessage:
    """One plain-text mail (UTF-8). The policy SMTP refuses a header that holds a line end, and the subject is made one
    line by `texts.plain` before: a name of the data can never add a header."""
    msg = EmailMessage(policy=SMTP_POLICY)
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = texts.plain(mail.subject, texts.SUBJECT_MAX)
    msg["Date"] = formatdate(localtime=False, usegmt=True)
    msg["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2] or None)
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(mail.body, subtype="plain", charset="utf-8")
    return msg


_HELO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", re.ASCII)  # a host name
_ADDRESS = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]{1,64}@" + _HELO.pattern, re.ASCII)
_getaddrinfo = socket.getaddrinfo  # a test may make the name lookup slow


def address_ok(to: str) -> bool:
    """A plain ASCII address, the only form Cairn sends to: one `@`, no space, comma, quote, `<` or `>`, at most 254
    signs. Anything else (`jörg@x`, `x<evil@e.example>`) is `bad_address` and fails at once."""
    return len(to) <= 254 and _ADDRESS.fullmatch(to) is not None


def _helo_name(sender: str) -> str:
    """The name of this side in EHLO: the domain of the sender, else `cairn`; never `socket.getfqdn()`, a name lookup
    outside the time limit."""
    domain = sender.rpartition("@")[2]
    return domain if _HELO.fullmatch(domain) else "cairn"


class _Limit:
    """The time limit of one mail, started before anything else. When it ends, it shuts the TCP socket of the mail:
    a copy (`dup`) of it, kept when it is made, so that it still works after `wrap_socket` (`tls`, STARTTLS) took the
    first one. No socket is made after the end, and a connection never waits past it."""

    def __init__(self, seconds: float) -> None:
        self.end = time.monotonic() + seconds
        self.fired = False
        self._lock = threading.Lock()
        self._closed = False
        self._socks: list[socket.socket] = []
        self._timer = threading.Timer(seconds, self._fire)
        self._timer.daemon = True
        self._timer.start()

    def left(self) -> float:
        return self.end - time.monotonic()

    def _fire(self) -> None:
        with self._lock:
            self.fired = True
            for sock in self._socks:
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)

    def open(self, host: str, port: int, timeout: float | None) -> socket.socket:
        """A TCP connection to `host`, each wait at most `timeout` and never past the end."""
        wait = CONNECT_SECONDS if timeout is None else timeout
        last: OSError | None = None
        for family, kind, proto, _, address in _getaddrinfo(host, port, 0, socket.SOCK_STREAM):
            left = self.left()
            if left <= 0:
                raise TimeoutError("time limit")
            sock = socket.socket(family, kind, proto)
            try:
                sock.settimeout(min(wait, left))
                sock.connect(address)
                sock.settimeout(wait)
                self._keep(sock)
            except OSError as exc:
                sock.close()
                last = exc
                if isinstance(exc, TimeoutError):
                    raise
                continue
            return sock
        raise last if last is not None else OSError("no address")

    def _keep(self, sock: socket.socket) -> None:
        with self._lock:
            if self.fired or self._closed:
                raise TimeoutError("time limit")
            self._socks.append(sock.dup())

    def close(self) -> None:
        self._timer.cancel()
        with self._lock:
            self._closed = True
            for sock in self._socks:
                with suppress(OSError):
                    sock.close()
            self._socks.clear()


class _Plain(smtplib.SMTP):
    """SMTP (`starttls`, `none`) whose socket is made under the time limit."""

    def __init__(self, limit: _Limit, helo: str) -> None:
        self._limit = limit
        super().__init__(local_hostname=helo, timeout=CONNECT_SECONDS)

    def _get_socket(self, host: str, port: int, timeout: float | None) -> socket.socket:
        return self._limit.open(host, port, timeout)


class _Ssl(smtplib.SMTP_SSL):
    """SMTP over TLS from the start (`tls`); the handshake runs under the time limit too."""

    def __init__(self, limit: _Limit, helo: str, context: ssl.SSLContext) -> None:
        self._limit = limit
        super().__init__(local_hostname=helo, timeout=CONNECT_SECONDS, context=context)

    def _get_socket(self, host: str, port: int, timeout: float | None) -> socket.socket:
        raw = self._limit.open(host, port, timeout)
        try:
            return self.context.wrap_socket(raw, server_hostname=host)
        except BaseException:
            raw.close()
            raise


def _refused_code(exc: smtplib.SMTPRecipientsRefused) -> int | None:
    for value in exc.recipients.values():
        if isinstance(value, tuple) and value and isinstance(value[0], int):
            return value[0]
    return None


def _code(value: object) -> int | None:
    return value if isinstance(value, int) and 100 <= value <= 599 else None


Step = Literal["connect", "starttls", "auth", "send"]
_NOT_SUPPORTED: dict[Step, str] = {"connect": "smtp_error", "starttls": "starttls_missing", "auth": "auth_missing",
                                   "send": "smtputf8_missing"}  # fmt: skip


def _send(smtp: Smtp, msg: EmailMessage, to: str) -> _Answer:
    """Send one mail (in a thread: it blocks), within `smtp.seconds` in every step. The SMTP code of the last answer
    and a short error code. The text of an exception is never kept: it may hold the address or the password."""
    limit = _Limit(smtp.seconds)
    client: smtplib.SMTP | None = None
    step: Step = "connect"
    try:
        password: str | None = None
        if smtp.user:
            try:
                password = read_secret(PASSWORD_SECRET, smtp.environ, smtp.secrets_dir)
            except KeyError:
                return _Answer(None, "secret_missing")
        context = net.tls_context(smtp.ca_bundle)
        helo = _helo_name(smtp.sender)
        client = _Ssl(limit, helo, context) if smtp.tls == "tls" else _Plain(limit, helo)
        greeting, _ = client.connect(smtp.host, smtp.port)
        if greeting != 220:
            code = _code(greeting)
            return _Answer(code, "smtp_refused" if code is not None else "smtp_error")
        client.ehlo()
        if smtp.tls == "starttls":
            step = "starttls"
            client.starttls(context=context)
            client.ehlo()
        if smtp.user and password is not None:
            step = "auth"
            try:
                client.login(smtp.user, password)
            except UnicodeError:  # smtplib sends the user and password in ASCII only
                return _Answer(None, "auth_not_ascii")
        step = "send"
        client.send_message(msg, from_addr=smtp.sender, to_addrs=[to])
        with suppress(Exception):  # sent already
            client.quit()
        return _Answer(250, None)
    except Exception as exc:  # noqa: BLE001 (every failure is a short code: never the text of the exception)
        if limit.fired:
            return _Answer(None, "timeout")
        return _failure(exc, step)
    finally:
        if client is not None:
            with suppress(Exception):
                client.close()
        limit.close()


def _failure(exc: Exception, step: Step) -> _Answer:
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return _Answer(_refused_code(exc), "smtp_refused")
    if isinstance(exc, smtplib.SMTPNotSupportedError):
        return _Answer(None, _NOT_SUPPORTED[step])
    if isinstance(exc, smtplib.SMTPResponseException):
        code = _code(exc.smtp_code)
        return _Answer(code, "smtp_refused" if code is not None else "smtp_error")
    if isinstance(exc, ssl.SSLError | ssl.CertificateError):
        return _Answer(None, "tls")
    if isinstance(exc, smtplib.SMTPServerDisconnected):
        return _Answer(None, "io")
    if isinstance(exc, smtplib.SMTPException):
        return _Answer(None, "smtp_error")
    if isinstance(exc, TimeoutError):
        return _Answer(None, "timeout")
    if isinstance(exc, socket.gaierror):
        return _Answer(None, "dns")
    if isinstance(exc, OSError):
        return _Answer(None, "connect")
    return _Answer(None, "smtp_error")


def _mail_of(d: _Taken, public_url: str | None) -> texts.Mail:
    if d.test:
        return texts.test_mail(d.language, public_url)
    return texts.lines_mail(d.lines, d.more, d.language, public_url)


def _deliver(smtp: Smtp, d: _Taken, public_url: str | None) -> _Answer:
    if not d.to:
        return _Answer(None, "no_address")
    if not address_ok(d.to):
        return _Answer(None, "bad_address")
    if not d.test and not d.lines:
        return _Answer(None, "no_lines")
    try:
        msg = message(smtp.sender, d.to, _mail_of(d, public_url))
    except ValueError, TypeError:
        return _Answer(None, "bad_address")
    return _send(smtp, msg, d.to)


async def _guarded(smtp: Smtp, d: _Taken, public_url: str | None) -> _Answer:
    """`_deliver` in a thread, never longer than the time limit of one mail and a second: a name lookup that hangs
    cannot hold the pass (the thread then stops before it connects). No exception leaves: one mail can never stop the
    pass, and the text of an exception (it may hold the address or the password) is never kept."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(_deliver, smtp, d, public_url), smtp.seconds + 1)
    except TimeoutError:
        return _Answer(None, "timeout")
    except Exception:  # noqa: BLE001 (see above)
        return _Answer(None, "smtp_error")


async def send_pass(
    ctx: JobContext,
    smtp: Smtp | None,
    clock: Clock,
    public_url: str | None = None,
    limit: int = 20,
    deadline: float | None = None,
    monotonic: Monotonic = time.monotonic,
) -> Mailed:
    """Take up to `limit` emails due at `clock()` whose sending fits before `deadline` (`monotonic()` seconds), send
    each, record each outcome at `clock()`; give back those not sent when the deadline comes. Nothing is taken while
    the email channel is off (`smtp` None)."""
    done = Mailed()
    if smtp is None:
        return done
    end = monotonic() + MAX_PASS_SECONDS
    end = end if deadline is None else min(deadline, end)
    call = smtp.call_seconds
    asked = min(limit, int((end - monotonic()) // call))
    if asked <= 0:
        return done
    params = {"now": clock(), "limit": asked, "lease": LEASE_SECONDS}
    rows = await ctx.fetch("notify take emails", store.TAKE_EMAILS, params)
    taken = [_Taken.model_validate(r) for r in rows] if isinstance(rows, list) else []
    done.taken = len(taken)
    done.full = len(taken) == asked
    tracer = ctx.tracer("cairn.notify")
    meter = ctx.meter("cairn.notify")
    counted = meter.create_counter("cairn.email.sent", unit="{email}", description="Mails, by outcome")
    timed = meter.create_histogram("cairn.email.duration", unit="s", description="Duration of one mail")
    for index, d in enumerate(taken):
        if end - monotonic() < call:
            rest = [r.id for r in taken[index:]]
            await ctx.fetch("notify release deliveries", store.RELEASE_DELIVERIES, {"ids": rest, "now": clock()})
            done.released = len(rest)
            done.taken -= len(rest)
            ctx.log.info("emails given back at the time limit", extra={"notify_released": len(rest)})
            break
        start = time.perf_counter()
        with tracer.start_as_current_span("smtp send", kind=SpanKind.CLIENT) as span:
            span.set_attribute("server.address", smtp.host)
            span.set_attribute("server.port", smtp.port)
            span.set_attribute("cairn.delivery.id", d.id)
            span.set_attribute("cairn.delivery.attempt", d.attempt)
            span.set_attribute("cairn.email.lines", len(d.lines))
            answer = await _guarded(smtp, d, public_url)
            if answer.code is not None:
                span.set_attribute("cairn.smtp.code", answer.code)
            if answer.error is not None:
                span.set_attribute("error.type", answer.error)
                span.set_status(Status(StatusCode.ERROR))
            recorded = await ctx.fetch(
                "notify record email",
                store.RECORD_EMAIL,
                {"id": d.id, "now": clock(), "code": answer.code, "error": answer.error},
            )
        timed.record(time.perf_counter() - start)
        state = recorded.get("state") if isinstance(recorded, dict) else None
        outcome: Outcome
        if state == "sent":
            outcome = "sent"
            done.sent += 1
        elif state == "failed":
            outcome = "failed"
            done.failed += 1
        else:
            outcome = "retry"
            done.retry += 1
        counted.add(1, {"cairn.email.outcome": outcome})
        extra = {
            "delivery_id": d.id,
            "delivery_attempt": d.attempt,
            "smtp_code": answer.code,
            "error_code": answer.error,
            "delivery_outcome": outcome,
            "server_address": smtp.host,
        }
        if outcome == "sent":
            ctx.log.info("email sent", extra=extra)
        else:
            ctx.log.warning("email not sent", extra=extra)
    return done
