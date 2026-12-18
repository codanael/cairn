"""Email settings and the channels of the notify module (roadmap 7.3, phase 7 step 8, migration 0086, ADR 0074).

- `GET /me/notification-settings`, `PUT /me/notification-settings`: the email settings of the caller's own person
  (mentions, my items, alerts, the language of the mails), and whether email is set up and Cairn has an address for
  them (never the address). Every role may call them, the read-only roles too (the mark
  `x-cairn-own-notification-settings`): a person reads and writes only their own row. A caller with no person (sign-in
  off, a machine, a sign-in with no person in Cairn) reads the defaults and cannot save (409).
- `GET /notification-channels`: for administrators, what the deployer set up: is email set (server, port, TLS, the
  sender), and which hosts and ports webhooks may call. Never a secret, never whether a secret is set.
- `POST /notification-channels/email/test`: for administrators, queue a test mail to their own person; the job worker
  sends it within about a minute, like the others.

Each call is at most one statement, as the caller. The channel status is read from the settings of the process (the
API and the worker read the same variables); it needs no statement.
"""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from cairn.auth.api import OWN_NOTIFICATION_SETTINGS
from cairn.cmdb.api import Actor, Origin, Reason, Ticket, change_of, session
from cairn.config import Settings, SmtpTls
from cairn.notify import store
from cairn.notify.webhooks import admin_only

__all__ = ["router"]

router = APIRouter(tags=["notify"])

MailLanguage = Literal["en", "fr"]
Responses = dict[int | str, dict[str, object]]
_ADMIN: Responses = {403: {"description": "Only an administrator reads the channels and sends a test mail"}}
_SAVE: Responses = {409: {"description": "Your sign-in is not linked to a person in Cairn: there is nothing to save"}}
_TEST: Responses = {
    **_ADMIN,
    409: {
        "description": "Email is not set up, your sign-in is not linked to a person in Cairn, or Cairn has no email "
        "address for you"
    },
}


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


class NotificationSettingsIn(BaseModel):
    """Your email settings, all of them (PUT replaces them)."""

    model_config = ConfigDict(extra="forbid")
    email_mentions: bool = Field(description="A mail when someone mentions you in a note")
    email_my_items: bool = Field(
        description="A mail when an item you are a contact of is retired, deleted or moved (the trigger my-items)"
    )
    email_alerts: bool = Field(
        description="A mail for the other notifications: the triggers that tell you, alerts before a date"
    )
    language: MailLanguage = Field(description="The language of the mails: en (English) or fr (French)")


class NotificationSettings(BaseModel):
    person: bool = Field(description="Your sign-in is linked to a person in Cairn: only a person gets notifications")
    address: bool = Field(description="Cairn has an email address for you (the address is not given here)")
    email_set_up: bool = Field(description="The deployer set up a mail server: without it no mail goes out")
    email_mentions: bool
    email_my_items: bool
    email_alerts: bool
    language: MailLanguage


class EmailChannel(BaseModel):
    set_up: bool = Field(description="A mail server is set (CAIRN_SMTP_HOST): without it no mail is queued")
    host: str | None
    port: int | None
    tls: SmtpTls | None = Field(description="starttls, tls, or none (only for a server on the same machine)")
    sender: str | None = Field(description="The sender address of the mails (CAIRN_SMTP_FROM)")
    sign_in: bool = Field(description="Cairn signs in to the server with a user name (CAIRN_SMTP_USER)")


class WebhookChannel(BaseModel):
    on: bool = Field(description="The deployer allowed at least one host (CAIRN_WEBHOOK_ALLOWED_HOSTS)")
    allowed_hosts: list[str] = Field(description="Host names, suffixes (.corp.example) and networks (CIDR)")
    allowed_ports: list[int]


class NotificationChannels(BaseModel):
    email: EmailChannel
    webhooks: WebhookChannel
    public_url: str | None = Field(description="The address of Cairn for the links of mails and webhook calls")


class TestEmail(BaseModel):
    id: int = Field(description="The delivery of the test mail")
    state: Literal["queued", "sent", "failed"]
    created_at: datetime


@router.get("/me/notification-settings", operation_id="get_notification_settings")
async def get_notification_settings(request: Request) -> NotificationSettings:
    """Your email settings, and whether email is set up and Cairn has an address for you."""
    async with session(request) as s:
        row = await s.fetch("my notification settings", store.MY_SETTINGS)
    values = dict(row) if isinstance(row, dict) else {}
    return NotificationSettings.model_validate(values | {"email_set_up": _settings(request).email_on})


@router.put(
    "/me/notification-settings",
    operation_id="set_notification_settings",
    responses=_SAVE,
    openapi_extra=OWN_NOTIFICATION_SETTINGS,
)
async def set_notification_settings(body: NotificationSettingsIn, request: Request) -> NotificationSettings:
    """Save your email settings. Only your own settings change."""
    params = {
        "mentions": body.email_mentions,
        "my_items": body.email_my_items,
        "alerts": body.email_alerts,
        "language": body.language,
    }
    async with session(request) as s:
        row = await s.fetch("save my notification settings", store.SAVE_MY_SETTINGS, params)
    if not isinstance(row, dict):
        raise HTTPException(status.HTTP_409_CONFLICT, "your sign-in is not linked to a person in Cairn")
    return NotificationSettings.model_validate(dict(row) | {"email_set_up": _settings(request).email_on})


@router.get("/notification-channels", operation_id="notification_channels", responses=_ADMIN)
async def notification_channels(request: Request) -> NotificationChannels:
    """What the deployer set up for notifications: the mail server and the hosts webhooks may call. No secret.
    Administrators only."""
    admin_only(request, "only an administrator reads the channels of notifications")
    c = _settings(request)
    on = c.email_on
    return NotificationChannels(
        email=EmailChannel(
            set_up=on,
            host=c.smtp_host,
            port=c.smtp_port if on else None,
            tls=c.smtp_tls if on else None,
            sender=c.smtp_from if on else None,
            sign_in=on and c.smtp_user is not None,
        ),
        webhooks=WebhookChannel(
            on=c.outbound_guard.on,
            allowed_hosts=list(c.webhook_allowed_hosts),
            allowed_ports=sorted(c.webhook_allowed_ports),
        ),
        public_url=c.public_url,
    )


@router.post("/notification-channels/email/test", operation_id="test_email", status_code=202, responses=_TEST)
async def test_email(
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> TestEmail:
    """Queue a test mail to yourself: the job worker sends it within about a minute, in the language of your
    settings. Administrators only."""
    admin_only(request, "only an administrator sends a test mail")
    if not _settings(request).email_on:
        raise HTTPException(status.HTTP_409_CONFLICT, "email is not set up: the deployer sets the mail server")
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("queue test email", store.QUEUE_TEST_EMAIL)
    found = dict(row) if isinstance(row, dict) else {}
    if found.get("no_person") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "your sign-in is not linked to a person in Cairn")
    if found.get("no_address") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "Cairn has no email address for you: add one to your person")
    return TestEmail.model_validate(found)
