"""Roadmap 1.1: the API checks bearer tokens from Keycloak, maps roles, offers `GET /me` and `GET /config`, and
records the actor and the origin of each change set (ADR 0007, ADR 0011).

Tokens are signed here with RSA keys made by the test itself (standard library only, test use only, never
committed), and the issuer's discovery document and keys are served in process through `create_app(http_get=...)`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import hashlib
import json
import math
import re
import secrets
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import psycopg
from fastapi import FastAPI
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from starlette.types import Message

from cairn import main, migrate
from cairn.app import create_app
from cairn.auth import tokens
from cairn.auth.api import Identity, is_machine
from cairn.auth.keys import KeySet, KeysUnavailable
from cairn.config import ConfigError, Settings
from cairn.telemetry import Telemetry

ROOT = Path(__file__).resolve().parent.parent
DEAD_URL = "postgresql://cairn@127.0.0.1:1/cairn?connect_timeout=1"
ISSUER = "https://sso.example.test/realms/cairn"
AUDIENCE = "cairn"
DISCOVERY = ISSUER + "/.well-known/openid-configuration"
JWKS_URI = ISSUER + "/protocol/openid-connect/certs"


# --- Test keys: RSA made with the standard library ---------------------------------------------------------------


_SMALL_PRIMES = [p for p in range(3, 2000, 2) if all(p % q for q in range(3, math.isqrt(p) + 1, 2))]


def _probably_prime(n: int, rounds: int = 32) -> bool:
    if any(n % p == 0 for p in _SMALL_PRIMES):
        return n in _SMALL_PRIMES
    d, s = n - 1, 0
    while d % 2 == 0:
        d, s = d // 2, s + 1
    for _ in range(rounds):
        x = pow(secrets.randbelow(n - 3) + 2, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits: int) -> int:
    while True:
        candidate = secrets.randbits(bits) | (1 << (bits - 1)) | (1 << (bits - 2)) | 1
        if _probably_prime(candidate):
            return candidate


@dataclass(frozen=True)
class TestKey:
    __test__ = False  # not a test class
    """An RSA key pair for these tests only."""

    kid: str
    n: int
    e: int
    d: int

    @classmethod
    def make(cls, kid: str, bits: int = 2048) -> TestKey:
        e = 65537
        while True:
            p, q = _prime(bits // 2), _prime(bits // 2)
            phi = (p - 1) * (q - 1)
            if p != q and math.gcd(e, phi) == 1 and (p * q).bit_length() == bits:
                return cls(kid, p * q, e, pow(e, -1, phi))

    def jwk(self) -> dict[str, str]:
        size = (self.n.bit_length() + 7) // 8
        return {
            "kty": "RSA",
            "kid": self.kid,
            "use": "sig",
            "alg": "RS256",
            "n": tokens.b64url_encode(self.n.to_bytes(size, "big")),
            "e": tokens.b64url_encode(self.e.to_bytes(3, "big")),
        }

    def sign(self, message: bytes) -> bytes:
        size = (self.n.bit_length() + 7) // 8
        t = tokens.SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
        em = b"\x00\x01" + b"\xff" * (size - len(t) - 3) + b"\x00" + t
        return pow(int.from_bytes(em, "big"), self.d, self.n).to_bytes(size, "big")


def _segment(doc: dict[str, object]) -> str:
    return tokens.b64url_encode(json.dumps(doc).encode())


def mint(key: TestKey, claims: dict[str, object], header: dict[str, object] | None = None) -> str:
    head = _segment(header if header is not None else {"alg": "RS256", "typ": "JWT", "kid": key.kid})
    body = _segment(claims)
    return f"{head}.{body}.{tokens.b64url_encode(key.sign(f'{head}.{body}'.encode()))}"


def claims(**overrides: object) -> dict[str, object]:
    """Claims of a Keycloak access token of user `ana`, a product owner."""
    now = int(time.time())
    doc: dict[str, object] = {
        "iss": ISSUER,
        "aud": [AUDIENCE, "account"],
        "azp": "cairn-ui",
        "sub": "5f0c2d1e-ana",
        "typ": "Bearer",
        "exp": now + 300,
        "iat": now,
        "nbf": now - 1,
        "preferred_username": "ana",
        "name": "Ana Example",
        "email": "ana@example.test",
        "realm_access": {"roles": ["offline_access", "product-owner"]},
        "resource_access": {"account": {"roles": ["manage-account"]}},
    }
    doc.update(overrides)
    return {k: v for k, v in doc.items() if v is not None}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("key-1")


@pytest.fixture(scope="module")
def other_key() -> TestKey:
    return TestKey.make("key-2")


# --- A fake issuer and an in-process client -------------------------------------------------------------------------


@dataclass
class FakeIssuer:
    """Serves the discovery document and the JWKS of the realm, and counts the calls."""

    keys: list[TestKey]
    calls: list[str] = field(default_factory=list)
    down: bool = False

    async def get(self, url: str) -> bytes:
        self.calls.append(url)
        if self.down:
            raise OSError("connection refused")
        if url == DISCOVERY:
            return json.dumps({"issuer": ISSUER, "jwks_uri": JWKS_URI}).encode()
        if url == JWKS_URI:
            enc = {"kty": "RSA", "kid": "enc-1", "use": "enc", "alg": "RSA-OAEP", "n": "AQAB", "e": "AQAB"}
            return json.dumps({"keys": [enc, *(k.jwk() for k in self.keys)]}).encode()
        raise OSError("not found")


@dataclass(frozen=True)
class Answer:
    status: int
    headers: dict[str, str]
    body: object


async def call(
    app: FastAPI,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: object = None,
    headers: dict[str, str] | None = None,
) -> Answer:
    raw = b"" if body is None else body.encode() if isinstance(body, str) else json.dumps(body).encode()
    content_type = b"text/csv" if isinstance(body, str) else b"application/json"
    head = [(b"content-type", content_type), (b"content-length", str(len(raw)).encode())]
    if token is not None:
        head.append((b"authorization", f"Bearer {token}".encode()))
    head += [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    path, _, query = path.partition("?")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "scheme": "http",
        "query_string": query.encode(),
        "headers": head,
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
        "app": app,
    }
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    data = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    found = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in start["headers"]}
    return Answer(int(start["status"]), found, json.loads(data) if data else None)


Api = Callable[..., Awaitable[Answer]]


def oidc(database_url: str = DEAD_URL, **extra: str) -> Settings:
    return Settings(
        database_url=database_url,
        auth_mode="oidc",
        oidc_issuer=ISSUER,
        oidc_audience=AUDIENCE,
        oidc_client_id=extra.get("client_id", "cairn-ui"),
    )


def run[T](
    settings: Settings,
    scenario: Callable[[Api], Awaitable[T]],
    issuer: FakeIssuer | None = None,
    telemetry: Telemetry | None = None,
) -> T:
    app = create_app(settings, telemetry, http_get=(issuer or FakeIssuer([])).get)

    async def go() -> T:
        async with app.router.lifespan_context(app):

            async def api(method: str, path: str, **kwargs: object) -> Answer:
                return await call(app, method, path, **kwargs)  # type: ignore[arg-type]

            return await scenario(api)

    return asyncio.run(go())


def as_dict(body: object) -> dict[str, object]:
    assert isinstance(body, dict), body
    return body


# --- AC1: valid tokens, /me ----------------------------------------------------------------------------------------


def test_ac1_a_valid_token_opens_the_api_and_me_tells_who_it_is(key: TestKey) -> None:
    issuer = FakeIssuer([key])

    async def scenario(api: Api) -> None:
        reply = await api("GET", "/me", token=mint(key, claims()))
        assert reply.status == 200, reply.body
        me = as_dict(reply.body)
        assert me["auth_mode"] == "oidc" and me["subject"] == "5f0c2d1e-ana"
        assert me["preferred_username"] == "ana" and me["name"] == "Ana Example"
        assert me["roles"] == ["product-owner"]  # Keycloak's own roles (offline_access, manage-account) are dropped
        # The keys are read once, then kept: no call to the issuer per request.
        await api("GET", "/me", token=mint(key, claims()))
        await api("GET", "/me", token=mint(key, claims(preferred_username="bob")))

    run(oidc(), scenario, issuer)
    assert issuer.calls == [DISCOVERY, JWKS_URI]


def test_ac1_client_roles_and_machine_clients(key: TestKey) -> None:
    machine = claims(
        sub="svc-0001",
        azp="cairn-importer",
        preferred_username="service-account-cairn-importer",
        name=None,
        realm_access={"roles": ["default-roles-cairn"]},
        resource_access={AUDIENCE: {"roles": ["importer", "not-a-cairn-role"]}, "other": {"roles": ["admin"]}},
    )

    async def scenario(api: Api) -> None:
        me = as_dict((await api("GET", "/me", token=mint(key, machine))).body)
        assert me["subject"] == "svc-0001" and me["roles"] == ["importer"]  # roles of another client do not count
        assert me["name"] is None
        ui_client = claims(realm_access=None, resource_access={"cairn-ui": {"roles": ["rssi"]}})
        assert as_dict((await api("GET", "/me", token=mint(key, ui_client))).body)["roles"] == ["rssi"]

    run(oidc(), scenario, FakeIssuer([key]))


def test_ac1_audience_may_come_from_azp(key: TestKey) -> None:
    async def scenario(api: Api) -> None:
        reply = await api("GET", "/me", token=mint(key, claims(aud="account", azp=AUDIENCE)))
        assert reply.status == 200, reply.body

    run(oidc(), scenario, FakeIssuer([key]))


# --- AC2: refused tokens -------------------------------------------------------------------------------------------


def _forged_tokens(key: TestKey, other_key: TestKey) -> dict[str, str]:
    now = int(time.time())
    good = mint(key, claims())
    head, body, sig = good.split(".")
    none_head = _segment({"alg": "none", "kid": key.kid})
    hs_head = _segment({"alg": "HS256", "kid": key.kid})
    return {
        "expired": mint(key, claims(exp=now - 120, iat=now - 600, nbf=now - 600)),
        "not yet valid": mint(key, claims(nbf=now + 600)),
        "no expiry": mint(key, claims(exp=None)),
        "wrong issuer": mint(key, claims(iss="https://sso.example.test/realms/other")),
        "wrong audience": mint(key, claims(aud="account", azp="other-app")),
        "id token": mint(key, claims(typ="ID")),
        "no typ": mint(key, claims(typ=None)),
        "typ not a string": mint(key, claims(typ=["Bearer"])),
        "NaN expiry": mint(key, claims(exp=math.nan)),
        "Infinity expiry": mint(key, claims(exp=math.inf)),
        "no subject": mint(key, claims(sub=None)),
        "bad signature": f"{head}.{_segment(claims(preferred_username='admin'))}.{sig}",
        "signed by an unknown key that says it is key-1": mint(
            TestKey(key.kid, other_key.n, other_key.e, other_key.d), claims()
        ),
        "alg none": f"{none_head}.{body}.",
        "alg none with signature": f"{none_head}.{body}.{sig}",
        "HS256 with the public key as secret": f"{hs_head}.{body}.{sig}",
        "no kid": mint(key, claims(), {"alg": "RS256"}),
        "critical header": mint(key, claims(), {"alg": "RS256", "kid": key.kid, "crit": ["exp"]}),
        "two parts": f"{head}.{body}",
        "garbage": "not-a-token",
        "too long": "a" * 20000,
    }


def test_ac2_bad_tokens_get_401_with_a_bearer_challenge(
    key: TestKey, other_key: TestKey, capsys: pytest.CaptureFixture[str]
) -> None:
    forged = _forged_tokens(key, other_key)

    async def scenario(api: Api) -> None:
        missing = await api("GET", "/cis")
        assert missing.status == 401
        assert missing.headers["www-authenticate"].startswith("Bearer")
        basic = await api("GET", "/cis", headers={"Authorization": "Basic YW5hOmFuYQ=="})
        assert basic.status == 401
        for name, token in forged.items():
            reply = await api("GET", "/me", token=token)
            assert reply.status == 401, name
            assert 'error="invalid_token"' in reply.headers["www-authenticate"], name

    run(oidc(), scenario, FakeIssuer([key]))
    logs = capsys.readouterr().err
    assert "token refused" in logs
    for name, token in forged.items():  # tokens are never logged, not even refused ones
        assert token not in logs, name
    assert mint(key, claims()).split(".")[2] not in logs


def test_ac2_leeway_is_small(key: TestKey) -> None:
    now = int(time.time())

    async def scenario(api: Api) -> None:
        assert (await api("GET", "/me", token=mint(key, claims(exp=now - 5)))).status == 200
        assert (await api("GET", "/me", token=mint(key, claims(exp=now - 90)))).status == 401

    run(oidc(), scenario, FakeIssuer([key]))


def test_ac2_rs256_check_rebuilds_the_whole_block(key: TestKey) -> None:
    public = tokens.RsaKey(key.n, key.e)
    message = b"header.payload"
    assert tokens.rs256_verify(public, message, key.sign(message))
    assert not tokens.rs256_verify(public, b"header.other", key.sign(message))
    # A block with the right hash at the end but wrong padding (a lax parser could accept it) is refused.
    size = public.size
    t = tokens.SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
    lax = b"\x00\x01" + b"\xff" * 8 + b"\x00" + b"\x01" * (size - len(t) - 11) + t
    assert not tokens.rs256_verify(public, message, pow(int.from_bytes(lax, "big"), key.d, key.n).to_bytes(size))
    assert not tokens.rs256_verify(public, message, key.sign(message)[1:])  # wrong length
    assert not tokens.rs256_verify(public, message, key.n.to_bytes(size))  # signature >= modulus


def test_ac2_weak_or_odd_keys_are_not_used(key: TestKey) -> None:
    small = TestKey.make("small", bits=1024)
    with pytest.raises(ValueError, match="2048"):
        tokens.RsaKey.from_jwk(small.jwk())
    with pytest.raises(ValueError):
        tokens.RsaKey.from_jwk({**small.jwk(), "kty": "EC"})

    async def scenario(api: Api) -> None:
        reply = await api("GET", "/me", token=mint(small, claims()))
        assert reply.status == 401

    run(oidc(), scenario, FakeIssuer([key, small]))  # the 1024-bit key is skipped, so its tokens are refused


# --- AC3: key rotation ---------------------------------------------------------------------------------------------


def test_ac3_an_unknown_key_id_refreshes_the_keys_with_a_rate_limit(key: TestKey, other_key: TestKey) -> None:
    issuer = FakeIssuer([key])
    app = create_app(oidc(), http_get=issuer.get)
    now = [1000.0]

    async def scenario() -> None:
        async with app.router.lifespan_context(app):
            app.state.authenticator.keys.clock = lambda: now[0]
            assert (await call(app, "GET", "/me", token=mint(key, claims()))).status == 200
            assert len(issuer.calls) == 2
            issuer.keys = [key, other_key]  # Keycloak rotates its key
            now[0] += 31
            assert (await call(app, "GET", "/me", token=mint(other_key, claims()))).status == 200
            assert len(issuer.calls) == 4
            # Made-up key ids right after: refused without calling the issuer again.
            stranger = TestKey("key-3", other_key.n, other_key.e, other_key.d)
            for _ in range(5):
                assert (await call(app, "GET", "/me", token=mint(stranger, claims()))).status == 401
            assert len(issuer.calls) == 4
            now[0] += 31  # later, one more try is allowed
            assert (await call(app, "GET", "/me", token=mint(stranger, claims()))).status == 401
            assert len(issuer.calls) == 6

    asyncio.run(scenario())


def test_ac3_key_set_rate_limit_and_failures_with_a_clock(key: TestKey, other_key: TestKey) -> None:
    issuer = FakeIssuer([key])
    now = [1000.0]
    keys = KeySet(ISSUER, issuer.get, min_interval=30, max_age=3600, clock=lambda: now[0])

    async def scenario() -> None:
        assert (await keys.key("key-1")).n == key.n
        with pytest.raises(tokens.TokenError):
            await keys.key("key-2")  # unknown, and a fetch happened less than 30 s ago
        issuer.keys = [key, other_key]
        now[0] += 31
        assert (await keys.key("key-2")).n == other_key.n
        issuer.down = True
        now[0] += 4000  # the cache is old and the issuer is down: the known keys stay in use
        assert (await keys.key("key-1")).n == key.n

    asyncio.run(scenario())


def test_ac3_no_key_at_all_is_503_not_401(key: TestKey) -> None:
    issuer = FakeIssuer([key], down=True)

    async def scenario(api: Api) -> None:
        reply = await api("GET", "/me", token=mint(key, claims()))
        assert reply.status == 503

    run(oidc(), scenario, issuer)


def test_ac3_a_discovery_document_of_another_issuer_is_refused(key: TestKey) -> None:
    async def lying(url: str) -> bytes:
        if url == DISCOVERY:
            return json.dumps({"issuer": "https://evil.test/realms/cairn", "jwks_uri": JWKS_URI}).encode()
        return await FakeIssuer([key]).get(url)

    async def scenario() -> None:
        with pytest.raises(Exception, match="no signing key"):
            await KeySet(ISSUER, lying).key("key-1")

    asyncio.run(scenario())


def test_ac3_a_jwks_uri_on_another_host_scheme_or_port_is_refused(key: TestKey) -> None:
    for jwks_uri in (
        "https://evil.test/realms/cairn/protocol/openid-connect/certs",
        "https://sso.example.test:8443/realms/cairn/protocol/openid-connect/certs",
        "http://sso.example.test/realms/cairn/protocol/openid-connect/certs",
    ):

        async def elsewhere(url: str, jwks_uri: str = jwks_uri) -> bytes:
            if url == DISCOVERY:
                return json.dumps({"issuer": ISSUER, "jwks_uri": jwks_uri}).encode()
            return await FakeIssuer([key]).get(JWKS_URI)  # the keys are fine: the place is not

        async def scenario(get: Callable[[str], Awaitable[bytes]] = elsewhere) -> None:
            with pytest.raises(KeysUnavailable):
                await KeySet(ISSUER, get).key("key-1")

        asyncio.run(scenario())

    async def explicit_port(url: str) -> bytes:  # the same place, the default port written out
        if url == DISCOVERY:
            return json.dumps({"issuer": ISSUER, "jwks_uri": JWKS_URI.replace(".test/", ".test:443/")}).encode()
        return await FakeIssuer([key]).get(JWKS_URI)

    async def accepted() -> None:
        assert (await KeySet(ISSUER, explicit_port).key("key-1")).n == key.n

    asyncio.run(accepted())


def test_ac2_json_constants_are_refused(key: TestKey) -> None:
    for constant in ("NaN", "Infinity", "-Infinity"):
        body = tokens.b64url_encode(f'{{"sub": "x", "exp": {constant}}}'.encode())
        head = _segment({"alg": "RS256", "kid": key.kid})
        with pytest.raises(tokens.TokenError, match="malformed"):
            tokens.parse(f"{head}.{body}.")


# --- AC4: roles ----------------------------------------------------------------------------------------------------


def test_ac4_reads_need_a_cairn_role_and_writes_need_a_writer_role(key: TestKey, database: str) -> None:
    reader = mint(key, claims(realm_access={"roles": ["risk-manager", "rssi", "it-manager"]}))
    nobody = mint(key, claims(realm_access={"roles": ["offline_access"]}, resource_access={"x": {"roles": ["admin"]}}))

    async def scenario(api: Api) -> None:
        # /me needs no role, so the UI can say "no access"; every other route needs one of Cairn's roles.
        me = await api("GET", "/me", token=nobody)
        assert me.status == 200 and as_dict(me.body)["roles"] == []
        for path in ("/cis", "/classes", "/jobs", "/reports/single-points-of-failure"):
            refused = await api("GET", path, token=nobody)
            assert refused.status == 403, path
            assert 'error="insufficient_scope"' in refused.headers["www-authenticate"]
            # A reader passes the role check. A real database: with an unreachable one, each read waits 5 s for it.
            assert (await api("GET", path, token=reader)).status not in (401, 403), path
        for role in ("risk-manager", "rssi", "it-manager", "admin", "importer", "product-owner"):
            one = mint(key, claims(realm_access={"roles": [role]}))
            assert (await api("GET", "/classes", token=one)).status not in (401, 403), role
        writes = [
            ("POST", "/cis", {"class": "server", "name": "x"}),
            ("PATCH", "/cis/00000000-0000-0000-0000-000000000001", {"name": "y"}),
            ("DELETE", "/cis/00000000-0000-0000-0000-000000000001", None),
            ("POST", "/relationships", None),
            ("POST", "/imports/cis?apply=true", "class,name\nserver,x\n"),
            ("POST", "/jobs/schedules/cleanup_old_jobs/run", None),
            ("PATCH", "/jobs/schedules/cleanup_old_jobs", {"enabled": False}),
        ]
        for method, path, body in writes:
            for token in (reader, nobody):
                reply = await api(method, path, token=token, body=body)
                assert reply.status == 403, (method, path, reply.body)
                assert 'error="insufficient_scope"' in reply.headers["www-authenticate"]

    run(oidc(database), scenario, FakeIssuer([key]))


PUBLIC_PATHS = {"/config", "/healthz", "/readyz"}


def _operations(app: FastAPI) -> list[tuple[str, str, dict[str, object]]]:
    paths = app.openapi()["paths"]
    return [(path, method, op) for path, ops in paths.items() for method, op in ops.items()]


def test_ac4_every_data_route_is_behind_the_dependency() -> None:
    app = create_app()
    doc = app.openapi()
    assert "bearer" in doc["components"]["securitySchemes"]
    operations = _operations(app)
    assert len(operations) > 20  # the loop below really checks the routes
    for path, method, op in operations:
        if path in PUBLIC_PATHS:
            assert "security" not in op, path
            continue
        assert op.get("security") == [{"bearer": []}], (method, path)
        responses = op["responses"]
        assert isinstance(responses, dict) and "401" in responses, (method, path)
        assert ("403" in responses) == (path != "/me"), (method, path)
    assert {path for path, _, _ in operations} >= PUBLIC_PATHS


def test_ac4_every_operation_answers_401_without_a_token(key: TestKey) -> None:
    app = create_app(oidc(), http_get=FakeIssuer([key]).get)
    operations = [(path, method) for path, method, _ in _operations(app) if path not in PUBLIC_PATHS]

    async def scenario() -> None:
        async with app.router.lifespan_context(app):
            for path, method in operations:
                concrete = re.sub(r"\{[^}]+\}", "00000000-0000-0000-0000-000000000001", path)
                reply = await call(app, method.upper(), concrete)
                assert reply.status == 401, (method, path, reply.status)
                assert reply.headers["www-authenticate"].startswith("Bearer"), (method, path)

    asyncio.run(scenario())


def test_ac4_the_span_carries_the_subject_and_no_personal_data(key: TestKey) -> None:
    spans = InMemorySpanExporter()
    settings = oidc()
    telemetry = Telemetry.create(settings)
    telemetry.tracer_provider.add_span_processor(SimpleSpanProcessor(spans))

    async def scenario(api: Api) -> None:
        assert (await api("GET", "/me", token=mint(key, claims()))).status == 200

    try:
        run(settings, scenario, FakeIssuer([key]), telemetry)
    finally:
        telemetry.shutdown()
    server = [s for s in spans.get_finished_spans() if s.name == "GET /me"]
    assert server and server[0].attributes is not None
    assert server[0].attributes["enduser.id"] == "5f0c2d1e-ana"
    text = str([dict(s.attributes or {}) for s in spans.get_finished_spans()])
    assert "Ana Example" not in text and "ana@example.test" not in text and "'ana'" not in text


# --- AC5: /config and the open mode ---------------------------------------------------------------------------------


def test_ac5_config_is_public_and_gives_what_the_ui_needs(key: TestKey) -> None:
    async def scenario(api: Api) -> None:
        reply = await api("GET", "/config")
        assert reply.status == 200
        assert reply.body == {"auth_mode": "oidc", "issuer": ISSUER, "client_id": "cairn-ui"}
        assert (await api("GET", "/healthz")).status == 200

    run(oidc(), scenario, FakeIssuer([key]))


def test_ac5_open_mode_needs_no_token_and_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    async def scenario(api: Api) -> None:
        assert (await api("GET", "/config")).body == {"auth_mode": "open", "issuer": None, "client_id": None}
        me = as_dict((await api("GET", "/me")).body)
        assert me["auth_mode"] == "open" and me["subject"] is None and me["roles"] == []

    run(Settings(database_url=DEAD_URL), scenario)
    warnings = [json.loads(x) for x in capsys.readouterr().err.splitlines() if x.startswith("{")]
    assert any(w["level"] == "WARNING" and "SIGN-IN IS OFF" in w["message"] for w in warnings)


# --- AC6: configuration --------------------------------------------------------------------------------------------


def test_ac6_from_env_reads_the_auth_settings() -> None:
    base = {"CAIRN_DATABASE_URL": "postgresql://x/y"}
    s = Settings.from_env(
        {
            **base,
            "CAIRN_AUTH_MODE": "oidc",
            "CAIRN_OIDC_ISSUER": ISSUER,
            "CAIRN_OIDC_AUDIENCE": "cairn",
            "CAIRN_OIDC_CLIENT_ID": "cairn-ui",
        },
        require_auth_mode=True,
    )
    assert (s.auth_mode, s.oidc_issuer, s.oidc_audience, s.ui_client_id) == ("oidc", ISSUER, "cairn", "cairn-ui")
    assert Settings.from_env({**base, "CAIRN_AUTH_MODE": "open"}, require_auth_mode=True).auth_mode == "open"
    # Tools that serve no HTTP (migrate, worker) and older callers: no mode means open.
    assert Settings.from_env(base).auth_mode == "open"
    assert Settings(database_url="x").auth_mode == "open"


def test_ac6_the_server_needs_an_explicit_choice_and_oidc_needs_issuer_and_audience() -> None:
    base = {"CAIRN_DATABASE_URL": "postgresql://x/y"}
    with pytest.raises(ConfigError, match="CAIRN_AUTH_MODE"):
        Settings.from_env(base, require_auth_mode=True)
    with pytest.raises(ConfigError, match="CAIRN_AUTH_MODE"):
        Settings.from_env({**base, "CAIRN_AUTH_MODE": "none"})
    with pytest.raises(ConfigError, match="CAIRN_OIDC_ISSUER"):
        Settings.from_env({**base, "CAIRN_AUTH_MODE": "oidc", "CAIRN_OIDC_AUDIENCE": "cairn"})
    with pytest.raises(ConfigError, match="CAIRN_OIDC_AUDIENCE"):
        Settings.from_env({**base, "CAIRN_AUTH_MODE": "oidc", "CAIRN_OIDC_ISSUER": ISSUER})
    with pytest.raises(ConfigError, match="https"):
        Settings(database_url="x", auth_mode="oidc", oidc_issuer="http://sso.example.test/realms/x", oidc_audience="c")
    with pytest.raises(ConfigError, match="user name or a password") as refused:
        Settings(
            database_url="x", auth_mode="oidc", oidc_issuer="https://u:secret@sso.example.test/r", oidc_audience="c"
        )
    assert "secret" not in str(refused.value)  # the message must not repeat the value
    with pytest.raises(ConfigError, match="user name or a password"):
        Settings(database_url="x", auth_mode="oidc", oidc_issuer="https://u@sso.example.test/r", oidc_audience="c")
    local = Settings(
        database_url="x", auth_mode="oidc", oidc_issuer="http://127.0.0.1:8081/realms/x", oidc_audience="c"
    )
    assert local.oidc_issuer  # plain http only on this machine (tests, local development)


def test_ac6_the_server_entry_point_refuses_to_start_without_a_mode(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CAIRN_DATABASE_URL", DEAD_URL)
    monkeypatch.delenv("CAIRN_AUTH_MODE", raising=False)
    with pytest.raises(SystemExit) as exited:
        main.create_app()
    assert exited.value.code == 2
    (line,) = [json.loads(x) for x in capsys.readouterr().err.splitlines() if x.startswith("{")]
    assert line["level"] == "ERROR" and "CAIRN_AUTH_MODE" in line["message"]
    monkeypatch.setenv("CAIRN_AUTH_MODE", "open")
    assert isinstance(main.create_app(), FastAPI)


def test_ac6_helm_chart_has_no_default_mode_and_the_deploy_chooses_open() -> None:
    chart = ROOT / "deploy" / "helm" / "cairn"
    values = (chart / "values.yaml").read_text(encoding="utf-8")
    # No default: `required` in the template stops an install that does not choose.
    assert re.search(r'^auth:\s*\n(\s+#.*\n|\s+\w+:.*\n)*\s+mode: ""\n', values, re.M)
    for name in ("issuer:", "audience:", "clientId:"):
        assert name in values.split("auth:")[1]
    helpers = (chart / "templates" / "_helpers.tpl").read_text(encoding="utf-8")
    for env in ("CAIRN_AUTH_MODE", "CAIRN_OIDC_ISSUER", "CAIRN_OIDC_AUDIENCE", "CAIRN_OIDC_CLIENT_ID"):
        assert env in helpers
    assert 'required "auth.mode is required' in helpers
    # The OpenShift deploy chooses `open` on purpose, for now.
    deploy = (ROOT / "deploy" / "targets" / "openshift" / "deploy").read_text(encoding="utf-8")
    assert '--set-string "auth.mode=open"' in deploy


# --- AC7: actor and origin on change sets (PostgreSQL) -------------------------------------------------------------


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"auth_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"')
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def rows(url: str, sql: str) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode()).fetchall()


def test_ac7_a_signed_in_change_records_the_token_user_not_the_declared_one(database: str, key: TestKey) -> None:
    token = mint(key, claims())

    async def scenario(api: Api) -> None:
        created = await api(
            "POST",
            "/cis",
            token=token,
            body={"class": "application", "name": "web01", "lifecycle": "active"},  # product owner (ADR 0066)
            headers={"X-Actor": "mallory", "X-Change-Reason": "racked", "X-Cairn-Origin": "ui"},
        )
        assert created.status == 201, created.body
        ci = as_dict(created.body)["id"]
        history = await api("GET", f"/cis/{ci}/history", token=token)
        assert history.status == 200 and isinstance(history.body, list)
        change = as_dict(as_dict(history.body[0])["change_set"])
        assert change["actor"] == "ana" and change["actor_subject"] == "5f0c2d1e-ana"
        assert change["origin"] == "ui" and change["reason"] == "racked"
        assert (await api("PATCH", f"/cis/{ci}", token=token, body={"name": "web02"})).status == 200
        imported = await api("POST", "/imports/cis?apply=true", token=token, body="class,name\napplication,web03\n")
        assert imported.status == 200, imported.body
        bad = await api(
            "POST", "/cis", token=token, body={"class": "server", "name": "x"}, headers={"X-Cairn-Origin": "job"}
        )
        assert bad.status == 422  # clients may say only `ui` or `api`

    run(oidc(database), scenario, FakeIssuer([key]))
    found = rows(database, "select actor, actor_subject, origin from cmdb.change_set order by id")
    assert found == [("ana", "5f0c2d1e-ana", "ui"), ("ana", "5f0c2d1e-ana", "api"), ("ana", "5f0c2d1e-ana", "csv")]


def test_ac7_a_machine_client_is_the_actor_by_its_name(database: str, key: TestKey) -> None:
    token = mint(
        key,
        claims(
            sub="svc-0001",
            azp="cairn-importer",
            client_id="cairn-importer",  # Keycloak adds it to client-credentials tokens
            preferred_username=None,
            name=None,
            realm_access={"roles": ["importer"]},
        ),
    )

    async def scenario(api: Api) -> None:
        reply = await api("POST", "/cis", token=token, body={"class": "server", "name": "web01"})
        assert reply.status == 201, reply.body

    run(oidc(database), scenario, FakeIssuer([key]))
    assert rows(database, "select actor, actor_subject, origin from cmdb.change_set") == [
        ("cairn-importer", "svc-0001", "api")
    ]


def test_ac7_a_person_without_a_username_is_the_actor_by_subject_not_by_the_ui_client(
    database: str, key: TestKey
) -> None:
    token = mint(key, claims(sub="5f0c2d1e-zoe", preferred_username=None, azp="cairn-ui"))

    async def scenario(api: Api) -> None:
        reply = await api("POST", "/cis", token=token, body={"class": "application", "name": "web01"})
        assert reply.status == 201, reply.body

    run(oidc(database), scenario, FakeIssuer([key]))
    assert rows(database, "select actor, actor_subject from cmdb.change_set") == [("5f0c2d1e-zoe", "5f0c2d1e-zoe")]


def test_ac7_actor_rules_for_people_and_machines() -> None:
    person = claims(preferred_username=None)
    assert not is_machine(person)
    assert is_machine(claims(client_id="cairn-importer", preferred_username=None))
    assert is_machine(claims(preferred_username="service-account-cairn-importer"))
    assert Identity(mode="oidc", subject="s", client_id="cairn-ui").actor == "s"
    assert Identity(mode="oidc", subject="s", client_id="cairn-importer", machine=True).actor == "cairn-importer"
    machine_with_name = Identity(
        mode="oidc", subject="s", username="service-account-cairn-importer", client_id="cairn-importer", machine=True
    )
    assert machine_with_name.actor == "service-account-cairn-importer"
    assert Identity(mode="oidc", subject="s", username="ana", client_id="cairn-ui").actor == "ana"


def test_ac7_jobs_record_the_signed_in_actor(database: str, key: TestKey) -> None:
    token = mint(key, claims(realm_access={"roles": ["admin"]}))

    async def scenario(api: Api) -> None:
        ran = await api("POST", "/jobs/schedules/cleanup_old_jobs/run", token=token, headers={"X-Actor": "mallory"})
        assert ran.status == 201, ran.body
        assert as_dict(ran.body)["created_by"] == "ana"
        off = await api("PATCH", "/jobs/schedules/cleanup_old_jobs", token=token, body={"enabled": False})
        assert off.status == 200 and as_dict(off.body)["updated_by"] == "ana"

    run(oidc(database), scenario, FakeIssuer([key]))
    assert rows(database, "select action, actor from jobs.schedule_event order by id") == [
        ("run_now", "ana"),
        ("disabled", "ana"),
    ]


def test_ac7_open_mode_keeps_the_declared_actor_and_records_the_origin(database: str) -> None:
    async def scenario(api: Api) -> None:
        reply = await api("POST", "/cis", body={"class": "server", "name": "web01"}, headers={"X-Actor": "bob"})
        assert reply.status == 201, reply.body
        ui = await api("POST", "/cis", body={"class": "server", "name": "web02"}, headers={"X-Cairn-Origin": "ui"})
        assert ui.status == 201, ui.body
        imported = await api("POST", "/imports/cis?apply=true", body="class,name\nserver,web03\n")
        assert imported.status == 200, imported.body

    run(Settings(database_url=database), scenario)
    assert rows(database, "select actor, actor_subject, origin from cmdb.change_set order by id") == [
        ("bob", None, "api"),
        ("anonymous", None, "ui"),
        ("anonymous", None, "csv"),
    ]


def test_ac7_the_database_requires_a_known_origin_on_new_change_sets(database: str) -> None:
    rows(database, "select cmdb.begin_change('old-style call')")  # 1 to 4 arguments still work: origin is `api`
    for bad in (
        "select cmdb.begin_change('x', null, null, null, 'mail')",
        "select cmdb.begin_change('x', null, null, null, null)",
    ):
        with pytest.raises(psycopg.errors.CheckViolation):
            rows(database, bad)
    assert rows(database, "select origin from cmdb.change_set") == [("api",)]
