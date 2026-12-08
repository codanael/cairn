"""The signing keys of the OIDC realm (JWKS), read through the issuer's discovery document and kept in memory.

Keys are fetched on the first token, then again when a token names an unknown key id (Keycloak rotated its key) or
when the cache is older than `max_age`. Fetches are rate limited (`min_interval`), so tokens with made-up key ids
cannot make Cairn call Keycloak on every request. When a fetch fails, the keys already known stay in use.
"""

import asyncio
import json
import logging
import time
import urllib.error
import urllib.request
from collections.abc import Awaitable, Callable
from http.client import HTTPException
from urllib.parse import urlsplit

from cairn.auth.tokens import ALGORITHMS, RsaKey, TokenError
from cairn.config import ConfigError, check_issuer_url
from cairn.telemetry import LOGGER_NAME

log = logging.getLogger(f"{LOGGER_NAME}.auth")

HttpGet = Callable[[str], Awaitable[bytes]]
MAX_DOCUMENT_BYTES = 1024 * 1024
FETCH_TIMEOUT_SECONDS = 5.0


class KeysUnavailable(Exception):
    """No signing key could be read from the issuer, and none is known yet."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None  # a redirect is an error: the discovery and key URLs are fixed


_OPENER = urllib.request.build_opener(_NoRedirect)


def _get(url: str) -> bytes:
    if urlsplit(url).scheme not in {"https", "http"}:
        raise ValueError("only https (or http on this machine) is allowed")
    # The URL is the configured issuer, or a jwks_uri checked by `check_issuer_url`: https, or http on loopback.
    request = urllib.request.Request(url, headers={"Accept": "application/json"})  # noqa: S310
    with _OPENER.open(request, timeout=FETCH_TIMEOUT_SECONDS) as reply:
        body: bytes = reply.read(MAX_DOCUMENT_BYTES + 1)
    if len(body) > MAX_DOCUMENT_BYTES:
        raise ValueError("document too large")
    return body


async def urllib_get(url: str) -> bytes:
    """GET `url` with the standard library, in a thread. The CA bundle comes from `SSL_CERT_FILE` if set."""
    return await asyncio.to_thread(_get, url)


def _json(raw: bytes) -> dict[str, object]:
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError("expected a JSON object")
    return doc


def _origin(url: str) -> tuple[str, str, int | None]:
    """Scheme, host and port of a URL, the port made explicit, so `https://h` and `https://h:443` are equal."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    port = parts.port or {"https": 443, "http": 80}.get(scheme)
    return scheme, (parts.hostname or "").lower(), port


def parse_jwks(doc: dict[str, object]) -> dict[str, RsaKey]:
    """The usable signing keys of a JWKS by key id: RSA, for signatures, RS256, 2048 bits or more."""
    keys: dict[str, RsaKey] = {}
    entries = doc.get("keys")
    if not isinstance(entries, list):
        raise ValueError("the JWKS has no `keys` list")
    for jwk in entries:
        if not isinstance(jwk, dict):
            continue
        kid = jwk.get("kid")
        if not isinstance(kid, str) or jwk.get("use", "sig") != "sig" or jwk.get("alg", "RS256") not in ALGORITHMS:
            continue
        try:
            keys[kid] = RsaKey.from_jwk(jwk)
        except ValueError as exc:
            log.warning("signing key skipped", extra={"auth_kid": kid, "reason": str(exc)})
    return keys


class KeySet:
    """The realm's signing keys, cached, refreshed on an unknown key id at most once per `min_interval` seconds."""

    def __init__(
        self,
        issuer: str,
        http_get: HttpGet = urllib_get,
        *,
        min_interval: float = 30.0,
        max_age: float = 3600.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.issuer = issuer
        self._get = http_get
        self._min_interval = min_interval
        self._max_age = max_age
        self.clock = clock  # public so tests can move time
        self._keys: dict[str, RsaKey] | None = None
        self._fetched_at = 0.0
        self._attempted_at: float | None = None
        self._lock = asyncio.Lock()

    def _fresh(self, now: float) -> bool:
        return self._keys is not None and now - self._fetched_at < self._max_age

    async def key(self, kid: str) -> RsaKey:
        """The key with this id. Raises `TokenError` for an unknown key, `KeysUnavailable` when none is known."""
        if self._fresh(self.clock()) and self._keys is not None and kid in self._keys:
            return self._keys[kid]
        async with self._lock:  # one fetch at a time; the others wait and use its result
            now = self.clock()
            known = self._keys is not None and kid in self._keys
            if not (known and self._fresh(now)) and (
                self._attempted_at is None or now - self._attempted_at >= self._min_interval
            ):
                await self._refresh(now)
            if self._keys is None:
                raise KeysUnavailable("no signing key could be read from the issuer")
            found = self._keys.get(kid)
        if found is None:
            raise TokenError("unknown signing key")
        return found

    async def _refresh(self, now: float) -> None:
        self._attempted_at = now
        try:
            keys = await self._fetch()
        except (OSError, ValueError, ConfigError, HTTPException, urllib.error.URLError) as exc:
            # Only the kind of error: messages may hold URLs, which are configuration, not secrets, but stay short.
            log.warning("cannot read the signing keys of the issuer", extra={"error_type": type(exc).__name__})
            return
        self._keys, self._fetched_at = keys, now
        log.info("signing keys read", extra={"auth_key_count": len(keys)})

    async def _fetch(self) -> dict[str, RsaKey]:
        discovery = _json(await self._get(self.issuer.rstrip("/") + "/.well-known/openid-configuration"))
        if discovery.get("issuer") != self.issuer:
            raise ValueError("the discovery document names another issuer")
        jwks_uri = discovery.get("jwks_uri")
        if not isinstance(jwks_uri, str) or not urlsplit(jwks_uri).hostname:
            raise ValueError("the discovery document has no jwks_uri")
        check_issuer_url(jwks_uri)  # https, or http on this machine only
        if _origin(jwks_uri) != _origin(self.issuer):
            raise ValueError("the jwks_uri is not on the issuer's scheme, host and port")
        keys = parse_jwks(_json(await self._get(jwks_uri)))
        if not keys:
            raise ValueError("the JWKS has no usable signing key")
        return keys
