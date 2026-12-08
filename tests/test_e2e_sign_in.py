"""End-to-end UI tests of sign-in (roadmap 1.2): the code flow with PKCE, roles in the page, refresh and sign-out.

Same harness as tests/test_e2e_ui.py (built UI, real API, real PostgreSQL, a browser that may only reach the app),
but the app runs with `CAIRN_AUTH_MODE=oidc`. The browser fails every request to another host (ADR 0009), so the
OIDC issuer is a small stub served by the app itself under `/test-issuer`, for these tests only. It signs RS256
tokens with a key made by `tests/test_auth.py`'s code, approves at once the user named by the `test-user` cookie,
and checks the PKCE verifier. `ci/e2e` runs this file.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import base64
import hashlib
import json
import re
import secrets
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
import uvicorn
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from playwright.sync_api import Page, expect

import test_e2e_ui
from cairn.app import create_app
from cairn.config import Settings
from test_auth import TestKey, mint

# The harness of tests/test_e2e_ui.py, except `base_url`: this file runs the app in oidc mode (below).
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
browser = test_e2e_ui.browser
page = test_e2e_ui.page

AUDIENCE = "cairn"
CLIENT_ID = "cairn-ui"
PREFIX = "/test-issuer"


# --- A stub OIDC issuer, served from the app's origin ----------------------------------------------------------------


@dataclass(frozen=True)
class User:
    subject: str
    username: str
    name: str
    roles: tuple[str, ...]


USERS = {
    "ana": User("sub-ana", "ana", "Ana Example", ("product-owner",)),
    "rita": User("sub-rita", "rita", "Rita Reader", ("risk-manager",)),
    "nora": User("sub-nora", "nora", "Nora Nobody", ()),
}


@dataclass(frozen=True)
class Grant:
    """What the issuer remembers about a code, or a refresh token."""

    user: User
    ttl: int
    client_id: str
    redirect_uri: str = ""
    challenge: str = ""
    nonce: str = ""


@dataclass
class StubIssuer:
    """Discovery, authorize (approves at once), token (code with PKCE, refresh), JWKS and end session."""

    key: TestKey
    issuer: str = ""
    codes: dict[str, Grant] = field(default_factory=dict)
    refresh_tokens: dict[str, Grant] = field(default_factory=dict)
    id_tokens: dict[str, str] = field(default_factory=dict)  # ID token -> username
    refreshed_access: set[str] = field(default_factory=set)  # access tokens given for a refresh token
    calls: list[str] = field(default_factory=list)
    ended: list[dict[str, str]] = field(default_factory=list)

    def discovery(self) -> dict[str, str]:
        return {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/authorize",
            "token_endpoint": f"{self.issuer}/token",
            "end_session_endpoint": f"{self.issuer}/logout",
            "jwks_uri": f"{self.issuer}/jwks",
        }

    async def http_get(self, url: str) -> bytes:
        """The API's reads of the discovery document and keys, served in process (no proxy, no thread)."""
        if url == f"{self.issuer}/.well-known/openid-configuration":
            return json.dumps(self.discovery()).encode()
        if url == f"{self.issuer}/jwks":
            return json.dumps({"keys": [self.key.jwk()]}).encode()
        raise OSError("not found")

    def count(self, call: str) -> int:
        return self.calls.count(call)

    def tokens(self, grant: Grant, nonce: str | None) -> dict[str, object]:
        now = int(time.time())
        user = grant.user
        common = {"iss": self.issuer, "sub": user.subject, "iat": now, "azp": grant.client_id, "sid": "s-1"}
        access = mint(
            self.key,
            {
                **common,
                "aud": [AUDIENCE, "account"],
                "typ": "Bearer",
                "exp": now + grant.ttl,
                "preferred_username": user.username,
                "name": user.name,
                "realm_access": {"roles": ["offline_access", *user.roles]},
            },
        )
        refresh = mint(
            self.key, {**common, "aud": self.issuer, "typ": "Refresh", "exp": now + 1800, "jti": secrets.token_hex(8)}
        )
        self.refresh_tokens[refresh] = grant
        answer: dict[str, object] = {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": grant.ttl,
            "refresh_token": refresh,
            "refresh_expires_in": 1800,
        }
        if nonce is not None:
            id_token = mint(
                self.key, {**common, "aud": grant.client_id, "typ": "ID", "exp": now + grant.ttl, "nonce": nonce}
            )
            self.id_tokens[id_token] = user.username
            answer["id_token"] = id_token
        return answer

    def router(self, app_origin: str) -> APIRouter:
        router = APIRouter(prefix=PREFIX, include_in_schema=False)

        def check_redirect(uri: str) -> None:
            if not uri.startswith(f"{app_origin}/ui/"):
                raise HTTPException(400, "redirect_uri not allowed")

        @router.get("/.well-known/openid-configuration")
        async def discovery() -> JSONResponse:
            return JSONResponse(self.discovery())

        @router.get("/jwks")
        async def jwks() -> JSONResponse:
            return JSONResponse({"keys": [self.key.jwk()]})

        @router.get("/authorize")
        async def authorize(request: Request) -> Response:
            self.calls.append("authorize")
            q = request.query_params
            check_redirect(q.get("redirect_uri", ""))
            if q.get("response_type") != "code" or q.get("client_id") != CLIENT_ID:
                raise HTTPException(400, "bad request")
            if q.get("code_challenge_method") != "S256" or len(q.get("code_challenge", "")) != 43:
                raise HTTPException(400, "PKCE with S256 is required")
            if not q.get("state") or not q.get("nonce"):
                raise HTTPException(400, "state and nonce are required")
            login = q.get("login_hint") or request.cookies.get("test-user", "")
            user = USERS.get(login)
            if user is None:
                raise HTTPException(400, "unknown test user")
            code = secrets.token_urlsafe(24)
            self.codes[code] = Grant(
                user=user,
                ttl=int(request.cookies.get("test-ttl", "300")),
                client_id=CLIENT_ID,
                redirect_uri=q["redirect_uri"],
                challenge=q["code_challenge"],
                nonce=q["nonce"],
            )
            back = urlencode({"code": code, "state": q["state"], "iss": self.issuer})
            return RedirectResponse(f"{q['redirect_uri']}?{back}", status_code=302)

        @router.post("/token")
        async def token(request: Request) -> JSONResponse:
            form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
            grant_type = form.get("grant_type", "")
            self.calls.append(f"token:{grant_type}")
            if form.get("client_id") != CLIENT_ID:
                return JSONResponse({"error": "invalid_client"}, status_code=401)
            if grant_type == "authorization_code":
                grant = self.codes.pop(form.get("code", ""), None)  # a code works once
                verifier = form.get("code_verifier", "")
                challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
                if grant is None or grant.redirect_uri != form.get("redirect_uri") or challenge != grant.challenge:
                    return JSONResponse({"error": "invalid_grant"}, status_code=400)
                return JSONResponse(self.tokens(grant, grant.nonce))
            if grant_type == "refresh_token":
                grant = self.refresh_tokens.pop(form.get("refresh_token", ""), None)  # rotated, as Keycloak can
                if grant is None:
                    return JSONResponse({"error": "invalid_grant"}, status_code=400)
                answer = self.tokens(grant, None)
                self.refreshed_access.add(str(answer["access_token"]))
                return JSONResponse(answer)
            return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)

        @router.get("/logout")
        async def logout(request: Request) -> Response:
            self.calls.append("logout")
            q = dict(request.query_params)
            check_redirect(q.get("post_logout_redirect_uri", ""))
            self.ended.append(q)
            return RedirectResponse(q["post_logout_redirect_uri"], status_code=302)

        return router


@pytest.fixture(scope="module")
def issuer() -> StubIssuer:
    return StubIssuer(TestKey.make("e2e-key-1"))


@pytest.fixture(scope="module")
def base_url(demo_database: str, built_ui: Path, issuer: StubIssuer) -> Iterator[str]:
    """The app in oidc mode, with the stub issuer on its own origin. Like test_e2e_ui.base_url otherwise."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
    issuer.issuer = origin + PREFIX  # http is allowed on the loopback address (ADR 0011)
    settings = Settings(
        database_url=demo_database,
        ui_dir=str(built_ui),
        auth_mode="oidc",
        oidc_issuer=issuer.issuer,
        oidc_audience=AUDIENCE,
        oidc_client_id=CLIENT_ID,
    )
    app: FastAPI = create_app(settings, http_get=issuer.http_get)
    app.include_router(issuer.router(origin))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, log_config=None))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        assert thread.is_alive(), "the API server stopped during start-up"
        assert time.monotonic() < deadline, "the API server did not start within 20 seconds"
        time.sleep(0.05)
    try:
        yield origin
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()


def sign_in_as(page: Page, base_url: str, user: str, ttl: int = 300) -> None:
    """Choose the user the stub issuer approves, then open the home page, which signs in."""
    page.context.add_cookies(
        [
            {"name": "test-user", "value": user, "url": base_url + PREFIX + "/"},
            {"name": "test-ttl", "value": str(ttl), "url": base_url + PREFIX + "/"},
        ]
    )
    page.goto("/ui/")


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


# --- Tests ------------------------------------------------------------------------------------------------------------


def test_e2e_sign_in_shows_the_user_and_keeps_no_token_in_storage(
    page: Page, base_url: str, issuer: StubIssuer
) -> None:
    before = issuer.count("token:authorization_code")
    sign_in_as(page, base_url, "ana")
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/")
    header = page.get_by_role("banner")
    expect(header).to_contain_text("Ana Example")
    expect(header).to_contain_text("product-owner")
    expect(header.get_by_role("button", name="Sign out")).to_be_visible()
    assert issuer.count("token:authorization_code") == before + 1
    storage = page.evaluate("() => [localStorage.length, sessionStorage.length, document.cookie]")
    assert storage[0] == 0 and storage[1] == 0, "tokens and the sign-in state must not stay in the browser's storage"


def test_e2e_sign_in_comes_back_to_the_page_asked_for(page: Page, base_url: str) -> None:
    page.context.add_cookies([{"name": "test-user", "value": "ana", "url": base_url + PREFIX + "/"}])
    page.goto("/ui/jobs")
    expect(page.get_by_role("heading", level=1, name="Jobs")).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/jobs")


def test_e2e_a_reader_does_not_see_the_write_actions(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "rita")
    expect(page.get_by_role("banner")).to_contain_text("Rita Reader")
    expect(page.get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="New configuration item")).to_have_count(0)
    expect(page.get_by_role("link", name="Import from a CSV file")).to_have_count(0)
    page.get_by_role("link", name="demo-app-billing", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="demo-app-billing")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="History")).to_be_visible()
    expect(page.get_by_role("link", name="Edit", exact=True)).to_have_count(0)
    expect(page.get_by_role("button", name="Delete")).to_have_count(0)
    expect(page.get_by_role("button", name=re.compile(r"^Remove "))).to_have_count(0)
    page.get_by_role("link", name="Jobs").click()
    expect(page.get_by_role("heading", level=1, name="Jobs")).to_be_visible()
    expect(page.get_by_role("cell").first).to_be_visible()
    expect(page.get_by_role("button", name=re.compile(r"now$"))).to_have_count(0)


def test_e2e_a_writer_creates_an_item_and_the_history_shows_their_username(
    page: Page, base_url: str, demo_database: str
) -> None:
    sign_in_as(page, base_url, "ana")
    page.get_by_role("link", name="New configuration item").click()
    expect(page.get_by_role("heading", level=1, name="New configuration item")).to_be_visible()
    expect(page.get_by_label("Your name")).to_have_count(0)
    label = str(_scalar(demo_database, "select label from cmdb.ci_class where code = 'application'"))
    page.get_by_label("Class").select_option(label=label)
    page.get_by_label("Name", exact=True).fill("e2e-signin-app")
    page.get_by_label("Reason").fill("e2e sign-in test")
    page.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name="e2e-signin-app", exact=True)).to_be_visible()
    history = page.get_by_role("table").filter(has_text="e2e sign-in test")
    expect(history.get_by_role("cell", name="ana", exact=True)).to_be_visible()
    with psycopg.connect(demo_database) as conn:
        row = conn.execute(
            b"select actor, actor_subject, origin from cmdb.change_set where reason = 'e2e sign-in test'"
        ).fetchone()
    assert row == ("ana", "sub-ana", "ui")


def test_e2e_the_token_is_refreshed_before_it_expires(page: Page, base_url: str, issuer: StubIssuer) -> None:
    before = issuer.count("token:refresh_token")
    sign_in_as(page, base_url, "ana", ttl=6)  # refreshed after 3 seconds
    expect(page.get_by_role("banner")).to_contain_text("Ana Example")
    deadline = time.monotonic() + 20
    while issuer.count("token:refresh_token") <= before:
        assert time.monotonic() < deadline, "the UI did not refresh its token"
        page.wait_for_timeout(250)
    with page.expect_request(lambda r: urlsplit(r.url).path == "/jobs/schedules") as sent:
        page.get_by_role("link", name="Jobs").click()
    authorization = sent.value.headers.get("authorization", "")
    assert authorization.startswith("Bearer ")
    assert authorization.removeprefix("Bearer ") in issuer.refreshed_access
    expect(page.get_by_role("button", name=re.compile(r"now$")).first).to_be_visible()


def test_e2e_sign_out_ends_the_session_at_the_issuer(page: Page, base_url: str, issuer: StubIssuer) -> None:
    sign_in_as(page, base_url, "ana")
    expect(page.get_by_role("banner")).to_contain_text("Ana Example")
    page.get_by_role("button", name="Sign out").click()
    expect(page.get_by_role("heading", level=1, name="You are signed out")).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/signed-out")
    expect(page.get_by_role("banner")).not_to_contain_text("Ana Example")
    ended = issuer.ended[-1]
    assert issuer.id_tokens.get(ended.get("id_token_hint", "")) == "ana"
    assert ended["post_logout_redirect_uri"] == f"{base_url}/ui/signed-out"
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    expect(page.get_by_role("banner")).to_contain_text("Ana Example")


def test_e2e_a_user_without_a_role_sees_the_no_role_page(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "nora")
    expect(page.get_by_role("heading", level=1, name="You have no role in Cairn")).to_be_visible()
    expect(page.get_by_role("banner")).to_contain_text("Nora Nobody")
    expect(page.get_by_role("navigation", name="Main")).to_have_count(0)
    expect(page.get_by_role("button", name="Sign out")).to_be_visible()


def test_e2e_a_401_from_the_api_starts_the_sign_in_again(page: Page, base_url: str, issuer: StubIssuer) -> None:
    sign_in_as(page, base_url, "ana")
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    before = issuer.count("authorize")
    # The API refuses the token once, as after a key rotation or a revoked session.
    page.route(
        re.compile(r"/jobs/schedules$"),
        lambda route: route.fulfill(
            status=401, json={"detail": "token expired"}, headers={"WWW-Authenticate": 'Bearer realm="cairn"'}
        ),
        times=1,
    )
    page.get_by_role("link", name="Jobs").click()
    expect(page.get_by_role("button", name=re.compile(r"now$")).first).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/jobs")
    assert issuer.count("authorize") == before + 1
