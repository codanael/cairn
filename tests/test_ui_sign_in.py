"""Roadmap 1.2: the web UI signs in with the code flow and PKCE (openspec change add-ui-sign-in).

The browser flow itself is tested by tests/test_e2e_sign_in.py and the Angular unit tests (auth.spec.ts,
oidc.spec.ts, sign-in-ui.spec.ts). These tests check the server side and the rules on the UI sources: the pages the
issuer sends the browser back to are served by the API without a token, nothing blocks the browser from calling the
issuer, tokens never go to localStorage, and no sign-in library was added.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import re
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "opentelemetry.sdk"):
        pytest.importorskip(_module)

from starlette.types import Message

from cairn.app import create_app
from cairn.config import Settings

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "ui" / "src" / "app"
ISSUER = "https://sso.example.test/realms/cairn"


async def _no_keys(url: str) -> bytes:
    raise OSError("the issuer is not needed for these tests")


def get(ui_dir: Path, path: str) -> tuple[int, dict[str, str], bytes]:
    """GET `path` from the app in oidc mode, without a token."""
    settings = Settings(
        database_url="postgresql://nobody@127.0.0.1:1/none",
        ui_dir=str(ui_dir),
        auth_mode="oidc",
        oidc_issuer=ISSUER,
        oidc_audience="cairn",
        oidc_client_id="cairn-ui",
    )
    app = create_app(settings, http_get=_no_keys)
    path, _, query = path.partition("?")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "scheme": "http",
        "query_string": query.encode(),
        "headers": [],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
        "app": app,
    }
    sent: list[Message] = []
    request_sent = False

    async def receive() -> Message:
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()  # a file response listens for the client to leave: nobody does
        raise AssertionError("unreachable")

    async def send(message: Message) -> None:
        sent.append(message)

    async def go() -> None:
        async with app.router.lifespan_context(app):  # opens no database connection
            await app(scope, receive, send)

    asyncio.run(go())
    start = next(m for m in sent if m["type"] == "http.response.start")
    headers = {k.decode().lower(): v.decode() for k, v in start["headers"]}
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return int(start["status"]), headers, body


@pytest.fixture
def ui_dir(tmp_path: Path) -> Path:
    (tmp_path / "index.html").write_text("<!doctype html><app-root></app-root>")
    return tmp_path


def test_ac1_the_callback_and_signed_out_pages_serve_the_app_without_a_token(ui_dir: Path) -> None:
    for path in ("/ui/signed-in?code=abc&state=xyz&iss=https%3A%2F%2Fsso.example.test", "/ui/signed-out", "/ui/"):
        status, headers, body = get(ui_dir, path)
        assert status == 200, path
        assert b"<app-root>" in body
        assert headers["content-type"].startswith("text/html")
        assert headers["cache-control"] == "no-cache"


def test_ac1_config_tells_the_ui_where_to_sign_in_without_a_token(ui_dir: Path) -> None:
    status, _, body = get(ui_dir, "/config")
    assert status == 200
    assert json.loads(body) == {"auth_mode": "oidc", "issuer": ISSUER, "client_id": "cairn-ui"}


def test_ac1_no_content_security_policy_blocks_the_issuer(ui_dir: Path) -> None:
    """The UI calls the issuer's token endpoint from the browser. A CSP, if one is added, must allow its origin."""
    _, headers, _ = get(ui_dir, "/ui/")
    policy = headers.get("content-security-policy")
    if policy is not None:
        connect = re.search(r"connect-src([^;]*)", policy)
        assert connect and "https://sso.example.test" in connect.group(1), policy
    index = (ROOT / "ui" / "src" / "index.html").read_text()
    assert "Content-Security-Policy" not in index or "sso.example.test" in index


def test_ac2_the_ui_keeps_tokens_out_of_local_storage() -> None:
    auth = (APP / "auth.ts").read_text()
    oidc = (APP / "oidc.ts").read_text()
    for text in (auth, oidc, (APP / "api.service.ts").read_text()):
        assert "localStorage" not in text
    assert "sessionStorage" not in oidc
    # sessionStorage holds only the sign-in in progress, under one key that is removed on return.
    assert "win.sessionStorage" in auth
    assert "setItem(PENDING_KEY" in auth and "removeItem(PENDING_KEY)" in auth
    assert len(re.findall(r"setItem\(", auth)) == 1


def test_ac1_pkce_uses_s256_and_webcrypto_without_a_new_npm_package() -> None:
    oidc = (APP / "oidc.ts").read_text()
    assert "code_challenge_method', 'S256'" in oidc
    assert "crypto.subtle.digest('SHA-256'" in oidc and "crypto.getRandomValues" in oidc
    package = json.loads((ROOT / "ui" / "package.json").read_text())
    names = [*package.get("dependencies", {}), *package.get("devDependencies", {})]
    assert not [n for n in names if re.search(r"oidc|oauth|keycloak|jwt|jose|auth0|msal", n, re.I)]


def test_ac4_the_bearer_token_is_added_in_the_api_service_only() -> None:
    """The interceptor lives where every API call goes (AC20 of web-ui: writes in one place)."""
    service = (APP / "api.service.ts").read_text()
    assert "client.interceptors.request.use" in service
    assert "Authorization" in service and "Bearer" in service
    for path in APP.glob("*.ts"):
        if path.name not in {"api.service.ts"} and not path.name.endswith(".spec.ts"):
            assert "interceptors" not in path.read_text(), path
