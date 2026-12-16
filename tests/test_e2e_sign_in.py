"""End-to-end UI tests of sign-in (roadmap 1.2): the code flow with PKCE, roles in the page, refresh and sign-out.

Same harness as tests/test_e2e_ui.py (built UI, real API, real PostgreSQL), but the app runs with
`CAIRN_AUTH_MODE=oidc`, and the OIDC issuer is a small stub on a second port of 127.0.0.1: another origin, as a
real Keycloak is, so the browser calls its discovery and token endpoints across origins, with CORS. The browser may
reach exactly these two origins; any other request fails the test (ADR 0009). The stub signs RS256 tokens with a
key made by `tests/test_auth.py`'s code, approves at once the user named by the `test-user` cookie, and checks the
PKCE verifier. The API reads the issuer's keys in process (`StubIssuer.http_get`). `ci/e2e` runs this file.

Other e2e files may reuse this harness, as tests/test_e2e_edit.py reuses tests/test_e2e_ui.py: import the fixtures
`demo_database`, `built_ui`, `browser`, `issuer`, `base_url` and `page` (all of them: `page` needs `issuer`), and use
`sign_in_as(page, base_url, user)` with a user of `USERS` (a module may add its own `User` there).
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
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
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
from playwright.sync_api import Browser, Page, Route, expect

import test_e2e_ui
from cairn.app import create_app
from cairn.config import Settings
from test_auth import TestKey, mint

# The harness of tests/test_e2e_ui.py, except `base_url` and `page`: the app runs in oidc mode, and the browser may
# also reach the stub issuer (below).
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
browser = test_e2e_ui.browser

AUDIENCE = "cairn"
CLIENT_ID = "cairn-ui"
PREFIX = "/test-issuer"


# --- A stub OIDC issuer, on its own origin ---------------------------------------------------------------------------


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
    issuer: str = ""  # its URL, set when its server starts
    app_origin: str = ""  # the origin of the app, set when the app starts: CORS and redirect URIs
    no_cors: set[str] = field(default_factory=set)  # paths (after PREFIX) that send no CORS header, for a test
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

    @property
    def origin(self) -> str:
        parts = urlsplit(self.issuer)
        return f"{parts.scheme}://{parts.netloc}"

    def app(self) -> FastAPI:
        """The issuer's own web app. The browser calls discovery, token and JWKS from the app's origin: CORS."""
        app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
        app.include_router(self.router())
        cors_paths = {f"{PREFIX}/.well-known/openid-configuration", f"{PREFIX}/token", f"{PREFIX}/jwks"}

        @app.middleware("http")
        async def cors(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
            path = request.url.path
            allowed = (
                path in cors_paths
                and path.removeprefix(PREFIX) not in self.no_cors
                and request.headers.get("origin") == self.app_origin
            )
            if request.method == "OPTIONS" and path in cors_paths:  # a preflight
                response = Response(status_code=204)
                if allowed:
                    response.headers["Access-Control-Allow-Methods"] = "GET, POST"
                    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
                    response.headers["Access-Control-Max-Age"] = "60"
            else:
                response = await call_next(request)
            if allowed:
                response.headers["Access-Control-Allow-Origin"] = self.app_origin
            response.headers["Vary"] = "Origin"
            return response

        return app

    def router(self) -> APIRouter:
        router = APIRouter(prefix=PREFIX, include_in_schema=False)

        def check_redirect(uri: str) -> None:
            if not uri.startswith(f"{self.app_origin}/ui/"):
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


@contextmanager
def _serve(app: FastAPI) -> Iterator[str]:
    """Run `app` with uvicorn on a free port of 127.0.0.1, in a thread; give its origin."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, log_config=None))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        assert thread.is_alive(), "the server stopped during start-up"
        assert time.monotonic() < deadline, "the server did not start within 20 seconds"
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()


# The stub issuer of each app origin, for `sign_in_as` (which keeps the same arguments as before).
_ISSUERS: dict[str, StubIssuer] = {}


@pytest.fixture(scope="module")
def issuer() -> Iterator[StubIssuer]:
    """The stub issuer, on its own port (so its own origin). http is allowed on the loopback address (ADR 0011)."""
    stub = StubIssuer(TestKey.make("e2e-key-1"))
    with _serve(stub.app()) as origin:
        stub.issuer = origin + PREFIX
        yield stub


@pytest.fixture(scope="module")
def base_url(demo_database: str, built_ui: Path, issuer: StubIssuer) -> Iterator[str]:
    """The app in oidc mode, signing in at the stub issuer. Like test_e2e_ui.base_url otherwise."""
    settings = Settings(
        database_url=demo_database,
        ui_dir=str(built_ui),
        auth_mode="oidc",
        oidc_issuer=issuer.issuer,
        oidc_audience=AUDIENCE,
        oidc_client_id=CLIENT_ID,
    )
    with _serve(create_app(settings, http_get=issuer.http_get)) as origin:
        issuer.app_origin = origin
        _ISSUERS[origin] = issuer
        try:
            yield origin
        finally:
            del _ISSUERS[origin]


@pytest.fixture
def page(browser: Browser, base_url: str, issuer: StubIssuer, request: pytest.FixtureRequest) -> Iterator[Page]:
    """Like test_e2e_ui.page, but the browser may reach exactly two origins: the app and the stub issuer."""
    context = browser.new_context(base_url=base_url)
    outside: list[str] = []

    def block(route: Route) -> None:
        outside.append(route.request.url)
        route.abort()

    allowed = "|".join(re.escape(o) for o in (base_url, issuer.origin))
    context.route(re.compile(rf"^(?!(?:{allowed})/)"), block)
    context.tracing.start(screenshots=True, snapshots=True)
    failed_before = request.session.testsfailed
    try:
        yield context.new_page()
    finally:
        failed = request.session.testsfailed > failed_before or bool(outside)
        try:
            if failed:
                test_e2e_ui.RESULTS.mkdir(exist_ok=True)
                context.tracing.stop(path=test_e2e_ui.RESULTS / f"{request.node.name}.zip")
            else:
                context.tracing.stop()
        finally:
            context.close()
    assert outside == [], f"the UI tried to reach other hosts: {outside}"


def sign_in_as(page: Page, base_url: str, user: str, ttl: int = 300) -> None:
    """Choose the user the stub issuer approves (a cookie of the issuer), then open the home page, which signs in.

    It returns once the sign-in is over: "Sign out" shows (also for a user with no role), or an error. Without this
    wait, a `page.goto` right after it raced the sign-in redirects and was cancelled (ERR_ABORTED), a flaky failure."""
    at = _ISSUERS[base_url].issuer + "/"
    page.context.add_cookies(
        [
            {"name": "test-user", "value": user, "url": at},
            {"name": "test-ttl", "value": str(ttl), "url": at},
        ]
    )
    page.goto("/ui/")
    done = page.get_by_role("button", name="Sign out").or_(page.get_by_role("alert"))
    expect(done.first).to_be_visible(timeout=15_000)


def open_item_list(page: Page, view: str | None = "all") -> None:
    """(UX plan U5: sign-in lands on Home) Wait for Home after `sign_in_as`, then open the item list in the app.

    Not `page.goto("/ui/")`: the tokens live in memory only, so a new page load signs in again, and lands on Home.
    (Changed for UX plan U9: a bare address opens the default view of the profile, "My items" for an editor. The
    tests of before expect every item, so the list opens with `?view=all` unless `view` says another view; with
    None, the bare address.)"""
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()
    page.evaluate(
        "(view) => { history.pushState(null, '', view ? `${document.baseURI}?view=${view}` : document.baseURI);"
        " dispatchEvent(new PopStateEvent('popstate')); }",
        view,
    )
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    # Wait for the list itself, not only its heading: a test that presses Tab while the list still loads can see a
    # part drawn late take or drop the focus (test_e2e_shell failed so in CI).
    expect(page.locator("main .c-loading")).to_have_count(0)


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
    # (UX plan U5: sign-in lands on Home)
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/home")
    header = page.get_by_role("banner")
    expect(header).to_contain_text("Ana Example")
    expect(header).to_contain_text("product-owner")
    expect(header.get_by_role("button", name="Sign out")).to_be_visible()
    assert issuer.count("token:authorization_code") == before + 1
    storage = page.evaluate("() => [localStorage.length, sessionStorage.length, document.cookie]")
    assert storage[0] == 0 and storage[1] == 0, "tokens and the sign-in state must not stay in the browser's storage"


def test_e2e_sign_in_comes_back_to_the_page_asked_for(page: Page, base_url: str, issuer: StubIssuer) -> None:
    page.context.add_cookies([{"name": "test-user", "value": "ana", "url": issuer.issuer + "/"}])
    page.goto("/ui/jobs")
    expect(page.get_by_role("heading", level=1, name="Jobs")).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/jobs")


def test_e2e_a_reader_does_not_see_the_write_actions(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "rita")
    open_item_list(page)
    expect(page.get_by_role("banner")).to_contain_text("Rita Reader")
    expect(page.get_by_role("link", name="demo-app-billing", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="New configuration item")).to_have_count(0)
    expect(page.get_by_role("link", name="Import from a CSV file")).to_have_count(0)
    page.get_by_role("link", name="demo-app-billing", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="demo-app-billing")).to_be_visible()
    expect(page.get_by_role("heading", level=2, name="History")).to_be_visible()
    expect(page.get_by_role("link", name="Edit", exact=True)).to_have_count(0)
    # Changed for UX plan U11: Delete is in the closed "More" menu now, so a check of the button tests nothing.
    # Open the menu (its other items are there) and check that Delete is not offered.
    page.get_by_role("button", name="More", exact=True).click()
    expect(page.get_by_role("menuitem", name="See at a date")).to_be_visible()
    expect(page.get_by_role("menuitem", name="Delete")).to_have_count(0)
    page.keyboard.press("Escape")
    # Changed for UX plan U11: the Overview does not draw the Relationships section; open the Relations tab, where
    # the relationships are listed, and check that none offers Remove.
    page.get_by_role("navigation", name="Views of this item").get_by_role(
        "link", name=re.compile(r"^Relations")
    ).click()
    expect(page.get_by_role("heading", level=2, name="Relationships")).to_be_visible()
    expect(page.locator("#relationships li a").first).to_be_visible()
    expect(page.get_by_role("button", name=re.compile(r"^Remove "))).to_have_count(0)
    # "All pages" first: a link outside the profile (UX plan U2: short navigation per role).
    page.get_by_role("navigation", name="Main").get_by_role("switch", name="All pages").click()
    page.get_by_role("link", name="Jobs").click()
    expect(page.get_by_role("heading", level=1, name="Jobs")).to_be_visible()
    expect(page.get_by_role("cell").first).to_be_visible()
    expect(page.get_by_role("button", name=re.compile(r"now$"))).to_have_count(0)


def test_e2e_a_writer_creates_an_item_and_the_history_shows_their_username(
    page: Page, base_url: str, demo_database: str
) -> None:
    sign_in_as(page, base_url, "ana")
    open_item_list(page)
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
    # "All pages" first: a link outside the profile (UX plan U2: short navigation per role).
    page.get_by_role("navigation", name="Main").get_by_role("switch", name="All pages").click()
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
    expect(page).to_have_title("Signed out · Cairn")
    expect(page.get_by_role("banner")).not_to_contain_text("Ana Example")
    ended = issuer.ended[-1]
    assert issuer.id_tokens.get(ended.get("id_token_hint", "")) == "ana"
    assert ended["post_logout_redirect_uri"] == f"{base_url}/ui/signed-out"
    page.get_by_role("button", name="Sign in").click()
    # (UX plan U5: sign-in lands on Home)
    expect(page.get_by_role("heading", level=1, name="Home")).to_be_visible()
    expect(page.get_by_role("banner")).to_contain_text("Ana Example")


def test_e2e_a_user_without_a_role_sees_the_no_role_page(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "nora")
    expect(page.get_by_role("heading", level=1, name="You have no role in Cairn")).to_be_visible()
    expect(page).to_have_title("No access · Cairn")
    expect(page.get_by_role("banner")).to_contain_text("Nora Nobody")
    expect(page.get_by_role("navigation", name="Main")).to_have_count(0)
    expect(page.get_by_role("button", name="Sign out")).to_be_visible()


def test_e2e_a_401_from_the_api_starts_the_sign_in_again(page: Page, base_url: str, issuer: StubIssuer) -> None:
    sign_in_as(page, base_url, "ana")
    open_item_list(page)
    before = issuer.count("authorize")
    # The API refuses the token once, as after a key rotation or a revoked session.
    page.route(
        re.compile(r"/jobs/schedules$"),
        lambda route: route.fulfill(
            status=401, json={"detail": "token expired"}, headers={"WWW-Authenticate": 'Bearer realm="cairn"'}
        ),
        times=1,
    )
    # "All pages" first: a link outside the profile (UX plan U2: short navigation per role).
    page.get_by_role("navigation", name="Main").get_by_role("switch", name="All pages").click()
    page.get_by_role("link", name="Jobs").click()
    expect(page.get_by_role("button", name=re.compile(r"now$")).first).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/jobs")
    assert issuer.count("authorize") == before + 1


def test_e2e_a_second_401_right_after_signing_in_again_shows_an_error(
    page: Page, base_url: str, issuer: StubIssuer
) -> None:
    sign_in_as(page, base_url, "ana")
    open_item_list(page)
    before = issuer.count("authorize")
    # The API keeps refusing the token: one new sign-in, then an error, not a loop of redirects.
    page.route(
        re.compile(r"/jobs/schedules$"),
        lambda route: route.fulfill(
            status=401, json={"detail": "token expired"}, headers={"WWW-Authenticate": 'Bearer realm="cairn"'}
        ),
    )
    # "All pages" first: a link outside the profile (UX plan U2: short navigation per role).
    page.get_by_role("navigation", name="Main").get_by_role("switch", name="All pages").click()
    page.get_by_role("link", name="Jobs").click()
    expect(page.get_by_role("alert")).to_contain_text("Cairn did not accept your sign-in")
    expect(page.get_by_role("button", name="Sign in again")).to_be_visible()
    expect(page).to_have_title("Sign-in failed · Cairn")
    page.wait_for_timeout(500)  # no other redirect comes later
    assert issuer.count("authorize") == before + 1


def test_e2e_a_callback_with_another_state_shows_an_error_and_asks_for_no_token(
    page: Page, base_url: str, issuer: StubIssuer
) -> None:
    before = issuer.count("token:authorization_code")
    page.goto("/ui/signed-in?code=x&state=wrong")
    expect(page.get_by_role("alert")).to_contain_text("could not be completed")
    expect(page).to_have_url(f"{base_url}/ui/signed-in")  # the code and state are gone from the URL
    expect(page).to_have_title("Sign-in failed · Cairn")
    assert issuer.count("token:authorization_code") == before


def test_e2e_without_cors_at_the_issuer_the_token_request_fails_with_an_error(
    page: Page, base_url: str, issuer: StubIssuer
) -> None:
    """The browser calls the token endpoint across origins: an issuer that does not allow Cairn's origin fails."""
    before = issuer.count("token:authorization_code")
    issuer.no_cors.add("/token")
    try:
        sign_in_as(page, base_url, "ana")
        expect(page.get_by_role("alert")).to_contain_text("could not be completed")
        expect(page).to_have_url(f"{base_url}/ui/signed-in")
        expect(page.get_by_role("banner")).not_to_contain_text("Ana Example")
    finally:
        issuer.no_cors.discard("/token")
    assert issuer.count("token:authorization_code") == before + 1  # sent, but the browser hides the answer


def test_e2e_a_reader_who_opens_the_new_item_page_lands_on_the_list(page: Page, base_url: str) -> None:
    sign_in_as(page, base_url, "rita")
    expect(page.get_by_role("banner")).to_contain_text("Rita Reader")
    page.goto("/ui/cis/new")
    expect(page.get_by_role("heading", level=1, name="Configuration items")).to_be_visible()
    expect(page).to_have_url(f"{base_url}/ui/")
    expect(page.get_by_role("heading", level=1, name="New configuration item")).to_have_count(0)
