"""Phase 7, step 8: email (roadmap 7.3, part 2; migration 0086; ADR 0074).

A small SMTP server written in this test with the standard library (`smtpd` is gone since Python 3.12) gets the mails
of the sender (`cairn.notify.mail`), on 127.0.0.1, plain or behind STARTTLS with the test-only certificate of
tests/data/tls.

- A notification gives one plain-text mail with a link built from CAIRN_PUBLIC_URL; the pump sends it.
- 20 notifications of one pass give one mail with 20 lines; 25 give 20 lines and "and 5 more".
- A 451 is tried again (1 minute later, then sent); a 550 fails at once.
- With no SMTP host nothing is queued, and the settings say email is not set up.
- The address is in no log line, no span and no delivery row (captured).
- A person who turned email off gets none; `email_my_items` decides the mails of the seeded trigger my-items.
- French texts when the language is fr.
- CR or LF in an item name cannot add a header; the policy SMTP refuses a header with a line end.
- STARTTLS against the local server with the test-only certificate; a certificate for another host is refused.
- The settings endpoints: a reader saves their own settings (the mark `x-cairn-own-notification-settings`, pinned);
  a sign-in with no person cannot save; the channels are for administrators and hold no secret; the test mail goes
  to the administrator's own address.
- The SMTP settings are checked at start: `none` only for a server on this machine, a sender is required.
- Review: a password that is not ASCII, or any unexpected error, is a short code and the pass goes on (no text of an
  exception kept); STARTTLS, AUTH or SMTPUTF8 not offered each have their own code; a greeting that is not 220 is the
  answer; only plain ASCII addresses are sent to (`bad_address` fails at once); a person who lost read access gets
  no mail; passes at the same time send each mail once (`skip locked` in take_emails and queue_emails); one mail ends
  within its time limit when the server stalls in the TLS handshake or after STARTTLS, or the name lookup hangs.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import base64
import dataclasses
import email
import email.policy
import json
import socket
import ssl
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from cairn.app import create_app
from cairn.config import ConfigError, Settings
from cairn.jobs import worker
from cairn.jobs.registry import JobContext
from cairn.notify import mail, texts
from cairn.telemetry import Telemetry
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_jobs import with_worker
from test_tenancy_rls import Estate, _new_database, build, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "email test"}
PUBLIC_URL = "https://cairn.corp.example"
ALMA = "alma.alpha@corp.example"
TLS = Path(__file__).parent / "data" / "tls"
IP_CERT = TLS / "test-only-cert.pem"  # for 127.0.0.1
IP_KEY = TLS / "test-only-key.pem"
OTHER_CERT = TLS / "test-only-other-cert.pem"  # for other.example only
OTHER_KEY = TLS / "test-only-other-key.pem"


# --- A small SMTP server --------------------------------------------------------------------------------------------


@dataclass
class Received:
    sender: str
    to: list[str]
    data: bytes
    tls: bool
    auth: str | None

    @property
    def message(self) -> EmailMessage:
        parsed = email.message_from_bytes(self.data, policy=email.policy.default)
        assert isinstance(parsed, EmailMessage)
        return parsed


@dataclass
class SmtpServer:
    """One SMTP server on 127.0.0.1 (a thread per connection). `rcpt` is the answer to RCPT TO; with a certificate it
    offers STARTTLS. `greeting` is its first line; `auth` False: it offers no AUTH. `stall_after_starttls`: it says
    yes to STARTTLS, then never answers the TLS handshake (until it stops). `connections` counts the connections."""

    cert: Path | None = None
    key: Path | None = None
    rcpt: str = "250 2.1.5 ok"
    greeting: str = "220 test.local ESMTP"
    auth: bool = True
    stall_after_starttls: bool = False
    received: list[Received] = field(default_factory=list)
    connections: int = 0
    stopped: threading.Event = field(default_factory=threading.Event)
    listener: socket.socket = field(default_factory=lambda: socket.create_server(("127.0.0.1", 0)))

    @property
    def port(self) -> int:
        return int(self.listener.getsockname()[1])

    def start(self) -> None:
        threading.Thread(target=self._accept, daemon=True).start()

    def stop(self) -> None:
        self.stopped.set()
        self.listener.close()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:  # noqa: C901 (one SMTP dialogue)
        sock: socket.socket = conn
        tls = False
        auth: str | None = None
        sender, to = "", []
        file = sock.makefile("rb")

        def say(line: str) -> None:
            sock.sendall(line.encode() + b"\r\n")

        try:
            say(self.greeting)
            while line := file.readline():
                words = line.decode().rstrip("\r\n")
                verb = words.split(" ", 1)[0].upper()
                if verb == "EHLO":
                    offers = ["test.local", *(["AUTH PLAIN"] if self.auth else []), "8BITMIME"]
                    if self.cert is not None and not tls:
                        offers.insert(1, "STARTTLS")
                    for n, offer in enumerate(offers):
                        say(("250 " if n == len(offers) - 1 else "250-") + offer)
                elif verb == "STARTTLS" and self.cert is not None:
                    say("220 2.0.0 go ahead")
                    if self.stall_after_starttls:
                        self.stopped.wait(60)
                        return
                    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                    context.load_cert_chain(self.cert, self.key)
                    sock = context.wrap_socket(conn, server_side=True)
                    file = sock.makefile("rb")
                    tls = True
                elif verb == "AUTH":
                    auth = base64.b64decode(words.split(" ")[2]).decode()
                    say("235 2.7.0 ok")
                elif verb == "MAIL":
                    sender, to = words.split(":", 1)[1].strip(" <>").split(">")[0], []
                    say("250 2.1.0 ok")
                elif verb == "RCPT":
                    if self.rcpt.startswith("250"):
                        to.append(words.split(":", 1)[1].strip(" <>"))
                    say(self.rcpt)
                elif verb == "DATA":
                    say("354 end with a dot")
                    body = b""
                    while (part := file.readline()) not in (b".\r\n", b""):
                        body += part[1:] if part.startswith(b"..") else part
                    self.received.append(Received(sender, to, body, tls, auth))
                    say("250 2.0.0 queued")
                elif verb == "QUIT":
                    say("221 2.0.0 bye")
                    return
                elif verb in ("RSET", "NOOP"):
                    say("250 2.0.0 ok")
                else:
                    say("502 5.5.2 not known")
        except OSError, ssl.SSLError:
            return
        finally:
            sock.close()


@pytest.fixture
def server() -> Iterator[SmtpServer]:
    s = SmtpServer()
    s.start()
    yield s
    s.stop()


@pytest.fixture
def tls_server() -> Iterator[SmtpServer]:
    s = SmtpServer(cert=IP_CERT, key=IP_KEY)
    s.start()
    yield s
    s.stop()


# --- Helpers ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "notify_mail")


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("notify-email-key-1")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def sql(url: str, query: bytes, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(query, params).fetchall()


def collect(url: str, email_on: bool = True) -> dict[str, object]:
    return as_dict(sql(url, b"select notify.collect(100000, %s)", email_on)[0][0])


def smtp_of(s: SmtpServer, **extra: object) -> mail.Smtp:
    values: dict[str, object] = {"host": "127.0.0.1", "port": s.port, "tls": "none", "sender": "cairn@corp.example"}
    return mail.Smtp(**(values | extra))  # type: ignore[arg-type]


def open_api(url: str, method: str, path: str, body: object = None, settings: Settings | None = None) -> Answer:
    async def scenario(api: Api) -> Answer:
        return await api(method, path, body=body, headers=ADMIN)

    return run(settings or Settings(database_url=url), scenario)


def as_user(url: str, key: TestKey, user: str, role: str, method: str, path: str, body: object = None,
            **settings: object) -> Answer:  # fmt: skip
    who = token(key, user, role)

    async def scenario(api: Api) -> Answer:
        return await api(method, path, body=body, token=who, headers={"X-Change-Reason": "email test"})

    return run(dataclasses.replace(oidc(url), **settings), scenario, FakeIssuer([key]))  # type: ignore[arg-type]


def estate(url: str, isolated: bool = False) -> Estate:
    """The estate of tests/test_tenancy_rls.py (read isolation off unless `isolated`), its change sets read, Alma with
    an address and a trigger that tells her of every new item."""
    e = build(url, isolated=isolated)
    collect(url)
    ok(open_api(url, "PATCH", f"/people/{e.alma}", {"email": ALMA}))
    body = {"code": "tell-alma", "name": "Tell Alma", "event_types": ["ci.created"], "action": "notify",
            "recipients": {"people": [e.alma]}}  # fmt: skip
    ok(open_api(url, "POST", "/triggers", body), 201)
    collect(url)
    return e


def add_items(url: str, org: str, *names: str) -> None:
    """One change set per item: each makes its own line."""
    with psycopg.connect(url) as conn:
        for name in names:
            conn.execute(b"select cmdb.begin_change('ana', 'items for the mail test', null, null, 'ui')")
            conn.execute(
                b"insert into cmdb.ci (class_id, name, lifecycle, org_id) select k.id, %s, 'active', %s "
                b"from cmdb.ci_class k where k.code = 'application'",
                (name, org),
            )
            conn.commit()


def emails(url: str) -> list[dict[str, object]]:
    rows = sql(url, b"select to_jsonb(d) from notify.delivery d where d.channel = 'email' order by d.id")
    return [as_dict(r[0]) for r in rows]


def mailer(url: str, smtp: mail.Smtp | None, clock: mail.Clock, telemetry: Telemetry | None = None,
           passes: int = 1) -> mail.Mailed:  # fmt: skip
    """`passes` passes at the same time (on one pool of 4 connections); what they did, added."""

    async def go(w: worker.Worker) -> mail.Mailed:
        ctx = JobContext(1, "notify.pump", 1, worker.log, w.db)
        done = await asyncio.gather(*(mail.send_pass(ctx, smtp, clock, PUBLIC_URL, 20) for _ in range(passes)))
        total = mail.Mailed()
        for one in done:
            for name in ("taken", "released", "sent", "retry", "failed"):
                setattr(total, name, getattr(total, name) + getattr(one, name))
        return total

    return with_worker(url, go, telemetry=telemetry)


def lines_of(m: EmailMessage) -> list[str]:
    return [x for x in m.get_content().splitlines() if x.startswith("- ")]


# --- One mail per person and pass ------------------------------------------------------------------------------------


def test_a_notification_gives_one_plain_text_mail_with_a_link_from_the_public_url(
    database: str, server: SmtpServer
) -> None:
    e = estate(database)
    add_items(database, e.retail, "mail-alpha-1")
    assert collect(database)["emails"] == 1
    [row] = emails(database)
    assert row["person_id"] == e.alma and row["state"] == "queued" and len(row["notification_ids"]) == 1  # type: ignore[arg-type]
    now = datetime.now(UTC) + timedelta(seconds=2)
    done = mailer(database, smtp_of(server), lambda: now)
    assert (done.taken, done.sent) == (1, 1)
    [got] = server.received
    assert got.to == [ALMA] and got.sender == "cairn@corp.example"
    m = got.message
    assert m.get_content_type() == "text/plain" and not m.is_multipart()
    assert m["To"] == ALMA and "mail-alpha-1" in str(m["Subject"])
    [ci] = sql(database, b"select id::text from cmdb.ci where name = 'mail-alpha-1'")
    body = m.get_content()
    assert "mail-alpha-1 was created by ana" in body
    assert f"{PUBLIC_URL}/ui/cis/{ci[0]}" in body
    assert f"{PUBLIC_URL}/ui/notification-settings" in body
    assert "<" not in body  # plain text: no markup
    row = emails(database)[0]
    assert (row["state"], row["last_status"], row["attempts"]) == ("sent", 250, 1)
    # Sent once: the next pass takes nothing.
    assert mailer(database, smtp_of(server), lambda: now + timedelta(minutes=5)).taken == 0


@pytest.mark.parametrize(("count", "shown", "more"), [(20, 20, 0), (25, 20, 5)])
def test_many_notifications_in_one_pass_give_one_mail_of_at_most_20_lines(
    database: str, server: SmtpServer, count: int, shown: int, more: int
) -> None:
    e = estate(database)
    add_items(database, e.retail, *(f"mail-bulk-{n:02}" for n in range(count)))
    made = collect(database)
    assert made["notifications"] == count and made["emails"] == 1
    [row] = emails(database)
    assert len(row["notification_ids"]) == shown and row["more_lines"] == more  # type: ignore[arg-type]
    now = datetime.now(UTC) + timedelta(seconds=2)
    assert mailer(database, smtp_of(server), lambda: now).sent == 1
    [got] = server.received
    m = got.message
    assert len(lines_of(m)) == shown
    assert ("and 5 more." in m.get_content()) == (more == 5)
    assert str(m["Subject"]) == f"Cairn: {count} notifications"


def test_the_pump_queues_and_sends_the_mails_within_its_run(database: str, server: SmtpServer) -> None:
    e = estate(database)
    add_items(database, e.retail, "mail-pump-1")
    settings = Settings(database_url=database, smtp_host="127.0.0.1", smtp_port=server.port, smtp_tls="none",
                        smtp_from="cairn@corp.example", public_url=PUBLIC_URL)  # fmt: skip

    async def pump(w: worker.Worker) -> object:
        from cairn.notify import jobs

        return await jobs.pump(JobContext(1, "notify.pump", 1, worker.log, w.db, settings), {"seconds": 50})

    result = with_worker(database, pump)
    assert isinstance(result, dict) and result["emails_sent"] == 1, result
    assert len(server.received) == 1 and "mail-pump-1" in server.received[0].message.get_content()


# --- Retries ---------------------------------------------------------------------------------------------------------


def test_a_451_is_tried_again_and_a_550_fails_at_once(database: str, server: SmtpServer) -> None:
    e = estate(database)
    add_items(database, e.retail, "mail-retry-1")
    collect(database)
    now = datetime.now(UTC) + timedelta(seconds=2)
    server.rcpt = "451 4.3.0 try again later"
    done = mailer(database, smtp_of(server), lambda: now)
    assert (done.taken, done.retry, done.sent) == (1, 1, 0)
    row = emails(database)[0]
    assert (row["state"], row["last_status"], row["last_error"]) == ("queued", 451, "smtp_refused")
    assert datetime.fromisoformat(str(row["next_attempt_at"])) == now + timedelta(minutes=1)
    assert mailer(database, smtp_of(server), lambda: now + timedelta(seconds=30)).taken == 0  # not due yet
    server.rcpt = "250 2.1.5 ok"
    assert mailer(database, smtp_of(server), lambda: now + timedelta(minutes=1)).sent == 1
    assert emails(database)[0]["state"] == "sent" and len(server.received) == 1

    add_items(database, e.retail, "mail-refused-1")
    collect(database)
    server.rcpt = "550 5.1.1 no such mailbox"
    done = mailer(database, smtp_of(server), lambda: now + timedelta(minutes=2))
    assert (done.taken, done.failed) == (1, 1)
    row = emails(database)[1]
    assert (row["state"], row["last_status"], row["attempts"]) == ("failed", 550, 1)
    assert mailer(database, smtp_of(server), lambda: now + timedelta(days=3)).taken == 0


def test_a_server_that_is_down_is_tried_again(database: str) -> None:
    e = estate(database)
    add_items(database, e.retail, "mail-down-1")
    collect(database)
    closed = socket.create_server(("127.0.0.1", 0))
    port = int(closed.getsockname()[1])
    closed.close()
    now = datetime.now(UTC) + timedelta(seconds=2)
    smtp = mail.Smtp("127.0.0.1", port, "none", "cairn@corp.example")
    assert mailer(database, smtp, lambda: now).retry == 1
    row = emails(database)[0]
    assert (row["state"], row["last_error"], row["last_status"]) == ("queued", "connect", None)


# --- Off, settings, privacy ------------------------------------------------------------------------------------------


def test_with_no_smtp_host_nothing_is_queued_and_the_settings_say_so(database: str, key: TestKey) -> None:
    e = estate(database)
    add_items(database, e.retail, "mail-off-1")
    made = collect(database, email_on=False)
    assert made["notifications"] == 1 and made["emails"] == 0
    assert emails(database) == []
    assert sql(database, b"select count(*) from notify.notification where mail_pending") == [(0,)]
    # Turning email on later does not send the old lines.
    assert collect(database)["changes"] == 0 and emails(database) == []
    assert mailer(database, None, lambda: datetime.now(UTC)).taken == 0
    mine = ok(as_user(database, key, "alma", "rssi", "GET", "/me/notification-settings"))
    assert mine == {"person": True, "address": True, "email_set_up": False, "email_mentions": True,
                    "email_my_items": False, "email_alerts": True, "language": "en"}  # fmt: skip
    channels = ok(as_user(database, key, "olga", "admin", "GET", "/notification-channels"))
    assert as_dict(channels["email"])["set_up"] is False
    reply = as_user(database, key, "olga", "admin", "POST", "/notification-channels/email/test")
    assert reply.status == 409 and "not set up" in str(reply.body)


def test_the_address_is_in_no_log_line_span_or_delivery_row(database: str, server: SmtpServer) -> None:
    e = estate(database)
    add_items(database, e.retail, "mail-privacy-1")
    collect(database)
    server.rcpt = "451 4.3.0 later"
    spans, logs = InMemorySpanExporter(), InMemoryLogRecordExporter()
    tel = Telemetry.create(Settings(database_url=database, log_level="DEBUG"), span_exporters=[spans],
                           log_exporters=[logs])  # fmt: skip
    now = datetime.now(UTC) + timedelta(seconds=2)
    try:
        mailer(database, smtp_of(server), lambda: now, telemetry=tel)
        server.rcpt = "250 2.1.5 ok"
        mailer(database, smtp_of(server), lambda: now + timedelta(minutes=1), telemetry=tel)
        tel.tracer_provider.force_flush()
        tel.logger_provider.force_flush()
    finally:
        tel.shutdown()
    assert len(server.received) == 1
    sends = [s for s in spans.get_finished_spans() if s.name == "smtp send"]
    assert [dict(s.attributes or {}).get("server.address") for s in sends] == ["127.0.0.1", "127.0.0.1"]
    text = "\n".join(
        [json.dumps({"n": s.name, "a": dict(s.attributes or {}), "e": [dict(x.attributes or {}) for x in s.events]},
                    default=str) for s in spans.get_finished_spans()]
        + [json.dumps({"b": r.log_record.body, "a": dict(r.log_record.attributes or {})}, default=str)
           for r in logs.get_finished_logs()]
    )  # fmt: skip
    assert "email sent" in text and "email not sent" in text
    for leak in (ALMA, "alma.alpha", "corp.example>"):
        assert leak not in text, leak
    rows = json.dumps(sql(database, b"select to_jsonb(d) from notify.delivery d"), default=str)
    assert ALMA not in rows and "alma.alpha" not in rows


def test_a_person_who_turned_email_off_gets_none(database: str, server: SmtpServer, key: TestKey) -> None:
    e = estate(database)
    off = {"email_mentions": True, "email_my_items": False, "email_alerts": False, "language": "en"}
    saved = ok(as_user(database, key, "alma", "rssi", "PUT", "/me/notification-settings", off))
    assert saved["email_alerts"] is False and saved["person"] is True
    add_items(database, e.retail, "mail-quiet-1")
    made = collect(database)
    assert made["notifications"] == 1 and made["emails"] == 0 and emails(database) == []
    # Turned off after the mail was queued: the line is not sent either.
    ok(as_user(database, key, "alma", "rssi", "PUT", "/me/notification-settings", off | {"email_alerts": True}))
    add_items(database, e.retail, "mail-quiet-2")
    assert collect(database)["emails"] == 1
    ok(as_user(database, key, "alma", "rssi", "PUT", "/me/notification-settings", off))
    now = datetime.now(UTC) + timedelta(seconds=2)
    assert mailer(database, smtp_of(server), lambda: now).failed == 1
    assert server.received == [] and emails(database)[0]["last_error"] == "no_lines"


def test_the_seeded_trigger_my_items_follows_email_my_items(database: str, server: SmtpServer, key: TestKey) -> None:
    e = estate(database)
    ok(open_api(database, "PATCH", "/triggers/my-items", {"enabled": True}))
    ok(open_api(database, "POST", f"/cis/{e.alpha_app}/contacts", {"party_id": e.alma, "role": "owner"}), 201)
    collect(database)
    ok(open_api(database, "PATCH", f"/cis/{e.alpha_app}", {"lifecycle": "retired"}))
    made = collect(database)
    assert made["notifications"] == 1 and made["emails"] == 0  # email_my_items is off by default
    on = {"email_mentions": True, "email_my_items": True, "email_alerts": True, "language": "en"}
    ok(as_user(database, key, "alma", "rssi", "PUT", "/me/notification-settings", on))
    ok(open_api(database, "PATCH", f"/cis/{e.alpha_app}", {"lifecycle": "active"}))
    collect(database)
    ok(open_api(database, "PATCH", f"/cis/{e.alpha_app}", {"lifecycle": "retired"}))
    assert collect(database)["emails"] == 1
    now = datetime.now(UTC) + timedelta(seconds=2)
    assert mailer(database, smtp_of(server), lambda: now).sent == 1
    assert "alpha-app is now retired" in server.received[0].message.get_content()


def test_french_texts_when_the_language_is_fr(database: str, server: SmtpServer, key: TestKey) -> None:
    e = estate(database)
    fr = {"email_mentions": True, "email_my_items": False, "email_alerts": True, "language": "fr"}
    assert ok(as_user(database, key, "alma", "rssi", "PUT", "/me/notification-settings", fr))["language"] == "fr"
    add_items(database, e.retail, "mail-fr-1", "mail-fr-2")
    collect(database)
    now = datetime.now(UTC) + timedelta(seconds=2)
    assert mailer(database, smtp_of(server), lambda: now).sent == 1
    m = server.received[0].message
    body = m.get_content()
    assert "Ce qui est arrivé aux éléments que vous suivez dans Cairn" in body
    assert "mail-fr-1 a été créé par ana" in body
    assert str(m["Subject"]) == "Cairn : 2 notifications"
    assert m.get_content_charset() == "utf-8"


# --- Headers ---------------------------------------------------------------------------------------------------------


def test_cr_or_lf_in_an_item_name_cannot_add_a_header() -> None:
    evil = "app\r\nBcc: spy@evil.example\r\n\r\nInjected body"
    line = texts.Line(id=1, kind="trigger", created_at=datetime.now(UTC), organization="Alpha\nRetail",
                      ci_id="0190a0a0-0000-7000-8000-000000000001", item_count=1, change_set_id=1,
                      params={"types": ["ci.created"], "actor": "ana\rx", "item": {"name": evil}})  # fmt: skip
    built = texts.lines_mail([line], 0, "en", PUBLIC_URL)
    assert "\r" not in built.subject and "\n" not in built.subject
    m = mail.message("cairn@corp.example", ALMA, built)
    raw = m.as_bytes()
    parsed = email.message_from_bytes(raw, policy=email.policy.default)
    assert parsed["Bcc"] is None and list(parsed.keys()).count("To") == 1
    headers = raw.decode().split("\r\n\r\n", 1)[0].split("\r\n")
    assert not any(h.lower().startswith("bcc:") for h in headers), headers
    assert str(parsed["Subject"]).startswith("Cairn: app Bcc: spy@evil.example Injected body")
    # In the body too, the name stays on its line.
    assert not any(x.startswith("Bcc:") for x in parsed.get_content().splitlines())
    # A subject given with a line end is made one line; a header set with a line end is refused by the policy.
    assert "\n" not in str(mail.message("cairn@corp.example", ALMA, texts.Mail("a\r\nBcc: x@y", "b"))["Subject"])
    with pytest.raises(ValueError, match="linefeed|carriage"):
        mail.message("cairn@corp.example", "a@b.example\r\nBcc: x@y", built)


# --- TLS -------------------------------------------------------------------------------------------------------------


def test_starttls_with_the_test_only_certificate_and_a_password(
    database: str, tls_server: SmtpServer, tmp_path: Path
) -> None:
    e = estate(database)
    add_items(database, e.retail, "mail-tls-1")
    collect(database)
    now = datetime.now(UTC) + timedelta(seconds=2)
    secret = "s3cr3t-smtp-pw"  # noqa: S105 (a test value)
    smtp = smtp_of(tls_server, tls="starttls", ca_bundle=str(IP_CERT), user="cairn",
                   environ={"CAIRN_SECRET_SMTP_PASSWORD": secret}, secrets_dir=str(tmp_path))  # fmt: skip
    assert mailer(database, smtp, lambda: now).sent == 1
    [got] = tls_server.received
    assert got.tls and got.auth == f"\0cairn\0{secret}"
    # A missing password is tried again, with a clear code and no mail.
    add_items(database, e.retail, "mail-tls-2")
    collect(database)
    smtp = dataclasses.replace(smtp, environ={})
    assert mailer(database, smtp, lambda: now + timedelta(seconds=1)).retry == 1
    assert emails(database)[1]["last_error"] == "secret_missing" and len(tls_server.received) == 1


def test_a_certificate_for_another_host_is_refused(database: str, tmp_path: Path) -> None:
    other = SmtpServer(cert=OTHER_CERT, key=OTHER_KEY)
    other.start()
    try:
        e = estate(database)
        add_items(database, e.retail, "mail-tls-bad")
        collect(database)
        now = datetime.now(UTC) + timedelta(seconds=2)
        smtp = smtp_of(other, tls="starttls", ca_bundle=str(OTHER_CERT))
        assert mailer(database, smtp, lambda: now).retry == 1
        assert emails(database)[0]["last_error"] == "tls" and other.received == []
        # Without the authority, the certificate of 127.0.0.1 is refused too: TLS is always checked.
        assert mail._send(smtp_of(other, tls="starttls"), EmailMessage(), ALMA).error == "tls"
    finally:
        other.stop()


# --- The API ---------------------------------------------------------------------------------------------------------

SMTP_SETTINGS: dict[str, object] = {"smtp_host": "smtp.corp.example", "smtp_port": 587, "smtp_tls": "starttls",
                                    "smtp_from": "cairn@corp.example", "smtp_user": "cairn"}  # fmt: skip


def test_readers_save_their_own_settings_and_a_sign_in_with_no_person_cannot(database: str, key: TestKey) -> None:
    e = estate(database)
    fr = {"email_mentions": False, "email_my_items": True, "email_alerts": True, "language": "fr"}
    for role in ("risk-manager", "rssi", "it-manager"):
        saved = ok(as_user(database, key, "alma", role, "PUT", "/me/notification-settings", fr, **SMTP_SETTINGS))
        assert saved == fr | {"person": True, "address": True, "email_set_up": True}
    assert sql(database, b"select person_id::text, language from notify.person_setting") == [(e.alma, "fr")]
    # Zelda has no address: she may save, and the page says Cairn has no address for her.
    zelda = ok(as_user(database, key, "zelda", "rssi", "GET", "/me/notification-settings"))
    assert zelda["person"] is True and zelda["address"] is False and zelda["language"] == "en"
    # No person for this sign-in: the defaults, and nothing to save.
    nobody = ok(as_user(database, key, "nobody", "rssi", "GET", "/me/notification-settings"))
    assert nobody["person"] is False
    assert as_user(database, key, "nobody", "rssi", "PUT", "/me/notification-settings", fr).status == 409
    # Sign-in off: nobody is a person.
    assert ok(open_api(database, "GET", "/me/notification-settings"))["person"] is False
    assert open_api(database, "PUT", "/me/notification-settings", fr).status == 409
    bad = as_user(database, key, "alma", "rssi", "PUT", "/me/notification-settings", fr | {"language": "de"})
    assert bad.status == 422


def test_the_channels_are_for_administrators_and_hold_no_secret(database: str, key: TestKey) -> None:
    estate(database)
    extra = SMTP_SETTINGS | {"webhook_allowed_hosts": ("hooks.corp.example",), "public_url": PUBLIC_URL}
    assert as_user(database, key, "alma", "product-owner", "GET", "/notification-channels", **extra).status == 403
    found = ok(as_user(database, key, "olga", "admin", "GET", "/notification-channels", **extra))
    assert found == {
        "email": {"set_up": True, "host": "smtp.corp.example", "port": 587, "tls": "starttls",
                  "sender": "cairn@corp.example", "sign_in": True},
        "webhooks": {"on": True, "allowed_hosts": ["hooks.corp.example"], "allowed_ports": [443, 8443]},
        "public_url": PUBLIC_URL,
    }  # fmt: skip
    assert "password" not in json.dumps(found)
    reply = as_user(database, key, "alma", "product-owner", "POST", "/notification-channels/email/test", **extra)
    assert reply.status == 403


def test_the_test_mail_goes_to_the_administrators_own_address(database: str, key: TestKey, server: SmtpServer) -> None:
    e = estate(database)
    reply = as_user(database, key, "olga", "admin", "POST", "/notification-channels/email/test", **SMTP_SETTINGS)
    assert reply.status == 409 and "no email address" in str(reply.body)
    ok(open_api(database, "PATCH", f"/people/{e.olga}", {"email": "olga@corp.example"}))
    queued = ok(as_user(database, key, "olga", "admin", "POST", "/notification-channels/email/test",
                        **SMTP_SETTINGS), 202)  # fmt: skip
    assert queued["state"] == "queued"
    [row] = emails(database)
    assert row["test"] is True and row["person_id"] == e.olga and row["notification_ids"] == []
    now = datetime.now(UTC) + timedelta(seconds=2)
    assert mailer(database, smtp_of(server), lambda: now).sent == 1
    [got] = server.received
    assert got.to == ["olga@corp.example"] and str(got.message["Subject"]) == "Cairn: test mail"


def test_only_saving_the_own_settings_carries_the_mark_of_own_notification_settings() -> None:
    """`x-cairn-own-notification-settings` opens a write to the read-only roles: pin the list, in the app and in the
    committed OpenAPI file."""
    from cairn.auth.api import is_own_notification_settings

    def routes(items: list[object]) -> Iterator[object]:
        for item in items:
            inner = getattr(item, "original_router", None) or item
            if hasattr(inner, "routes"):
                yield from routes(list(inner.routes))
            else:
                yield item

    every = list(routes(list(create_app(Settings(database_url="postgresql://?host=/nonexistent")).routes)))
    marked = {(m, str(getattr(r, "path", ""))) for r in every if is_own_notification_settings(r)
              for m in getattr(r, "methods", set())}  # fmt: skip
    assert marked == {("PUT", "/me/notification-settings")}
    spec = json.loads((Path(__file__).parent.parent / "openapi.json").read_text(encoding="utf-8"))
    mark = "x-cairn-own-notification-settings"
    in_spec = {(method.upper(), path) for path, item in spec["paths"].items() for method, operation in item.items()
               if isinstance(operation, dict) and operation.get(mark) is True}  # fmt: skip
    assert in_spec == {("PUT", "/me/notification-settings")}


# --- Settings of the deployer ----------------------------------------------------------------------------------------


def test_the_smtp_settings_are_checked_at_start() -> None:
    base = {"CAIRN_DATABASE_URL": "postgresql://db/cairn"}
    assert not Settings.from_env(base).email_on
    on = Settings.from_env(base | {"CAIRN_SMTP_HOST": "smtp.corp.example", "CAIRN_SMTP_FROM": "cairn@corp.example"})
    assert on.email_on and (on.smtp_port, on.smtp_tls) == (587, "starttls")
    local = Settings.from_env(base | {"CAIRN_SMTP_HOST": "127.0.0.1", "CAIRN_SMTP_TLS": "none",
                                      "CAIRN_SMTP_FROM": "cairn@corp.example", "CAIRN_SMTP_PORT": "2525"})  # fmt: skip
    assert (local.smtp_tls, local.smtp_port) == ("none", 2525)
    for bad, words in (
        ({"CAIRN_SMTP_HOST": "smtp.corp.example", "CAIRN_SMTP_TLS": "none", "CAIRN_SMTP_FROM": "a@b.example"},
         "only for a server on this machine"),
        ({"CAIRN_SMTP_HOST": "smtp.corp.example"}, "CAIRN_SMTP_FROM is required"),
        ({"CAIRN_SMTP_HOST": "smtp.corp.example", "CAIRN_SMTP_FROM": "Cairn <a@b.example>"}, "plain email address"),
        ({"CAIRN_SMTP_HOST": "smtp.corp.example", "CAIRN_SMTP_FROM": "a@b.example\nBcc: x@y"}, "plain email"),
        ({"CAIRN_SMTP_HOST": "smtp.corp.example", "CAIRN_SMTP_FROM": "a@b.example", "CAIRN_SMTP_TLS": "ssl"},
         "CAIRN_SMTP_TLS"),
    ):  # fmt: skip
        with pytest.raises(ConfigError, match=words):
            Settings.from_env(base | bad)


def test_under_read_isolation_a_person_reads_and_writes_only_their_own_settings(database: str, key: TestKey) -> None:
    e = build(database, isolated=True)
    collect(database)
    fr = {"email_mentions": False, "email_my_items": True, "email_alerts": False, "language": "fr"}
    assert ok(as_user(database, key, "alma", "rssi", "PUT", "/me/notification-settings", fr))["language"] == "fr"
    assert ok(as_user(database, key, "alma", "product-owner", "PUT", "/me/notification-settings", fr))["person"]
    zelda = ok(as_user(database, key, "zelda", "rssi", "GET", "/me/notification-settings"))
    assert zelda["language"] == "en" and zelda["email_alerts"] is True  # not Alma's row
    assert ok(as_user(database, key, "alma", "rssi", "GET", "/me/notification-settings"))["email_alerts"] is False
    rows = sql(database, b"select person_id::text from notify.person_setting")
    assert rows == [(e.alma,)]


# --- Review of step 8: failures are short codes, the time limit holds in every step, each mail goes once ------------


def queued(url: str, count: int) -> Estate:
    """The estate with `count` emails queued for Alma (one pass of the collector each)."""
    e = estate(url)
    for n in range(count):
        add_items(url, e.retail, f"mail-queued-{n}")
        assert collect(url)["emails"] == 1
    return e


def test_a_password_that_is_not_ascii_is_a_short_code_and_the_pass_goes_on(
    database: str, tls_server: SmtpServer, tmp_path: Path
) -> None:
    """smtplib sends the password in ASCII only: before the fix its UnicodeEncodeError left the pass (the other mails
    stayed leased) and the job kept its text, with a sign of the password."""
    queued(database, 2)
    secret = "pässwörd-xyz"  # noqa: S105 (a test value)
    smtp = smtp_of(tls_server, tls="starttls", ca_bundle=str(IP_CERT), user="cairn",
                   environ={"CAIRN_SECRET_SMTP_PASSWORD": secret}, secrets_dir=str(tmp_path))  # fmt: skip
    spans, logs = InMemorySpanExporter(), InMemoryLogRecordExporter()
    tel = Telemetry.create(Settings(database_url=database, log_level="DEBUG"), span_exporters=[spans],
                           log_exporters=[logs])  # fmt: skip
    now = datetime.now(UTC) + timedelta(seconds=2)
    try:
        done = mailer(database, smtp, lambda: now, telemetry=tel)
        tel.tracer_provider.force_flush()
        tel.logger_provider.force_flush()
    finally:
        tel.shutdown()
    assert (done.taken, done.retry) == (2, 2) and tls_server.received == []
    assert [(r["state"], r["last_error"]) for r in emails(database)] == [("queued", "auth_not_ascii")] * 2
    text = json.dumps([dict(s.attributes or {}) for s in spans.get_finished_spans()]
                      + [[r.log_record.body, dict(r.log_record.attributes or {})] for r in logs.get_finished_logs()],
                      default=str) + json.dumps(emails(database), default=str)  # fmt: skip
    for leak in ("ä", "\\u00e4", "xyz", "UnicodeEncodeError", "codec"):
        assert leak not in text, leak


def test_an_unexpected_error_of_one_mail_never_stops_the_pass_nor_keeps_its_text(
    database: str, server: SmtpServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    queued(database, 2)
    first = min(int(str(r["id"])) for r in emails(database))
    real = mail._deliver

    def deliver(smtp: mail.Smtp, d: mail._Taken, public_url: str | None) -> mail._Answer:
        if d.id == first:
            raise RuntimeError("secret text of the error")
        return real(smtp, d, public_url)

    monkeypatch.setattr(mail, "_deliver", deliver)
    now = datetime.now(UTC) + timedelta(seconds=2)
    done = mailer(database, smtp_of(server), lambda: now)
    assert (done.taken, done.retry, done.sent) == (2, 1, 1) and len(server.received) == 1
    rows = {int(str(r["id"])): r for r in emails(database)}
    assert (rows[first]["state"], rows[first]["last_error"]) == ("queued", "smtp_error")
    assert "secret text" not in json.dumps(emails(database), default=str)


def test_starttls_not_offered_sends_nothing(database: str, server: SmtpServer) -> None:
    queued(database, 1)
    now = datetime.now(UTC) + timedelta(seconds=2)
    assert mailer(database, smtp_of(server, tls="starttls"), lambda: now).retry == 1
    assert server.received == [] and emails(database)[0]["last_error"] == "starttls_missing"


def test_each_not_supported_cause_has_its_own_code(server: SmtpServer) -> None:
    server.auth = False
    smtp = smtp_of(server, user="cairn", environ={"CAIRN_SECRET_SMTP_PASSWORD": "pw"})
    assert mail._send(smtp, EmailMessage(), ALMA).error == "auth_missing"
    assert mail._send(smtp_of(server, tls="starttls"), EmailMessage(), ALMA).error == "starttls_missing"
    assert mail._send(smtp_of(server, sender="jörg@corp.example"), EmailMessage(), ALMA).error == "smtputf8_missing"
    assert server.received == []


@pytest.mark.parametrize(("greeting", "state", "code"), [("554 5.7.1 go away", "failed", 554),
                                                         ("421 4.3.2 busy", "queued", 421)])  # fmt: skip
def test_a_greeting_that_is_not_220_is_the_answer_of_the_server(
    database: str, server: SmtpServer, greeting: str, state: str, code: int
) -> None:
    queued(database, 1)
    server.greeting = greeting
    now = datetime.now(UTC) + timedelta(seconds=2)
    mailer(database, smtp_of(server), lambda: now)
    row = emails(database)[0]
    assert (row["state"], row["last_status"], row["last_error"]) == (state, code, "smtp_refused")
    assert server.received == []


def test_only_plain_ascii_addresses_are_sent_to() -> None:
    for good in (ALMA, "a.b+c@x.example", "o'neil@corp.example", "x@localhost"):
        assert mail.address_ok(good), good
    for bad in ("jörg@x.example", "x<evil@e.example>", "a b@x.example", "a,b@x.example", '"a"@x.example',
                "a@b@x.example", "a@", "@x.example", "a@x.example\n", "a@-x.example",
                "a" * 65 + "@x.example"):  # fmt: skip
        assert not mail.address_ok(bad), bad


@pytest.mark.parametrize("address", ["jörg@corp.example", "x<evil@e.example>"])
def test_an_address_cairn_does_not_send_to_fails_at_once_and_nothing_goes_out(
    database: str, server: SmtpServer, address: str
) -> None:
    e = queued(database, 1)
    ok(open_api(database, "PATCH", f"/people/{e.alma}", {"email": address}))  # the party module takes it
    now = datetime.now(UTC) + timedelta(seconds=2)
    assert mailer(database, smtp_of(server), lambda: now).failed == 1
    row = emails(database)[0]
    assert (row["state"], row["last_error"], row["attempts"]) == ("failed", "bad_address", 1)
    assert server.connections == 0 and server.received == []


def test_a_person_who_lost_read_access_gets_no_mail_of_those_lines(database: str, server: SmtpServer) -> None:
    e = estate(database, isolated=True)
    add_items(database, e.retail, "mail-access-1")
    assert collect(database)["emails"] == 1
    grant = sql(database, b"select id from rights.org_grant where party_id = %s and org_id = %s", e.alma, e.retail)
    assert open_api(database, "DELETE", f"/grants/{grant[0][0]}").status in (200, 204)
    now = datetime.now(UTC) + timedelta(seconds=2)
    assert mailer(database, smtp_of(server), lambda: now).failed == 1
    assert server.received == [] and emails(database)[0]["last_error"] == "no_lines"


def test_two_passes_at_once_send_each_mail_once(database: str, server: SmtpServer) -> None:
    queued(database, 6)
    now = datetime.now(UTC) + timedelta(seconds=2)
    done = mailer(database, smtp_of(server), lambda: now, passes=3)
    assert (done.taken, done.sent) == (6, 6)
    assert len(server.received) == 6
    assert [(r["state"], r["attempts"]) for r in emails(database)] == [("sent", 1)] * 6


def test_take_emails_skips_an_email_that_another_pass_holds(database: str, server: SmtpServer) -> None:
    queued(database, 3)
    held = min(int(str(r["id"])) for r in emails(database))
    now = datetime.now(UTC) + timedelta(seconds=2)
    with psycopg.connect(database) as other:
        other.execute(b"select id from notify.delivery where id = %s for update", (held,))
        assert mailer(database, smtp_of(server), lambda: now).sent == 2  # does not wait for the lock
        other.rollback()
    rows = {int(str(r["id"])): r for r in emails(database)}
    assert (rows[held]["state"], rows[held]["attempts"]) == ("queued", 0)
    assert mailer(database, smtp_of(server), lambda: now).sent == 1
    assert len(server.received) == 3


def test_queue_emails_skips_a_line_that_another_pass_holds(database: str) -> None:
    e = estate(database)
    add_items(database, e.retail, "mail-lock-1", "mail-lock-2", "mail-lock-3")
    assert collect(database)["emails"] == 1
    sql(database, b"delete from notify.delivery where channel = 'email' returning id")
    ids = [int(str(r[0])) for r in sql(database, b"update notify.notification set mail_pending = true "
                                       b"where person_id = %s returning id", e.alma)]  # fmt: skip
    assert len(ids) == 3
    held = min(ids)
    with psycopg.connect(database) as other:
        other.execute(b"select id from notify.notification where id = %s for update", (held,))
        assert sql(database, b"select notify.queue_emails(true)") == [(1,)]
        other.rollback()
    assert sql(database, b"select mail_pending from notify.notification where id = %s", held) == [(True,)]
    assert sql(database, b"select notify.queue_emails(true)") == [(1,)]
    queued_ids = sorted(int(str(i)) for r in emails(database) for i in r["notification_ids"])  # type: ignore[attr-defined]
    assert queued_ids == sorted(ids)  # each line in one mail only
    assert [r["notification_ids"] for r in emails(database)][1] == [held]


# The time limit of one mail, in every step. The limit of the tests is 1 second; each wait of the client is
# CONNECT_SECONDS (10): before the fix each of these took 10 seconds or more.

LIMIT = 1.0


def timed_send(smtp: mail.Smtp) -> tuple[float, mail._Answer]:
    started = time.monotonic()
    answer = mail._send(smtp, EmailMessage(), ALMA)
    return time.monotonic() - started, answer


@pytest.mark.xdist_group("scale")  # a wall-clock limit
def test_a_server_that_stalls_in_the_tls_handshake_is_cut_at_the_time_limit() -> None:
    silent = socket.create_server(("127.0.0.1", 0))  # never accepts: the TCP connection is made, TLS never answers
    try:
        port = int(silent.getsockname()[1])
        smtp = mail.Smtp("127.0.0.1", port, "tls", "cairn@corp.example", ca_bundle=str(IP_CERT), seconds=LIMIT)
        took, answer = timed_send(smtp)
    finally:
        silent.close()
    assert answer.error == "timeout" and took < LIMIT + 2.0, (took, answer)


@pytest.mark.xdist_group("scale")  # a wall-clock limit
def test_a_server_that_stalls_after_starttls_is_cut_at_the_time_limit() -> None:
    stalling = SmtpServer(cert=IP_CERT, key=IP_KEY, stall_after_starttls=True)
    stalling.start()
    try:
        smtp = smtp_of(stalling, tls="starttls", ca_bundle=str(IP_CERT), seconds=LIMIT)
        took, answer = timed_send(smtp)
    finally:
        stalling.stop()
    assert answer.error == "timeout" and took < LIMIT + 2.0, (took, answer)
    assert stalling.received == []


@pytest.mark.xdist_group("scale")  # a wall-clock limit
def test_a_name_lookup_that_hangs_holds_neither_the_pass_nor_sends_late(
    database: str, server: SmtpServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    queued(database, 1)
    release, finished = threading.Event(), threading.Event()
    answers: list[mail._Answer] = []
    real_lookup, real_send = mail._getaddrinfo, mail._send

    def lookup(*args: object) -> object:
        release.wait(30)
        return real_lookup(*args)  # type: ignore[arg-type]

    def send(smtp: mail.Smtp, msg: EmailMessage, to: str) -> mail._Answer:
        try:
            answers.append(real_send(smtp, msg, to))
            return answers[-1]
        finally:
            finished.set()

    monkeypatch.setattr(mail, "_getaddrinfo", lookup)
    monkeypatch.setattr(mail, "_send", send)
    now = datetime.now(UTC) + timedelta(seconds=2)

    async def go(w: worker.Worker) -> tuple[float, mail.Mailed]:
        started = time.monotonic()
        done = await mail.send_pass(JobContext(1, "notify.pump", 1, worker.log, w.db), smtp_of(server, seconds=LIMIT),
                                    lambda: now, PUBLIC_URL, 20)  # fmt: skip
        took = time.monotonic() - started
        release.set()  # the lookup ends late: the thread stops before it connects
        return took, done

    took, done = with_worker(database, go)
    assert done.retry == 1 and emails(database)[0]["last_error"] == "timeout"
    assert took < LIMIT + 1 + 3.0, took  # the limit, a second for the thread, and the time of the database
    assert finished.wait(10)
    assert [a.error for a in answers] == ["timeout"] and server.connections == 0
