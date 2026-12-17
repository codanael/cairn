"""The sender of the mails of the notify module (phase 7 step 8, migration 0086, ADR 0074), run by the job
`notify.pump`. Standard library only: `smtplib` and `email.message`, the blocking calls in a thread.

The SMTP server is the deployer's (`CAIRN_SMTP_HOST`, `CAIRN_SMTP_PORT` 587, `CAIRN_SMTP_TLS`, `CAIRN_SMTP_USER`,
`CAIRN_SMTP_FROM`); with no host the email channel is off and nothing is queued. The password is the secret named
`smtp-password` (`cairn.secrets.read_secret`: `CAIRN_SECRET_SMTP_PASSWORD` or a file), read at each mail, only when a
user is set. TLS is `starttls` (the default) or `tls`, always checked (system authorities plus `CAIRN_CA_BUNDLE`,
TLS 1.2 at least, the host name of the certificate); `none` is accepted only for a server on this machine. Time
limits: `CONNECT_SECONDS` for each wait, and every mail ends within `TOTAL_SECONDS` (a timer shuts the socket).

A pass takes the emails that are due (`notify.take_emails`: `skip locked` and a lease), builds each mail in the
language of its person (`cairn.notify.texts`, plain text, the policy `email.policy.SMTP`: a header with a line end is
refused, and every text of the data is on one line already), sends it, and records the SMTP answer
(`notify.record_email`): 2xx sent; 4xx, a broken connection or a time limit tried again on the schedule of webhooks;
5xx failed at once. It keeps to the deadline of its run as the sender of webhooks does (`cairn.notify.send`) and gives
back what it did not send.

The address of a person is read when the mail is sent and is only given to the SMTP server: never stored in a
delivery, never in a log line, a span or an error message (an exception of smtplib may hold it: only its code is
kept). Logs and spans hold the delivery id, the attempt, the host of the server, the SMTP code and a short error code.
"""

import asyncio
import smtplib
import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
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
    "message",
    "send_pass",
]

PASSWORD_SECRET = "smtp-password"  # noqa: S105 (the name of the secret, not a secret)
CONNECT_SECONDS = 10.0
TOTAL_SECONDS = 30.0
LEASE_SECONDS = 300
CALL_SECONDS = TOTAL_SECONDS + 2  # the longest one mail takes: the call, then its record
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


@contextmanager
def _shut_at(client: smtplib.SMTP, seconds: float) -> Iterator[None]:
    """Shut the socket of `client` after `seconds`: a server that answers byte by byte cannot hold the worker."""

    def stop() -> None:
        sock = client.sock
        if sock is not None:
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

    timer = threading.Timer(seconds, stop)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


def _refused_code(exc: smtplib.SMTPRecipientsRefused) -> int | None:
    for value in exc.recipients.values():
        if isinstance(value, tuple) and value and isinstance(value[0], int):
            return value[0]
    return None


def _send(smtp: Smtp, msg: EmailMessage, to: str) -> _Answer:
    """Send one mail (in a thread: it blocks). The SMTP code of the last answer and a short error code."""
    password: str | None = None
    if smtp.user:
        try:
            password = read_secret(PASSWORD_SECRET, smtp.environ, smtp.secrets_dir)
        except KeyError:
            return _Answer(None, "secret_missing")
    context = net.tls_context(smtp.ca_bundle)
    client: smtplib.SMTP = (
        smtplib.SMTP_SSL(timeout=CONNECT_SECONDS, context=context)
        if smtp.tls == "tls"
        else smtplib.SMTP(timeout=CONNECT_SECONDS)
    )
    try:
        with _shut_at(client, TOTAL_SECONDS):
            client.connect(smtp.host, smtp.port)
            client.ehlo()
            if smtp.tls == "starttls":
                client.starttls(context=context)
                client.ehlo()
            if smtp.user and password is not None:
                client.login(smtp.user, password)
            client.send_message(msg, from_addr=smtp.sender, to_addrs=[to])
            with suppress(smtplib.SMTPException, OSError):  # sent already
                client.quit()
        return _Answer(250, None)
    except smtplib.SMTPRecipientsRefused as exc:
        return _Answer(_refused_code(exc), "smtp_refused")
    except smtplib.SMTPNotSupportedError:
        return _Answer(None, "starttls_missing")
    except smtplib.SMTPResponseException as exc:
        code = exc.smtp_code if isinstance(exc.smtp_code, int) and 100 <= exc.smtp_code <= 599 else None
        return _Answer(code, "smtp_refused" if code is not None else "smtp_error")
    except ssl.SSLError, ssl.CertificateError:
        return _Answer(None, "tls")
    except smtplib.SMTPServerDisconnected:
        return _Answer(None, "io")
    except smtplib.SMTPException:
        return _Answer(None, "smtp_error")
    except TimeoutError:
        return _Answer(None, "timeout")
    except socket.gaierror:
        return _Answer(None, "dns")
    except OSError:
        return _Answer(None, "connect")
    finally:
        with suppress(OSError):
            client.close()


def _mail_of(d: _Taken, public_url: str | None) -> texts.Mail:
    if d.test:
        return texts.test_mail(d.language, public_url)
    return texts.lines_mail(d.lines, d.more, d.language, public_url)


def _deliver(smtp: Smtp, d: _Taken, public_url: str | None) -> _Answer:
    if not d.to:
        return _Answer(None, "no_address")
    if not d.test and not d.lines:
        return _Answer(None, "no_lines")
    try:
        msg = message(smtp.sender, d.to, _mail_of(d, public_url))
    except ValueError, TypeError:
        return _Answer(None, "bad_address")
    return _send(smtp, msg, d.to)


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
    asked = min(limit, int((end - monotonic()) // CALL_SECONDS))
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
        if end - monotonic() < CALL_SECONDS:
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
            answer = await asyncio.to_thread(_deliver, smtp, d, public_url)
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
