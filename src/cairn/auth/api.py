"""Public interface of sign-in (ADR 0007, ADR 0011): the dependency that authenticates requests, the caller's
identity, and the `/me` and `/config` endpoints.

Every data router of the app is included with `dependencies=[Depends(authenticate)]`; the router of `GET /me` with
`Depends(sign_in)`. The probes, `/config` and the web UI files are public. In `oidc` mode `sign_in` checks the
bearer token itself against the realm's keys (no call to Keycloak per request); `authenticate` also checks the
roles: reads need one of Cairn's `ROLES`, writes one of `WRITER_ROLES`. `GET /me` needs no role, so the web UI can
tell a signed-in user without a role that they have no access. In `open` mode nobody signs in, everyone may do
everything, and the caller declares a name (`X-Actor`). Other modules read the caller with `identity(request)`.
"""

import logging
import time
import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from opentelemetry import trace
from pydantic import BaseModel, Field

from cairn.auth import tokens
from cairn.auth.keys import HttpGet, KeySet, KeysUnavailable, urllib_get
from cairn.config import AuthMode, Settings
from cairn.telemetry import LOGGER_NAME

__all__ = [
    "AUTH_RESPONSES",
    "SIGN_IN_RESPONSES",
    "ROLES",
    "WRITER_ROLES",
    "Authenticator",
    "HttpGet",
    "READ_ONLY_POST",
    "LOGGED_READ_POST",
    "LOGGED_GET",
    "OWN_SETTINGS",
    "OWN_DASHBOARDS",
    "NOTES_BY_READERS",
    "OWN_NOTIFICATIONS",
    "OWN_NOTIFICATION_SETTINGS",
    "Identity",
    "authenticate",
    "is_read_only",
    "is_logged_get",
    "is_own_settings",
    "is_own_dashboard",
    "is_note_write",
    "is_own_notifications",
    "is_own_notification_settings",
    "keep_in_api_log",
    "kept_in_api_log",
    "api_log_references",
    "refer_in_api_log",
    "reads_only",
    "identity",
    "public_router",
    "router",
    "sign_in",
]

log = logging.getLogger(f"{LOGGER_NAME}.auth")

ROLES = frozenset({"product-owner", "operator", "risk-manager", "rssi", "it-manager", "admin", "importer"})
WRITER_ROLES = frozenset({"admin", "importer", "product-owner", "operator"})
LEEWAY_SECONDS = 30.0
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_READ_ONLY_KEY = "x-cairn-read-only"
READ_ONLY_POST: dict[str, object] = {_READ_ONLY_KEY: True}
"""The `openapi_extra` of a POST that only reads (a search sent as a body, ADR 0052): every role that reads may call
it, and the log of API calls leaves it out unless it is refused."""


_LOGGED_READ_KEY = "x-cairn-logged-read"
LOGGED_READ_POST: dict[str, object] = {_LOGGED_READ_KEY: True}
"""The `openapi_extra` of a POST that only reads but stays in the log of API calls (an export, design section 3.1):
every role that reads may call it, and the log keeps who called it and when."""


_LOGGED_GET_KEY = "x-cairn-logged-get"
LOGGED_GET: dict[str, object] = {_LOGGED_GET_KEY: True}
"""The `openapi_extra` of a GET that the log of API calls keeps (an export by URL, ADR 0055): who called it, when, and
its path parameters (which saved search), never the content."""

_OWN_SETTINGS_KEY = "x-cairn-own-settings"
OWN_SETTINGS: dict[str, object] = {_OWN_SETTINGS_KEY: True}
"""The `openapi_extra` of a write of the caller's own settings (a saved search, a star; ADR 0055): every role that
reads may call it, also the read-only roles. The database checks the owner and the rights of sharing; the log of API
calls keeps it as any write."""

_OWN_DASHBOARDS_KEY = "x-cairn-own-dashboard"
OWN_DASHBOARDS: dict[str, object] = {_OWN_DASHBOARDS_KEY: True}
"""The `openapi_extra` of a call of the dashboard editor (ADR 0059: create, change, delete, star, preview): every role
that reads may call it, also the read-only roles, as for `OWN_SETTINGS`. A mark of its own, so that each list of
routes that readers may write stays pinned by its own test. The database checks the owner and the rights of sharing;
the log of API calls keeps the call as any POST, PUT, PATCH or DELETE."""

_NOTES_KEY = "x-cairn-notes"
NOTES_BY_READERS: dict[str, object] = {_NOTES_KEY: True}
"""The `openapi_extra` of a write of a note on an item (ADR 0067: add a note, remove one's own note): every role that
reads may call it, also the read-only roles (the owner's answer to question 7 of the phase 7 design). The database
checks who may add a note to the item and who may remove it; the log of API calls keeps the call as any write. A mark
of its own, so that the list of routes that readers may write stays pinned by its own test."""

_OWN_NOTIFICATIONS_KEY = "x-cairn-own-notifications"
OWN_NOTIFICATIONS: dict[str, object] = {_OWN_NOTIFICATIONS_KEY: True}
"""The `openapi_extra` of a write of the caller's own notifications (ADR 0073: mark them read): every role that reads
may call it, also the read-only roles. The statement changes only the caller's own lines, and only `read_at`. A mark
of its own, so that the list of routes that readers may write stays pinned by its own test."""


_OWN_NOTIFICATION_SETTINGS_KEY = "x-cairn-own-notification-settings"
OWN_NOTIFICATION_SETTINGS: dict[str, object] = {_OWN_NOTIFICATION_SETTINGS_KEY: True}
"""The `openapi_extra` of a write of the caller's own email settings (ADR 0074: `PUT /me/notification-settings`):
every role that reads may call it, also the read-only roles. The statement writes only the row of the caller's own
person (the policy of `notify.person_setting` too). A mark of its own, so that the list of routes that readers may
write stays pinned by its own test."""


def _marked(route: object, key: str) -> bool:
    extra = getattr(route, "openapi_extra", None)
    return isinstance(extra, dict) and extra.get(key) is True


def is_logged_get(route: object) -> bool:
    """True for the route of a GET marked with `LOGGED_GET`."""
    return _marked(route, _LOGGED_GET_KEY)


_KEEP_KEY = "keep_in_api_log"


def keep_in_api_log(request: Request) -> None:
    """Ask the log of API calls to keep this call, whatever its method, also a GET that is not marked `LOGGED_GET` or
    a POST marked `READ_ONLY_POST`: every file export does (ADR 0054: the log keeps who exported what, and when). Its
    path parameters go to the log, never the content. Only server code calls this; the client cannot set it."""
    setattr(request.state, _KEEP_KEY, True)


def kept_in_api_log(state: object) -> bool:
    """True when the request (its ASGI `state`) asked the log of API calls to keep it."""
    return isinstance(state, dict) and state.get(_KEEP_KEY) is True


_REFERENCES_KEY = "api_log_references"


def refer_in_api_log(request: Request, **references: uuid.UUID) -> None:
    """Add ids to the path parameters that the log of API calls keeps for this call, for a route that has the id in
    its query string (which the log never keeps), such as a file download. Only ids (UUIDs), never a name nor any
    content. A path parameter of the route with the same name wins. Only server code calls this."""
    found = getattr(request.state, _REFERENCES_KEY, None)
    kept: dict[str, str] = found if isinstance(found, dict) else {}
    for name, value in references.items():
        if not isinstance(value, uuid.UUID):  # the type says it; this keeps a name or bytes out at run time too
            raise TypeError(f"only an id can go to the log of API calls, not {type(value).__name__}")
        kept[name] = str(value)
    setattr(request.state, _REFERENCES_KEY, kept)


def api_log_references(state: object) -> dict[str, str]:
    """The ids the handler added with `refer_in_api_log` (from the ASGI `state` of the request)."""
    found = state.get(_REFERENCES_KEY) if isinstance(state, dict) else None
    return dict(found) if isinstance(found, dict) else {}


def is_own_settings(route: object) -> bool:
    """True for the route of a write marked with `OWN_SETTINGS`."""
    return _marked(route, _OWN_SETTINGS_KEY)


def is_own_dashboard(route: object) -> bool:
    """True for the route of a call marked with `OWN_DASHBOARDS`."""
    return _marked(route, _OWN_DASHBOARDS_KEY)


def is_note_write(route: object) -> bool:
    """True for the route of a write marked with `NOTES_BY_READERS`."""
    return _marked(route, _NOTES_KEY)


def is_own_notifications(route: object) -> bool:
    """True for the route of a write marked with `OWN_NOTIFICATIONS`."""
    return _marked(route, _OWN_NOTIFICATIONS_KEY)


def is_own_notification_settings(route: object) -> bool:
    """True for the route of a write marked with `OWN_NOTIFICATION_SETTINGS`."""
    return _marked(route, _OWN_NOTIFICATION_SETTINGS_KEY)


def is_read_only(route: object) -> bool:
    """True for the route of a POST marked with `READ_ONLY_POST`."""
    extra = getattr(route, "openapi_extra", None)
    return isinstance(extra, dict) and extra.get(_READ_ONLY_KEY) is True


def reads_only(route: object) -> bool:
    """True for the route of a POST that only reads: marked with `READ_ONLY_POST` or `LOGGED_READ_POST`."""
    extra = getattr(route, "openapi_extra", None)
    return is_read_only(route) or (isinstance(extra, dict) and extra.get(_LOGGED_READ_KEY) is True)


SIGN_IN_RESPONSES: dict[int | str, dict[str, object]] = {
    401: {"description": "No bearer token, or the token is not valid (sign-in on)"},
    503: {"description": "The signing keys of the sign-in service cannot be read (sign-in on)"},
}
AUTH_RESPONSES: dict[int | str, dict[str, object]] = {
    **SIGN_IN_RESPONSES,
    403: {"description": "The token has no role that allows this (sign-in on)"},
}


@dataclass(frozen=True)
class Identity:
    """Who calls. In `open` mode nobody is signed in: every field but `mode` is empty."""

    mode: AuthMode
    subject: str | None = None
    username: str | None = None
    name: str | None = None
    client_id: str | None = None
    machine: bool = False
    roles: frozenset[str] = frozenset()

    @property
    def signed_in(self) -> bool:
        return self.subject is not None

    @property
    def actor(self) -> str | None:
        """The name stored in change sets: preferred username, else the client id of a machine, else the subject.

        A person's token without a username gets the subject, never `azp`: that is the web UI's client id, the
        same for every user.
        """
        return self.username or (self.client_id if self.machine else None) or self.subject


OPEN = Identity(mode="open")


def _text(claims: dict[str, object], name: str) -> str | None:
    value = claims.get(name)
    return value if isinstance(value, str) and value else None


def _roles(holder: object) -> set[str]:
    roles = holder.get("roles") if isinstance(holder, dict) else None
    return {r for r in roles if isinstance(r, str)} if isinstance(roles, list) else set()


def is_machine(claims: dict[str, object]) -> bool:
    """A client-credentials token: Keycloak adds `client_id`, and names the user `service-account-<client>`."""
    username = _text(claims, "preferred_username") or ""
    return "client_id" in claims or username.startswith("service-account-")


def roles_of(claims: dict[str, object], clients: set[str]) -> frozenset[str]:
    """Cairn's roles in a Keycloak token: realm roles and the client roles of Cairn's own clients, known ones only."""
    found = _roles(claims.get("realm_access"))
    resource_access = claims.get("resource_access")
    if isinstance(resource_access, dict):
        for client in clients:
            found |= _roles(resource_access.get(client))
    return frozenset(found & ROLES)


class Authenticator:
    """Checks bearer tokens of one issuer and audience, with the realm's keys kept in memory."""

    def __init__(self, settings: Settings, http_get: HttpGet = urllib_get) -> None:
        if settings.oidc_issuer is None or settings.oidc_audience is None:
            raise ValueError("an issuer and an audience are needed")
        self.issuer = settings.oidc_issuer
        self.audience = settings.oidc_audience
        self._clients = {c for c in (settings.oidc_audience, settings.oidc_client_id) if c}
        self.keys = KeySet(settings.oidc_issuer, http_get)

    async def identify(self, token: str) -> Identity:
        """The identity in a valid token. Raises `TokenError` (401) or `KeysUnavailable` (503)."""
        signed = tokens.parse(token)
        signed.verify(await self.keys.key(signed.kid))
        claims = signed.claims
        tokens.check_claims(claims, issuer=self.issuer, audience=self.audience, now=time.time(), leeway=LEEWAY_SECONDS)
        return Identity(
            mode="oidc",
            subject=_text(claims, "sub"),
            username=_text(claims, "preferred_username"),
            name=_text(claims, "name"),
            client_id=_text(claims, "azp") or _text(claims, "client_id"),
            machine=is_machine(claims),
            roles=roles_of(claims, self._clients),
        )


_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="bearer",
    bearerFormat="JWT",
    description="An access token of the Keycloak realm (`GET /config` gives the issuer). Needed when sign-in is on.",
)


def _refuse(code: int, error: str, description: str) -> HTTPException:
    challenge = f'Bearer realm="cairn", error="{error}", error_description="{description}"'
    return HTTPException(code, description, headers={"WWW-Authenticate": challenge})


async def sign_in(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> Identity:
    """Authenticates a request, with no role needed. Never logs the token. Data routes use `authenticate`."""
    settings: Settings = request.app.state.settings
    if settings.auth_mode == "open":
        request.state.identity = OPEN
        return OPEN
    if credentials is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "sign-in required", headers={"WWW-Authenticate": 'Bearer realm="cairn"'}
        )
    authenticator: Authenticator = request.app.state.authenticator
    try:
        who = await authenticator.identify(credentials.credentials)
    except tokens.TokenError as exc:
        log.info("token refused", extra={"auth_reason": str(exc)})
        raise _refuse(status.HTTP_401_UNAUTHORIZED, "invalid_token", str(exc)) from None
    except KeysUnavailable:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the sign-in service cannot be reached") from None
    # The subject only: names and emails are personal data and stay out of telemetry.
    trace.get_current_span().set_attribute("enduser.id", who.subject or "")
    request.state.identity = who
    return who


async def authenticate(request: Request, who: Annotated[Identity, Depends(sign_in)]) -> Identity:
    """The one dependency of every data route: authenticates, then checks the roles (ADR 0007)."""
    if who.mode == "open":
        return who
    if not who.roles:
        raise _refuse(status.HTTP_403_FORBIDDEN, "insufficient_scope", "you have no role in Cairn")
    route = request.scope.get("route")
    readers_too = (
        request.method in _READ_METHODS
        or reads_only(route)
        or is_own_settings(route)
        or is_own_dashboard(route)
        or is_note_write(route)
        or is_own_notifications(route)
        or is_own_notification_settings(route)
    )
    if not readers_too and not who.roles & WRITER_ROLES:
        raise _refuse(status.HTTP_403_FORBIDDEN, "insufficient_scope", "your roles do not allow changes")
    return who


def identity(request: Request) -> Identity:
    """The caller of a request that went through `authenticate`."""
    who = getattr(request.state, "identity", None)
    if not isinstance(who, Identity):
        raise RuntimeError("the request was not authenticated: include its router with Depends(authenticate)")
    return who


class Me(BaseModel):
    """The caller, as the token says."""

    auth_mode: AuthMode = Field(description="`oidc`: signed in with a token; `open`: sign-in is off")
    subject: str | None = Field(description="Stable id of the user or machine in Keycloak; null when sign-in is off")
    preferred_username: str | None
    name: str | None
    roles: list[str] = Field(description="Cairn's roles of the caller, sorted; empty when sign-in is off")


class ClientConfig(BaseModel):
    """What the web UI needs to sign in. Public: the UI reads it before anyone signs in."""

    auth_mode: AuthMode
    issuer: str | None = Field(description="URL of the OIDC issuer (Keycloak realm); null when sign-in is off")
    client_id: str | None = Field(description="OIDC client of the web UI; null when sign-in is off")


router = APIRouter(tags=["auth"])
public_router = APIRouter(tags=["auth"])


@router.get("/me", operation_id="me")
async def me(who: Annotated[Identity, Depends(sign_in)]) -> Me:
    """Who the caller is and their roles. Needs no role: `roles` is empty for a user without access."""
    return Me(
        auth_mode=who.mode,
        subject=who.subject,
        preferred_username=who.username,
        name=who.name,
        roles=sorted(who.roles),
    )


@public_router.get("/config", operation_id="client_config")
async def client_config(request: Request) -> ClientConfig:
    """The sign-in settings for the web UI. Needs no token."""
    settings: Settings = request.app.state.settings
    if settings.auth_mode == "open":
        return ClientConfig(auth_mode="open", issuer=None, client_id=None)
    return ClientConfig(auth_mode="oidc", issuer=settings.oidc_issuer, client_id=settings.ui_client_id)
