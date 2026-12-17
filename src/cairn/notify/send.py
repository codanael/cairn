"""The sender of webhook deliveries (phase 7 step 5, migration 0083, ADR 0071), run by the job `notify.pump`.

Only the job worker sends. A pass takes the deliveries that are due (`notify.take_deliveries`: `skip locked` and a
lease, so a delivery is sent by one worker), calls each webhook through the guard of `cairn.net` (checked again at
every call), and records the outcome (`notify.record_delivery`: the next attempt after 1 min, 5 min, 30 min, 2 h,
6 h, 12 h and 24 h, then failed; 410 turns the webhook off; 3 days of failures too). The time comes from the clock
given to the pass: the tests give theirs, and never sleep.

A pass keeps to a deadline (monotonic seconds; the job gives the end of its run), so that it ends long before the
lease of what it took: it takes only the deliveries whose calls fit before the deadline (one call is at most
`CALL_SECONDS`: the 10 seconds of `cairn.net`, and the time to record it), checks the time again before each call,
and gives back the deliveries it did not call (`notify.release_deliveries`: the attempt is not counted, the lease
ends). Without a deadline a pass ends within `MAX_PASS_SECONDS`, less than the lease.

Signing follows the Standard Webhooks specification (https://www.standardwebhooks.com/), so a receiver may use a
ready library: `webhook-id` (the delivery id, the same at every attempt, to drop doubles), `webhook-timestamp`
(seconds since 1970) and `webhook-signature`: `v1,<base64 of HMAC-SHA256 of "id.timestamp.body">`, one per secret,
separated by a space (the current secret, then the previous one while it is set). A secret is in the form of the
specification: `whsec_` and the base64 of 24 to 64 random bytes; the key is those bytes. Secrets are read by name
(`cairn.secrets.read_secret`) at each call, never stored in the database.

What is logged and traced: the webhook code, the delivery id, the attempt, the host, the status and a short error
code. Never the path or the query of the address (they may hold a token), the body or a secret.
"""

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

from opentelemetry.trace import SpanKind, Status, StatusCode
from pydantic import BaseModel, JsonValue

from cairn import net
from cairn.jobs.api import JobContext
from cairn.notify import store
from cairn.secrets import read_secret

__all__ = ["CALL_SECONDS", "LEASE_SECONDS", "MAX_PASS_SECONDS", "Sent", "Transport", "secret_key", "send_pass", "sign"]

LEASE_SECONDS = 300  # a taken delivery waits this long before another worker may take it again
CALL_SECONDS = net.TOTAL_SECONDS + 2  # the longest one delivery takes: the call, then its record
MAX_PASS_SECONDS = LEASE_SECONDS - 60  # a pass with no deadline ends within this: well before the lease
USER_AGENT = "Cairn-Webhook/1"
SECRET_PREFIX = "whsec_"  # noqa: S105 (the prefix of the form of a secret, not a secret)

Clock = Callable[[], datetime]
Monotonic = Callable[[], float]
Outcome = Literal["sent", "retry", "failed", "refused_host"]


class SecretError(Exception):
    """A secret is not set or not in the form `whsec_<base64>`: `code` is `secret_missing` or `secret_bad`. The
    message names the secret, never its value."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def secret_key(name: str, environ: Mapping[str, str] | None = None, directory: str | None = None) -> bytes:
    """The signing key of the secret `name`: the bytes of the base64 after `whsec_` (24 to 64 of them)."""
    try:
        value = read_secret(name, environ, directory)
    except KeyError as exc:
        raise SecretError("secret_missing", str(exc.args[0]) if exc.args else f"the secret {name} is not set") from None
    if not value.startswith(SECRET_PREFIX):
        raise SecretError("secret_bad", f"the secret {name} must be whsec_ followed by base64 (Standard Webhooks)")
    try:
        key = base64.b64decode(value.removeprefix(SECRET_PREFIX), validate=True)
    except binascii.Error, ValueError:
        raise SecretError("secret_bad", f"the secret {name} is not valid base64 after whsec_") from None
    if not 24 <= len(key) <= 64:
        raise SecretError("secret_bad", f"the secret {name} must hold 24 to 64 bytes (it holds {len(key)})")
    return key


def sign(key: bytes, message_id: str, timestamp: int, body: bytes) -> str:
    """One signature of the Standard Webhooks specification: `v1,<base64 of HMAC-SHA256 of id.timestamp.body>`."""
    digest = hmac.new(key, f"{message_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode()


@dataclass(frozen=True)
class Transport:
    """How calls go out: the system resolver and connection by default; a test gives its own, and its secrets."""

    resolver: net.Resolver | None = None
    connect: net.Connect | None = None
    environ: Mapping[str, str] | None = None
    secrets_dir: str | None = None


class _Taken(BaseModel):
    id: int
    attempt: int
    test: bool
    webhook: str
    url: str
    secret_name: str
    previous_secret_name: str | None
    body: dict[str, JsonValue]


@dataclass
class Sent:
    """What a pass did: deliveries taken, and their outcomes."""

    taken: int = 0
    full: bool = False  # it took as many as it asked for: there may be more
    released: int = 0  # taken, not called before the deadline, given back
    sent: int = 0
    retry: int = 0
    failed: int = 0
    refused: int = 0
    disabled: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Answer:
    status: int | None
    error: str | None
    detail: str | None = None  # a plain message for a secret that is missing or bad: its name, never its value


def _call(guard: net.Guard, d: _Taken, now: datetime, transport: Transport) -> _Answer:
    """One call of a webhook (in a thread: the call blocks): the status of the answer and an error code."""
    try:
        guard.check_url(d.url)  # the cheap check first; net.post checks again, with the addresses
    except net.Refused as exc:
        return _Answer(None, "refused_address" if exc.code == "address" else "refused_host", str(exc))
    try:
        keys = [secret_key(d.secret_name, transport.environ, transport.secrets_dir)]
        if d.previous_secret_name:
            keys.append(secret_key(d.previous_secret_name, transport.environ, transport.secrets_dir))
    except SecretError as exc:
        return _Answer(None, exc.code, str(exc))
    body = json.dumps(d.body, separators=(",", ":"), ensure_ascii=False).encode()
    message_id = str(d.id)
    stamp = int(now.timestamp())
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "webhook-id": message_id,
        "webhook-timestamp": str(stamp),
        "webhook-signature": " ".join(sign(k, message_id, stamp, body) for k in keys),
    }
    try:
        reply = net.post(guard, d.url, body, headers, resolver=transport.resolver, connect=transport.connect)
    except net.Refused as exc:
        code = "refused_address" if exc.code == "address" else "refused_host"
        return _Answer(None, code, str(exc))
    except net.CallError as exc:
        return _Answer(None, exc.code)
    if 200 <= reply.status <= 299:
        return _Answer(reply.status, None)
    if 300 <= reply.status <= 399:
        return _Answer(reply.status, "redirect")
    return _Answer(reply.status, "gone" if reply.status == 410 else "status")


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").removesuffix(".")
    except ValueError:
        return ""


async def send_pass(
    ctx: JobContext,
    guard: net.Guard,
    clock: Clock,
    public_url: str | None = None,
    limit: int = 20,
    transport: Transport | None = None,
    deadline: float | None = None,
    monotonic: Monotonic = time.monotonic,
) -> Sent:
    """Take up to `limit` deliveries due at `clock()` whose calls fit before `deadline` (`monotonic()` seconds), call
    each webhook, record each outcome at `clock()`; give back those not called when the deadline comes. Nothing is
    taken while webhooks are off (no allowed host): the deliveries wait."""
    done = Sent()
    if not guard.on:
        return done
    end = monotonic() + MAX_PASS_SECONDS
    end = end if deadline is None else min(deadline, end)
    fits = int((end - monotonic()) // CALL_SECONDS)
    asked = min(limit, fits)
    if asked <= 0:
        return done
    way = transport or Transport()
    params = {"now": clock(), "limit": asked, "lease": LEASE_SECONDS, "public": public_url}
    rows = await ctx.fetch("notify take deliveries", store.TAKE_DELIVERIES, params)
    taken = [_Taken.model_validate(r) for r in rows] if isinstance(rows, list) else []
    done.taken = len(taken)
    done.full = len(taken) == asked
    tracer = ctx.tracer("cairn.notify")
    meter = ctx.meter("cairn.notify")
    counted = meter.create_counter(
        "cairn.webhook.deliveries", unit="{delivery}", description="Webhook calls, by outcome"
    )
    timed = meter.create_histogram("cairn.webhook.duration", unit="s", description="Duration of one webhook call")
    for index, d in enumerate(taken):
        if end - monotonic() < CALL_SECONDS:
            rest = [r.id for r in taken[index:]]
            back = await ctx.fetch("notify release deliveries", store.RELEASE_DELIVERIES, {"ids": rest, "now": clock()})
            done.released = len(rest)
            done.taken -= len(rest)
            ctx.log.info(
                "webhook deliveries given back at the time limit",
                extra={"notify_released": len(rest), "notify_released_rows": back},
            )
            break
        host = _host(d.url)
        start = time.perf_counter()
        with tracer.start_as_current_span("webhook POST", kind=SpanKind.CLIENT) as span:
            span.set_attribute("http.request.method", "POST")
            span.set_attribute("server.address", host)
            span.set_attribute("cairn.webhook.code", d.webhook)
            span.set_attribute("cairn.delivery.id", d.id)
            span.set_attribute("cairn.delivery.attempt", d.attempt)
            answer = await asyncio.to_thread(_call, guard, d, clock(), way)
            status, error = answer.status, answer.error
            if status is not None:
                span.set_attribute("http.response.status_code", status)
            if error is not None:
                span.set_attribute("error.type", error)
                span.set_status(Status(StatusCode.ERROR))
            recorded = await ctx.fetch(
                "notify record delivery",
                store.RECORD_DELIVERY,
                {"id": d.id, "now": clock(), "status": status, "error": error},
            )
        timed.record(time.perf_counter() - start)
        state = recorded.get("state") if isinstance(recorded, dict) else None
        disabled = recorded.get("disabled") if isinstance(recorded, dict) else None
        outcome: Outcome
        if state == "sent":
            outcome = "sent"
            done.sent += 1
        elif error is not None and error.startswith("refused_"):
            outcome = "refused_host"
            done.refused += 1
        elif state == "failed":
            outcome = "failed"
            done.failed += 1
        else:
            outcome = "retry"
            done.retry += 1
        counted.add(1, {"cairn.webhook.outcome": outcome})
        if isinstance(disabled, str):
            done.disabled.append(d.webhook)
        extra = {
            "webhook_code": d.webhook,
            "delivery_id": d.id,
            "delivery_attempt": d.attempt,
            "http_status": status,
            "error_code": error,
            "delivery_outcome": outcome,
            "server_address": host,
        }
        if answer.detail:
            extra["error_detail"] = answer.detail
        if outcome == "sent":
            ctx.log.info("webhook delivery sent", extra=extra)
        else:
            ctx.log.warning("webhook delivery not sent", extra=extra)
        if isinstance(disabled, str):
            # Step 7 of phase 7 tells the administrators in Cairn; until then the log line and the page say it.
            ctx.log.warning("webhook turned off", extra={"webhook_code": d.webhook, "disabled_reason": disabled})
    return done
