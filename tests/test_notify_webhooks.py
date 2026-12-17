"""Phase 7, step 5: webhooks, triggers and deliveries (roadmap 7.2, part 2; migration 0083; ADR 0071).

- An administrator adds a webhook with its first trigger; its address is checked against the allow list of the
  deployer before it is saved (422, a plain message without the path); a product owner gets 403 and reads no row.
- A local HTTPS server (the test-only certificate of tests/data/tls for `other.example`) gets a signed call: the
  signature checks with an implementation of the Standard Webhooks specification written in this test, also with two
  secrets during a change of secret. The body holds no attribute value.
- A wrong secret name is a clear error that names the secret and holds no secret; nothing is sent.
- A 500 is retried at 1 min, 5 min, 30 min, 2 h, 6 h, 12 h and 24 h, then the delivery has failed (the clock is given
  to the sender: no sleep); "Retry" queues it again. A 410 turns the webhook off at once; 3 days of failures too.
- A delivery taken by two senders at once is sent once.
- No URL path, body or secret in the logs or spans of the sender (captured).
- Tenancy: a trigger of unit A never gets an event of unit B, nor of a shared organization outside its scope.
- The pump sends nothing while webhooks are off; a host the deployer no longer allows is refused at the call.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import base64
import dataclasses
import hashlib
import hmac
import json
import logging
import os
import socket
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from cairn import net
from cairn.config import Settings
from cairn.jobs import worker
from cairn.jobs.registry import JobContext
from cairn.notify import send
from cairn.telemetry import Telemetry
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_jobs import with_worker
from test_net_guard import HOST_CERT, PUBLIC, Server, _serve, to_server
from test_tenancy_rls import Estate, _new_database, build, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "webhook test"}
HOOK_PATH = "/hooks/t0k3n-path"
HOOK_URL = f"https://other.example{HOOK_PATH}?key=q5ery"
GUARD = net.Guard.build("other.example", ca_bundle=str(HOST_CERT))
PUBLIC_URL = "https://cairn.corp.example"


def new_secret() -> str:
    return "whsec_" + base64.b64encode(os.urandom(32)).decode()


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "notify_wh")


@pytest.fixture
def server() -> Iterator[Server]:
    yield from _serve(HOST_CERT, HOST_CERT.with_name("test-only-other-key.pem"))


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("notify-webhooks-key-1")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def api_settings(url: str) -> Settings:
    return Settings(database_url=url, webhook_allowed_hosts=("other.example",))


def collect(url: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"select notify.collect(100000)")


def sql(url: str, query: bytes, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(query, params).fetchall()


def deliveries(url: str, hook: str) -> list[dict[str, object]]:
    rows = sql(
        url,
        b"select to_jsonb(d) from notify.delivery d join notify.webhook w on w.id = d.webhook_id "
        b"where w.code = %s order by d.id",
        hook,
    )
    return [as_dict(r[0]) for r in rows]


def webhook_row(url: str, hook: str) -> dict[str, object]:
    return as_dict(sql(url, b"select to_jsonb(w) from notify.webhook w where code = %s", hook)[0][0])


def add_hook(url: str, code: str, org: str | None, secret: str = "hook-secret", **extra: object) -> dict[str, object]:  # noqa: S107 (a name)
    body: dict[str, object] = {
        "code": code,
        "name": f"Hook {code}",
        "url": HOOK_URL,
        "secret_name": secret,
        "trigger": {"event_types": ["ci.created", "ci.updated", "note.added"], "organization_id": org},
        **extra,
    }

    async def scenario(api: Api) -> dict[str, object]:
        return ok(await api("POST", "/webhooks", body=body, headers=ADMIN), 201)

    return run(api_settings(url), scenario)


def add_items(url: str, e: Estate, *names_orgs: tuple[str, str]) -> None:
    async def scenario(api: Api) -> None:
        for name, org in names_orgs:
            body = {"class": "application", "name": name, "organization_id": org, "lifecycle": "active",
                    "criticality": "high"}  # fmt: skip
            ok(await api("POST", "/cis", body=body, headers=ADMIN), 201)

    run(Settings(database_url=url), scenario)


def sender(
    url: str,
    clock: send.Clock,
    transport: send.Transport,
    guard: net.Guard = GUARD,
    telemetry: Telemetry | None = None,
) -> send.Sent:
    async def go(w: worker.Worker) -> send.Sent:
        ctx = JobContext(1, "notify.pump", 1, worker.log, w.db)
        return await send.send_pass(ctx, guard, clock, PUBLIC_URL, 20, transport)

    return with_worker(url, go, telemetry=telemetry)


def transport(server: Server, secrets: dict[str, str], tmp: Path) -> send.Transport:
    environ = {f"CAIRN_SECRET_{k.upper().replace('-', '_')}": v for k, v in secrets.items()}
    return send.Transport(resolver=lambda h, p: [PUBLIC], connect=to_server(server.port, []), environ=environ,
                          secrets_dir=str(tmp))  # fmt: skip


def verify(secret: str, headers: dict[str, str], body: bytes, now: datetime) -> list[bool]:
    """The check of a receiver, written from the Standard Webhooks specification (not from cairn.notify.send): the key
    is the base64 after `whsec_`; each `v1,<sig>` of webhook-signature is the base64 of HMAC-SHA256 of
    `{webhook-id}.{webhook-timestamp}.{body}`; the timestamp is within 5 minutes."""
    lower = {k.lower(): v for k, v in headers.items()}
    stamp = int(lower["webhook-timestamp"])
    assert abs(now.timestamp() - stamp) < 300
    key = base64.b64decode(secret.split("_", 1)[1])
    signed = lower["webhook-id"].encode() + b"." + str(stamp).encode() + b"." + body
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest())
    results = []
    for part in lower["webhook-signature"].split(" "):
        version, _, sig = part.partition(",")
        results.append(version == "v1" and hmac.compare_digest(sig.encode(), expected))
    return results


# --- Saving a webhook ------------------------------------------------------------------------------------------------


def test_an_address_the_deployer_does_not_allow_is_refused_on_save(database: str) -> None:
    async def scenario(api: Api) -> None:
        for url in (
            "https://evil.example/hooks/t0k3n",
            "http://other.example/hooks/t0k3n",
            "https://127.0.0.1/hooks/t0k3n",
            "https://169.254.169.254/latest/meta-data",
            "https://user:pw@other.example/hooks/t0k3n",
            "https://other.example:80/hooks/t0k3n",
        ):
            body = {"code": "bad", "name": "Bad", "url": url, "secret_name": "s"}
            reply = await api("POST", "/webhooks", body=body, headers=ADMIN)
            assert reply.status == 422, (url, reply.body)
            assert "t0k3n" not in json.dumps(reply.body) and "meta-data" not in json.dumps(reply.body)
        reply = await api("POST", "/webhooks", body={"code": "s", "name": "S", "url": HOOK_URL, "secret_name": "../x"},
                          headers=ADMIN)  # fmt: skip
        assert reply.status == 422
        made = ok(await api("POST", "/webhooks", body={"code": "fine", "name": "Fine", "url": HOOK_URL,
                                                       "secret_name": "fine-secret"}, headers=ADMIN), 201)  # fmt: skip
        assert made["enabled"] is True and made["triggers"] == []
        reply = await api("PATCH", "/webhooks/fine", body={"url": "https://10.0.0.1/x"}, headers=ADMIN)
        assert reply.status == 422
        assert ok(await api("GET", "/webhooks"))["on"] is True

    run(api_settings(database), scenario)

    async def off(api: Api) -> None:
        listed = ok(await api("GET", "/webhooks"))
        assert listed["on"] is False
        body = {"code": "other", "name": "Other", "url": HOOK_URL, "secret_name": "s"}
        reply = await api("POST", "/webhooks", body=body, headers=ADMIN)
        assert reply.status == 422 and "off" in json.dumps(reply.body)

    run(Settings(database_url=database), off)  # no allowed host: webhooks are off


def test_webhooks_and_triggers_are_for_administrators_only(database: str, key: TestKey) -> None:
    e = build(database)
    add_hook(database, "hook-a", e.retail)
    alma = token(key, "alma", "product-owner")
    ada = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        for method, path in (("GET", "/webhooks"), ("GET", "/webhooks/hook-a"), ("GET", "/triggers"),
                             ("GET", "/webhooks/hook-a/deliveries"), ("POST", "/webhooks/hook-a/test"),
                             ("DELETE", "/triggers/hook-a"), ("DELETE", "/webhooks/hook-a")):  # fmt: skip
            reply = await api(method, path, token=alma)
            assert reply.status == 403, (method, path, reply.body)
            assert "t0k3n" not in json.dumps(reply.body)
        listed = ok(await api("GET", "/webhooks", token=ada))
        hook = as_dict(as_dict(listed)["items"][0])  # type: ignore[index]
        assert hook["code"] == "hook-a" and hook["url"] == HOOK_URL
        trig = as_dict(hook["triggers"][0])  # type: ignore[index]
        assert as_dict(trig["organization"])["id"] == e.retail and trig["webhook"] == "hook-a"

    run(dataclasses.replace(oidc(database), webhook_allowed_hosts=("other.example",)), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        conn.execute(b"select set_config('cairn.roles', '[\"product-owner\"]', true)")
        conn.execute(b"set local role cairn_scoped")
        for query in (b"select count(*) from notify.webhook", b"select count(*) from notify.trigger",
                      b"select count(*) from notify.delivery", b"select count(*) from notify.history"):  # fmt: skip
            assert conn.execute(query).fetchone() == (0,), query


# --- Calls, signatures and the body ----------------------------------------------------------------------------------


def test_a_signed_call_reaches_the_server_and_the_signature_checks(
    database: str, server: Server, tmp_path: Path
) -> None:
    e = build(database, isolated=False)
    collect(database)
    secret, previous = new_secret(), new_secret()
    add_hook(database, "hook-a", e.retail, previous_secret_name="hook-old")  # noqa: S106 (a name)
    add_items(database, e, ("wh-alpha-1", e.retail))
    collect(database)
    [d] = deliveries(database, "hook-a")
    now = datetime.now(UTC) + timedelta(seconds=2)
    done = sender(database, lambda: now, transport(server, {"hook-secret": secret, "hook-old": previous}, tmp_path))
    assert (done.taken, done.sent) == (1, 1)
    path, headers, body = server.calls[0]
    assert path == f"{HOOK_PATH}?key=q5ery"
    assert headers["webhook-id"] == str(d["id"]) and headers["Content-Type"] == "application/json"
    assert verify(secret, headers, body, now) == [True, False]
    assert verify(previous, headers, body, now) == [False, True]
    assert verify(new_secret(), headers, body, now) == [False, False]
    sent = json.loads(body)
    [event] = sent["events"]
    assert set(event) == {"id", "type", "time", "organization", "item", "changed", "actor", "origin", "reason",
                          "ticket", "links"}  # fmt: skip
    assert event["type"] == "ci.created" and event["item"]["name"] == "wh-alpha-1"
    assert set(event["item"]) == {"id", "name", "class"}
    assert event["organization"] == {"id": e.retail, "name": "Alpha Retail"}
    assert event["links"] == {"api": f"{PUBLIC_URL}/cis/{event['item']['id']}",
                              "ui": f"{PUBLIC_URL}/ui/cis/{event['item']['id']}"}  # fmt: skip
    assert "high" not in body.decode()  # no attribute value (criticality)
    row = deliveries(database, "hook-a")[0]
    assert (row["state"], row["attempts"], row["last_status"], row["last_error"]) == ("sent", 1, 204, None)

    # A test call: one event test.ping, sent by the worker like the others.
    async def ping(api: Api) -> None:
        queued = ok(await api("POST", "/webhooks/hook-a/test", headers=ADMIN), 202)
        assert queued["test"] is True and queued["state"] == "queued"

    run(api_settings(database), ping)
    later = now + timedelta(seconds=5)
    assert sender(database, lambda: later, transport(server, {"hook-secret": secret, "hook-old": previous},
                                                     tmp_path)).sent == 1  # fmt: skip
    pinged = json.loads(server.calls[1][2])
    assert pinged["events"][0]["type"] == "test.ping" and pinged["events"][0]["webhook"] == "hook-a"


def test_a_wrong_secret_name_is_a_clear_error_without_any_secret(database: str, server: Server, tmp_path: Path) -> None:
    e = build(database, isolated=False)
    collect(database)
    add_hook(database, "hook-a", e.retail, secret="no-such-secret")  # noqa: S106 (a name)
    add_items(database, e, ("wh-alpha-1", e.retail))
    collect(database)
    spans, logs = InMemorySpanExporter(), InMemoryLogRecordExporter()
    tel = Telemetry.create(Settings(database_url=database), span_exporters=[spans], log_exporters=[logs])
    other = new_secret()
    now = datetime.now(UTC) + timedelta(seconds=2)
    try:
        done = sender(database, lambda: now, transport(server, {"hook-secret": other}, tmp_path), telemetry=tel)
        tel.tracer_provider.force_flush()
        tel.logger_provider.force_flush()
        # The record was missing once in CI, with no cause found (docs/roadmap-state.md): say what was there.
        seen = {
            "flushed": [(r.instrumentation_scope and r.instrumentation_scope.name, r.log_record.body)
                        for r in logs.get_finished_logs()],
            "handlers": [repr(h) for h in logging.getLogger("cairn").handlers],
            "loggers": {n: (logging.getLogger(n).level, logging.getLogger(n).disabled, logging.getLogger(n).propagate)
                        for n in ("cairn", "cairn.jobs", "cairn.db")},
            "threads": [t.name for t in threading.enumerate()],
        }  # fmt: skip
    finally:
        tel.shutdown()
    assert (done.taken, done.sent, done.retry) == (1, 0, 1) and server.calls == []
    row = deliveries(database, "hook-a")[0]
    assert (row["state"], row["last_error"], row["last_status"]) == ("queued", "secret_missing", None)
    records = [r.log_record for r in logs.get_finished_logs() if r.log_record.body == "webhook delivery not sent"]
    assert records, ([r.log_record.body for r in logs.get_finished_logs()], seen)
    detail = str(dict(records[0].attributes or {})["error_detail"])
    assert "no-such-secret" in detail and "CAIRN_SECRET_NO_SUCH_SECRET" in detail
    assert other not in detail and other.removeprefix("whsec_") not in detail

    # A secret that is not in the form of the specification is a clear error too.
    with pytest.raises(send.SecretError, match="whsec_") as caught:
        send.secret_key("plain", {"CAIRN_SECRET_PLAIN": "hunter2-not-base64"})
    assert "hunter2" not in str(caught.value)


def test_no_url_path_body_or_secret_in_logs_or_spans(database: str, server: Server, tmp_path: Path) -> None:
    e = build(database, isolated=False)
    collect(database)
    add_hook(database, "hook-a", e.retail)
    add_items(database, e, ("wh-canary-item", e.retail))
    collect(database)
    secret = new_secret()
    spans, logs = InMemorySpanExporter(), InMemoryLogRecordExporter()
    tel = Telemetry.create(Settings(database_url=database, log_level="DEBUG"), span_exporters=[spans],
                           log_exporters=[logs])  # fmt: skip
    now = datetime.now(UTC) + timedelta(seconds=2)
    server.status = 500
    try:
        sender(database, lambda: now, transport(server, {"hook-secret": secret}, tmp_path), telemetry=tel)
        server.status = 204
        sender(database, lambda: now + timedelta(minutes=1), transport(server, {"hook-secret": secret}, tmp_path),
               telemetry=tel)  # fmt: skip
        tel.tracer_provider.force_flush()
        tel.logger_provider.force_flush()
    finally:
        tel.shutdown()
    assert len(server.calls) == 2
    calls = [s for s in spans.get_finished_spans() if s.name == "webhook POST"]
    assert len(calls) == 2
    assert {dict(s.attributes or {}).get("server.address") for s in calls} == {"other.example"}
    assert [dict(s.attributes or {}).get("http.response.status_code") for s in calls] == [500, 204]
    text = "\n".join(
        [json.dumps({"n": s.name, "a": dict(s.attributes or {}), "e": [dict(x.attributes or {}) for x in s.events]},
                    default=str) for s in spans.get_finished_spans()]
        + [json.dumps({"b": r.log_record.body, "a": dict(r.log_record.attributes or {})}, default=str)
           for r in logs.get_finished_logs()]
    )  # fmt: skip
    assert "webhook delivery sent" in text
    for leak in ("t0k3n", "q5ery", HOOK_PATH, "wh-canary-item", secret, secret.removeprefix("whsec_"), "signature"):
        assert leak not in text, leak


# --- Retries, 410, three days, two senders ---------------------------------------------------------------------------


def test_a_500_is_retried_at_the_planned_times_then_fails_and_retry_queues_it_again(
    database: str, server: Server, tmp_path: Path
) -> None:
    e = build(database, isolated=False)
    collect(database)
    add_hook(database, "hook-a", e.retail)
    add_items(database, e, ("wh-alpha-1", e.retail))
    collect(database)
    server.status = 500
    way = transport(server, {"hook-secret": new_secret()}, tmp_path)
    t0 = datetime.now(UTC) + timedelta(seconds=2)
    at = t0
    waits = [timedelta(minutes=m) for m in (1, 5, 30, 120, 360, 720, 1440)]
    for attempt, wait in enumerate([*waits, None], start=1):
        assert sender(database, lambda now=at: now, way).taken == 1  # type: ignore[misc]
        [row] = deliveries(database, "hook-a")
        assert row["attempts"] == attempt and row["last_status"] == 500 and row["last_error"] == "status"
        if wait is None:
            assert row["state"] == "failed"
            break
        assert row["state"] == "queued"
        assert datetime.fromisoformat(str(row["next_attempt_at"])) == at + wait, attempt
        just_before = at + wait - timedelta(seconds=1)
        assert sender(database, lambda now=just_before: now, way).taken == 0  # type: ignore[misc]
        at += wait
    assert len(server.calls) == 8
    hook = webhook_row(database, "hook-a")
    assert hook["enabled"] is True and hook["failing_since"] is not None  # less than 3 days

    delivery_id = deliveries(database, "hook-a")[0]["id"]

    async def again(api: Api) -> None:
        page = ok(await api("GET", "/webhooks/hook-a/deliveries?state=failed"))
        assert [x["id"] for x in page["items"]] == [delivery_id]  # type: ignore[union-attr]
        queued = ok(await api("POST", f"/webhooks/hook-a/deliveries/retry?id={delivery_id}", headers=ADMIN))
        assert (queued["state"], queued["attempts"]) == ("queued", 0)
        reply = await api("POST", f"/webhooks/hook-a/deliveries/retry?id={delivery_id}", headers=ADMIN)
        assert reply.status == 409
        assert (await api("POST", "/webhooks/hook-a/deliveries/retry?id=999999", headers=ADMIN)).status == 404

    run(api_settings(database), again)
    server.status = 200
    assert sender(database, lambda: datetime.now(UTC) + timedelta(seconds=2), way).sent == 1
    assert webhook_row(database, "hook-a")["failing_since"] is None


def test_a_410_turns_the_webhook_off_at_once(database: str, server: Server, tmp_path: Path) -> None:
    e = build(database, isolated=False)
    collect(database)
    add_hook(database, "hook-a", e.retail)
    add_items(database, e, ("wh-1", e.retail))
    collect(database)
    add_items(database, e, ("wh-2", e.retail))
    collect(database)
    server.status = 410
    way = transport(server, {"hook-secret": new_secret()}, tmp_path)
    now = datetime.now(UTC) + timedelta(seconds=2)

    async def go(w: worker.Worker) -> send.Sent:
        ctx = JobContext(1, "notify.pump", 1, worker.log, w.db)
        return await send.send_pass(ctx, GUARD, lambda: now, None, 1, way)

    done = with_worker(database, go)
    assert done.disabled == ["hook-a"]
    hook = webhook_row(database, "hook-a")
    assert (hook["enabled"], hook["disabled_reason"]) == (False, "gone")
    states = [(d["state"], d["last_error"]) for d in deliveries(database, "hook-a")]
    assert states == [("failed", "gone"), ("queued", None)]
    # A webhook that is off is not called; its deliveries wait.
    assert sender(database, lambda: now + timedelta(hours=1), way).taken == 0
    assert len(server.calls) == 1
    history = sql(database, b"select actor, snapshot ->> 'disabled_reason' from notify.history where code = 'hook-a' "
                            b"and kind = 'webhook' order by id")  # fmt: skip
    assert history[-1] == ("notify.pump", "gone")

    # Turned on again by an administrator: the reason is gone, and the waiting delivery goes.
    async def turn_on(api: Api) -> None:
        hook = ok(await api("PATCH", "/webhooks/hook-a", body={"enabled": True}, headers=ADMIN))
        assert (hook["enabled"], hook["disabled_reason"], hook["failing_since"]) == (True, None, None)

    run(api_settings(database), turn_on)
    server.status = 202
    assert sender(database, lambda: now + timedelta(hours=2), way).sent == 1


def test_a_webhook_that_fails_for_three_days_is_turned_off(database: str, server: Server, tmp_path: Path) -> None:
    e = build(database, isolated=False)
    collect(database)
    add_hook(database, "hook-a", e.retail)
    add_items(database, e, ("wh-1", e.retail))
    collect(database)
    server.status = 503
    way = transport(server, {"hook-secret": new_secret()}, tmp_path)
    t0 = datetime.now(UTC) + timedelta(seconds=2)
    sender(database, lambda: t0, way)
    assert webhook_row(database, "hook-a")["enabled"] is True
    add_items(database, e, ("wh-2", e.retail))
    collect(database)
    almost = t0 + timedelta(days=3) - timedelta(minutes=1)
    sender(database, lambda: almost, way)
    assert webhook_row(database, "hook-a")["enabled"] is True
    add_items(database, e, ("wh-3", e.retail))
    collect(database)
    done = sender(database, lambda: t0 + timedelta(days=3), way)
    assert done.disabled == ["hook-a"]
    hook = webhook_row(database, "hook-a")
    assert (hook["enabled"], hook["disabled_reason"]) == (False, "failing")


def test_a_delivery_taken_by_two_senders_is_sent_once(database: str, server: Server, tmp_path: Path) -> None:
    e = build(database, isolated=False)
    collect(database)
    add_hook(database, "hook-a", e.retail)
    for i in range(6):
        add_items(database, e, (f"wh-{i}", e.retail))
        collect(database)
    way = transport(server, {"hook-secret": new_secret()}, tmp_path)
    now = datetime.now(UTC) + timedelta(seconds=2)

    async def both(w: worker.Worker) -> list[send.Sent]:
        one = JobContext(1, "notify.pump", 1, worker.log, w.db)
        two = JobContext(2, "notify.pump", 1, worker.log, w.db)
        return list(await asyncio.gather(send.send_pass(one, GUARD, lambda: now, None, 20, way),
                                         send.send_pass(two, GUARD, lambda: now, None, 20, way)))  # fmt: skip

    done = with_worker(database, both)
    assert sum(d.taken for d in done) == 6 and sum(d.sent for d in done) == 6
    ids = [c[1]["webhook-id"] for c in server.calls]
    assert len(ids) == 6 and len(set(ids)) == 6
    assert sender(database, lambda: now + timedelta(hours=1), way).taken == 0  # every one is sent
    assert {d["state"] for d in deliveries(database, "hook-a")} == {"sent"}


# --- Tenancy ---------------------------------------------------------------------------------------------------------


def test_a_trigger_of_unit_a_never_gets_an_event_of_unit_b(database: str, server: Server, tmp_path: Path) -> None:
    e = build(database, isolated=False)
    collect(database)
    add_hook(database, "hook-a", e.retail)
    add_hook(database, "hook-all", None)
    add_items(database, e, ("wh-beta-1", e.health), ("wh-alpha-1", e.retail), ("wh-shared-1", e.it),
              ("wh-beta-2", e.health))  # fmt: skip
    collect(database)
    mine = deliveries(database, "hook-a")
    assert {d["org_id"] for d in mine} == {e.retail}
    every = deliveries(database, "hook-all")
    assert {d["org_id"] for d in every} == {e.retail, e.health, e.it}  # one delivery per organization
    now = datetime.now(UTC) + timedelta(seconds=2)
    sender(database, lambda: now, transport(server, {"hook-secret": new_secret()}, tmp_path))
    bodies = [json.loads(c[2]) for c in server.calls]
    a_calls = [b for (p, h, b), body in zip(server.calls, bodies, strict=True) if h["webhook-id"] in
               {str(d["id"]) for d in mine}]  # fmt: skip
    assert len(a_calls) == 1
    a_text = a_calls[0].decode()
    for word in ("wh-beta", "wh-shared", "Zeta Health", e.health, "IT Shared", e.it):
        assert word not in a_text, word
    for body in bodies:
        assert len({x["organization"]["id"] for x in body["events"]}) == 1


def test_a_trigger_listens_only_to_its_types_and_turned_off_triggers_get_nothing(database: str) -> None:
    e = build(database, isolated=False)
    collect(database)
    add_hook(database, "hook-a", e.retail)

    async def scenario(api: Api) -> None:
        body = {"code": "hook-a-notes", "name": "Notes of A", "event_types": ["note.added"],
                "organization_id": e.retail, "webhook": "hook-a"}  # fmt: skip
        made = ok(await api("POST", "/triggers", body=body, headers=ADMIN), 201)
        assert made["event_types"] == ["note.added"]
        changed = ok(await api("PATCH", "/triggers/hook-a", body={"enabled": False}, headers=ADMIN))
        assert changed["enabled"] is False
        bad = {**body, "code": "bad", "event_types": ["ci.nothing"]}
        assert (await api("POST", "/triggers", body=bad, headers=ADMIN)).status == 422
        unknown = {**body, "code": "bad", "webhook": "no-such-hook"}
        assert (await api("POST", "/triggers", body=unknown, headers=ADMIN)).status == 422
        assert (await api("POST", "/triggers", body=body, headers=ADMIN)).status == 409
        listed = ok(await api("GET", "/triggers"))
        # The trigger "my items" (off) is seeded by migration 0085.
        assert {x["code"] for x in listed["items"]} == {"hook-a", "hook-a-notes", "my-items"}  # type: ignore[union-attr]

    run(api_settings(database), scenario)
    add_items(database, e, ("wh-alpha-1", e.retail))
    collect(database)
    assert deliveries(database, "hook-a") == []  # ci.created: only the trigger that is off listens to it
    history = sql(database, b"select kind, code, op, actor from notify.history order by id")
    assert ("trigger", "hook-a", "update", "olga") in history and ("webhook", "hook-a", "insert", "olga") in history


# --- The job ---------------------------------------------------------------------------------------------------------


def test_the_pump_sends_nothing_while_webhooks_are_off_and_refuses_a_host_no_longer_allowed(database: str) -> None:
    e = build(database, isolated=False)
    collect(database)
    add_hook(database, "hook-a", e.retail)
    add_items(database, e, ("wh-alpha-1", e.retail))
    now = datetime.now(UTC) + timedelta(seconds=2)

    async def pump(w: worker.Worker) -> None:
        w.app_settings = Settings(database_url=database)  # no allowed host: off
        from cairn.notify import jobs

        ctx = JobContext(1, "notify.pump", 1, worker.log, w.db, w.app_settings)
        result = await jobs.pump(ctx, {})
        assert result is not None and result["sent"] == 0 and result["events"] >= 1

    with_worker(database, pump)
    [row] = deliveries(database, "hook-a")
    assert (row["state"], row["attempts"]) == ("queued", 0)
    elsewhere = net.Guard.build("else.example")
    done = sender(database, lambda: now, send.Transport(), guard=elsewhere)
    assert (done.taken, done.refused) == (1, 1)
    row = deliveries(database, "hook-a")[0]
    assert (row["state"], row["last_error"], row["attempts"]) == ("queued", "refused_host", 1)


# --- Review of step 5: a send pass keeps to the deadline of its run, well before the lease --------------------------


@dataclasses.dataclass
class FakeTime:
    """A monotonic clock of the test: a call of the fake sender moves it on, nothing sleeps."""

    now: float = 1000.0
    per_call: float = 0.0

    def __call__(self) -> float:
        return self.now


def slow_transport(way: send.Transport, clock: FakeTime) -> send.Transport:
    """The transport of the test, where each call takes `clock.per_call` seconds of the fake clock."""
    assert way.connect is not None
    real = way.connect

    def connect(address: str, port: int, timeout: float) -> socket.socket:
        clock.now += clock.per_call
        return real(address, port, timeout)

    return dataclasses.replace(way, connect=connect)


def six_deliveries(database: str) -> None:
    e = build(database, isolated=False)
    collect(database)
    add_hook(database, "hook-a", e.retail)
    for i in range(6):
        add_items(database, e, (f"wh-{i}", e.retail))
        collect(database)
    assert len(deliveries(database, "hook-a")) == 6


def test_a_send_pass_takes_only_the_calls_that_fit_before_the_deadline(
    database: str, server: Server, tmp_path: Path
) -> None:
    six_deliveries(database)
    way = transport(server, {"hook-secret": new_secret()}, tmp_path)
    now = datetime.now(UTC) + timedelta(seconds=2)
    clock = FakeTime()

    async def go(w: worker.Worker, left: float) -> send.Sent:
        ctx = JobContext(1, "notify.pump", 1, worker.log, w.db)
        return await send.send_pass(ctx, GUARD, lambda: now, None, 20, way, deadline=clock.now + left,
                                    monotonic=clock)  # fmt: skip

    # 30 seconds left, at most 12 seconds a call: 2 are taken, the others stay due and untouched.
    done = with_worker(database, lambda w: go(w, 30))
    assert (done.taken, done.sent, done.full, done.released) == (2, 2, True, 0)
    rows = deliveries(database, "hook-a")
    assert [r["state"] for r in rows] == ["sent", "sent", "queued", "queued", "queued", "queued"]
    assert [r["attempts"] for r in rows[2:]] == [0, 0, 0, 0]
    # Less than one call left: nothing is taken.
    assert with_worker(database, lambda w: go(w, send.CALL_SECONDS - 1)).taken == 0
    assert len(server.calls) == 2
    # No deadline: a pass still ends before the lease.
    assert send.MAX_PASS_SECONDS + send.CALL_SECONDS <= send.LEASE_SECONDS


def test_a_send_pass_gives_back_what_it_did_not_call_at_the_deadline(
    database: str, server: Server, tmp_path: Path
) -> None:
    six_deliveries(database)
    clock = FakeTime(per_call=15)  # each call takes 15 seconds of the fake clock
    way = slow_transport(transport(server, {"hook-secret": new_secret()}, tmp_path), clock)
    now = datetime.now(UTC) + timedelta(seconds=2)
    deadline = clock.now + 40  # 3 calls fit on paper; the third has only 10 seconds left when its turn comes

    async def go(w: worker.Worker) -> send.Sent:
        ctx = JobContext(1, "notify.pump", 1, worker.log, w.db)
        return await send.send_pass(ctx, GUARD, lambda: now, None, 20, way, deadline=deadline, monotonic=clock)

    done = with_worker(database, go)
    assert (done.sent, done.released, done.taken) == (2, 1, 2)
    assert clock.now <= deadline  # the pass never went past its deadline
    assert len(server.calls) == 2
    rows = deliveries(database, "hook-a")
    assert [r["state"] for r in rows[:3]] == ["sent", "sent", "queued"]
    # The one given back: its attempt is not counted and it is due at once (no wait for the lease).
    assert rows[2]["attempts"] == 0 and datetime.fromisoformat(str(rows[2]["next_attempt_at"])) <= now
    clock.per_call = 0
    later = sender(database, lambda: now + timedelta(seconds=1), way)
    assert later.sent == 4 and later.released == 0
    ids = [c[1]["webhook-id"] for c in server.calls]
    assert len(ids) == 6 and len(set(ids)) == 6  # each delivery sent once
