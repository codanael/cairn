"""Webhooks and triggers of the notify module (roadmap 7.2, phase 7 step 5, migration 0083, ADR 0071).

Administrators only (with sign-in off, every caller): a webhook sends data out of Cairn.

- `GET /webhooks`, `POST /webhooks`; `GET`, `PATCH`, `DELETE /webhooks/{code}`. A new webhook may bring its first
  trigger (event types and organization) in the same call. The address is checked against the allow list of the
  deployer (`cairn.net`) before it is saved: 422 with a plain message. The secret is named, never given.
- `POST /webhooks/{code}/test`: queue a test call (one event `test.ping`); the job worker sends it.
- `GET /webhooks/{code}/deliveries?state=&limit=&offset=` and `POST /webhooks/{code}/deliveries/retry?id=`: the
  deliveries, newest first, and queue again one that failed.
- `GET /triggers`, `POST /triggers`; `GET`, `PATCH`, `DELETE /triggers/{code}`: when events of these types, from these
  origins, happen in this organization (with its subtree; none: every organization) to an item of this class (with its
  subclasses) that fits this condition (a `where` of the filter engine), call this webhook (phase 7 step 6, migration
  0084, ADR 0072). A trigger whose class or condition no longer fits the model is `needs_fix` and skipped. Since phase
  7 step 7 (migration 0085, ADR 0073) a trigger may notify people in Cairn instead (the action `notify` with its
  recipients: people, teams, contact roles of the item), and `lifecycle_to` keeps only the lifecycle changes to some
  states.

Every call is one statement, as the caller; the policies of the tables allow administrators only. Only the job worker
sends (`cairn.notify.send`). No answer holds a secret; an answer never holds the body of a call.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from cairn import net
from cairn.auth.api import identity
from cairn.cmdb.api import Actor, Condition, Origin, Reason, Ticket, change_of, json_param, session, texts_ok
from cairn.config import Settings
from cairn.notify import store
from cairn.notify.events import EventType
from cairn.secrets import secret_name_ok

__all__ = ["admin_only", "router"]

router = APIRouter(tags=["notify"])

_PLAIN = r"^[^\u0000-\u001f\u007f-\u009f\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]*$"
_CODE = r"^[a-z][a-z0-9-]{0,39}$"
_CLASS = r"^[a-z][a-z0-9_]{0,62}$"
_SECRET = r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}$"  # noqa: S105 (the form of a name)
_SIGNING_HINT = (
    "The name of the secret that signs the calls, as the deployer mounted it (CAIRN_SECRET_<NAME> or a file in "
    "CAIRN_SECRETS_DIR). Its value is whsec_ and the base64 of 24 to 64 random bytes (Standard Webhooks)"
)
_URL_TEXT = (
    "The https address that gets the events. Its host must be in the allow list of the deployer "
    "(CAIRN_WEBHOOK_ALLOWED_HOSTS); ports 443 and 8443 unless the deployer allows others"
)
Responses = dict[int | str, dict[str, object]]
_ADMIN: Responses = {403: {"description": "Only an administrator manages webhooks and triggers"}}
_ONE_WEBHOOK: Responses = {**_ADMIN, 404: {"description": "No such webhook"}}
_BAD_WEBHOOK: Responses = {
    422: {
        "description": "A code, a name, an address or a secret name that is not valid, or an address that the "
        "allow list of the deployer refuses (the message says why)"
    },
}
_ADD_WEBHOOK: Responses = {
    **_ADMIN,
    **_BAD_WEBHOOK,
    409: {"description": "A webhook or a trigger with this code exists already"},
}
_UPDATE_WEBHOOK: Responses = {
    **_ONE_WEBHOOK,
    **_BAD_WEBHOOK,
    409: {"description": "The webhook changed since `row_version`: read it again"},
}
_TEST_WEBHOOK: Responses = {**_ONE_WEBHOOK, 409: {"description": "The webhook is turned off: turn it on first"}}
_RETRY: Responses = {
    **_ADMIN,
    404: {"description": "No such webhook, or no such delivery of it"},
    409: {"description": "The delivery has not failed"},
}
_ONE_TRIGGER: Responses = {**_ADMIN, 404: {"description": "No such trigger"}}
_BAD_TRIGGER: Responses = {
    422: {
        "description": "A code, a name, event types or origins that are not valid, an unknown organization, class or "
        "webhook, or a condition that does not fit the model (the message names its place)"
    },
}
_ADD_TRIGGER: Responses = {**_ADMIN, **_BAD_TRIGGER, 409: {"description": "A trigger with this code exists already"}}
_UPDATE_TRIGGER: Responses = {
    **_ONE_TRIGGER,
    **_BAD_TRIGGER,
    409: {"description": "The trigger changed since `row_version`: read it again"},
}

DeliveryState = Literal["queued", "sent", "failed"]
TriggerOrigin = Literal["ui", "api", "csv", "sync", "job"]
DEFAULT_ORIGINS: list[TriggerOrigin] = ["api", "csv", "job", "ui"]
_ORIGINS_TEXT = (
    "The origins of the change it listens to: ui, api, csv, sync (a connector run) or job. Default: every origin but "
    "sync, so that a first sync does not send every item"
)
_CLASS_TEXT = "Only items of this class and of its subclasses (the code of a class); null: every class"
_CONDITION_TEXT = (
    "Only events whose item fits this condition now (a `where` of the filter engine, as the search builds it); null: "
    "every item. Not tested for ci.deleted: a deleted item has no values"
)


def admin_only(request: Request, message: str = "only an administrator manages webhooks and triggers") -> None:
    """Refuse a caller who is not an administrator (403 with `message`), before any lookup; with sign-in off everyone
    may (as the database: notify.may_manage)."""
    who = identity(request)
    if who.mode != "open" and "admin" not in who.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, message)


def _found(row: object | None, what: str) -> object:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")
    return row


def _texts(value: str | None) -> str | None:
    if value is not None and not texts_ok(value):
        raise ValueError("a text holds a NUL character or a broken Unicode character")
    return value


def _texts_of(values: object) -> None:
    """A condition is checked after the model: 422 for a NUL or a broken character, without repeating the input."""
    if not texts_ok(values):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a text holds a NUL or a broken Unicode character")


def _secret(value: str | None) -> str | None:
    if value is not None and not secret_name_ok(value):
        raise ValueError("the name of a secret holds 1 to 200 letters, digits, _, . or -, and starts with neither")
    return value


def _guard(request: Request) -> net.Guard:
    settings: Settings = request.app.state.settings
    return settings.outbound_guard


def _check_url(request: Request, url: str) -> None:
    """The check of cairn.net on save, without the network: 422 with its plain message."""
    try:
        _guard(request).check_url(url)
    except net.Refused as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None


# --- Models ----------------------------------------------------------------------------------------------------------


class TriggerOrganization(BaseModel):
    id: uuid.UUID
    name: str | None = Field(description="Null when the organization no longer exists")


TriggerAction = Literal["webhook", "notify"]
_ACTION_TEXT = "What it does: call a webhook, or notify people in Cairn (the bell)"
_LIFECYCLE_TEXT = (
    "For ci.lifecycle_changed: only the changes to these lifecycle states (codes, for example retired); null: every "
    "change. Needs the event type ci.lifecycle_changed"
)
_UUID = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
_ROLE = r"^[a-z][a-z0-9_]{0,62}$"
_STATE = r"^[a-z][a-z0-9_]{0,62}$"


class RecipientsIn(BaseModel):
    """Who a trigger with the action `notify` tells: people, the members of teams, and the contacts of the item with
    these roles. Only people who may read the organization of the event get a line."""

    model_config = ConfigDict(extra="forbid")
    people: list[uuid.UUID] = Field(default_factory=list, max_length=50, description="Ids of people")
    teams: list[uuid.UUID] = Field(default_factory=list, max_length=50, description="Ids of teams: their members")
    contact_roles: list[Annotated[str, Field(pattern=_ROLE)]] = Field(
        default_factory=list, max_length=50, description="Codes of contact roles: those contacts of the item"
    )

    @model_validator(mode="after")
    def someone(self) -> RecipientsIn:
        if not (self.people or self.teams or self.contact_roles):
            raise ValueError("choose at least one person, team or contact role")
        return self

    def document(self) -> dict[str, object]:
        return {
            "people": [str(x) for x in self.people],
            "teams": [str(x) for x in self.teams],
            "contact_roles": list(self.contact_roles),
        }


class RecipientParty(BaseModel):
    id: uuid.UUID
    name: str


class RecipientRole(BaseModel):
    code: str
    label: str


class Recipients(BaseModel):
    people: list[RecipientParty] = Field(description="By name; a person who is gone is left out")
    teams: list[RecipientParty] = Field(description="By name: their members are told")
    contact_roles: list[RecipientRole] = Field(description="The contacts of the item with these roles are told")


class NotifyTrigger(BaseModel):
    code: str
    name: str
    description: str | None
    event_types: list[EventType] = Field(description="The types of events it listens to")
    organization: TriggerOrganization | None = Field(
        description="The events of this organization and of the organizations under it; null: every organization"
    )
    origins: list[TriggerOrigin] = Field(description=_ORIGINS_TEXT)
    class_code: str | None = Field(description=_CLASS_TEXT)
    class_label: str | None = Field(description="The label of the class; null when there is none or it is gone")
    condition: dict[str, JsonValue] | None = Field(description=_CONDITION_TEXT)
    state: Literal["ok", "needs_fix"] = Field(
        description="needs_fix: its class or condition no longer fits the model (see `problem`); it is skipped"
    )
    problem: str | None = Field(description="Why it needs a fix, in words")
    lifecycle_to: list[str] | None = Field(default=None, description=_LIFECYCLE_TEXT)
    action: TriggerAction = Field(description=_ACTION_TEXT)
    webhook: str | None = Field(description="The code of the webhook it calls; null for the action notify")
    recipients: Recipients | None = Field(
        default=None, description="Who it tells, for the action notify; null otherwise"
    )
    enabled: bool
    created_by: str
    created_at: datetime
    updated_by: str
    updated_at: datetime
    row_version: int


class NotifyTriggerList(BaseModel):
    items: list[NotifyTrigger] = Field(description="By name")


class DeliveryCounts(BaseModel):
    queued: int = Field(description="Waiting to be sent, or to be sent again")
    sent: int
    failed: int = Field(description="Failed after every attempt, or refused for good (410)")
    last_sent_at: datetime | None


class Webhook(BaseModel):
    code: str
    name: str
    url: str = Field(description="The address; may hold a token, so it is shown to administrators only")
    secret_name: str
    previous_secret_name: str | None = Field(description="While set, every call is signed with both secrets")
    enabled: bool
    failing_since: datetime | None = Field(description="Every call failed since then; null when the last one worked")
    disabled_at: datetime | None
    disabled_reason: Literal["gone", "failing"] | None = Field(
        description="Why Cairn turned it off: `gone` (the receiver answered 410) or `failing` (3 days of failures)"
    )
    created_by: str
    created_at: datetime
    updated_by: str
    updated_at: datetime
    row_version: int
    triggers: list[NotifyTrigger] = Field(description="The triggers that call it")
    deliveries: DeliveryCounts


class WebhookList(BaseModel):
    on: bool = Field(description="False when the deployer allowed no host: no call goes out (CAIRN_WEBHOOK_*)")
    items: list[Webhook] = Field(description="By name")


class FirstTrigger(BaseModel):
    """The trigger of a new webhook, made with it, with the same code and name."""

    model_config = ConfigDict(extra="forbid")
    event_types: list[EventType] = Field(min_length=1, max_length=20)
    organization_id: uuid.UUID | None = Field(
        default=None, description="Only the events of this organization and those under it; null: every one"
    )


class WebhookIn(BaseModel):
    """A webhook to add."""

    model_config = ConfigDict(extra="forbid")
    code: str = Field(pattern=_CODE, description="1 to 40 small letters, digits or -, starting with a letter")
    name: str = Field(min_length=1, max_length=200, pattern=_PLAIN)
    url: str = Field(min_length=9, max_length=2000, description=_URL_TEXT)
    secret_name: str = Field(pattern=_SECRET, description=_SIGNING_HINT)
    previous_secret_name: str | None = Field(default=None, pattern=_SECRET)
    enabled: bool = True
    trigger: FirstTrigger | None = Field(default=None, description="Its first trigger, made in the same call")

    _check_texts = field_validator("name", "url")(_texts)
    _check_secrets = field_validator("secret_name", "previous_secret_name")(_secret)


class WebhookPatch(BaseModel):
    """The fields to change; the others stay. `previous_secret_name: null` stops signing with the previous secret.
    `enabled: true` turns on a webhook that Cairn turned off. `row_version` refuses the change when it changed since."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200, pattern=_PLAIN)
    url: str | None = Field(default=None, min_length=9, max_length=2000, description=_URL_TEXT)
    secret_name: str | None = Field(default=None, pattern=_SECRET, description=_SIGNING_HINT)
    previous_secret_name: str | None = Field(default=None, pattern=_SECRET)
    enabled: bool | None = None
    row_version: int | None = Field(default=None, ge=1)

    _check_texts = field_validator("name", "url")(_texts)
    _check_secrets = field_validator("secret_name", "previous_secret_name")(_secret)

    @model_validator(mode="after")
    def not_null(self) -> WebhookPatch:
        fields = ("name", "url", "secret_name", "previous_secret_name", "enabled")
        for name in fields:
            if name != "previous_secret_name" and name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        if not any(name in self.model_fields_set for name in fields):
            raise ValueError("give a field to change")
        return self

    def changes(self) -> dict[str, object]:
        found: dict[str, object] = {}
        for name in ("name", "url", "secret_name", "previous_secret_name", "enabled"):
            if name in self.model_fields_set:
                value = getattr(self, name)
                found[name] = value.strip() if isinstance(value, str) else value
        return found


class Delivery(BaseModel):
    id: int = Field(description="Also the header webhook-id of its calls, the same at every attempt")
    state: DeliveryState
    test: bool = Field(description="A test call (one event test.ping)")
    trigger: str | None = Field(description="The code of the trigger that made it; null for a test call")
    organization: TriggerOrganization | None = Field(description="The organization of its events")
    events: int = Field(description="How many events it carries (at most 100)")
    event_ids: list[int]
    attempts: int
    next_attempt_at: datetime | None = Field(description="When it is sent (again), while queued")
    last_status: int | None = Field(description="The HTTP status of the last answer; null when none came")
    last_error: str | None = Field(
        description="A short code of the last failure: status, redirect, gone, timeout, connect, tls, dns, "
        "database_dns, io, refused_host, refused_address, secret_missing or secret_bad. Never an answer"
    )
    created_by: str
    created_at: datetime
    updated_at: datetime
    sent_at: datetime | None


class DeliveryPage(BaseModel):
    limit: int
    offset: int
    more: bool = Field(description="An older page exists")
    items: list[Delivery] = Field(description="Newest first")


class TriggerIn(BaseModel):
    """A trigger to add: when events of these types happen in this organization (and those under it), call this
    webhook."""

    model_config = ConfigDict(extra="forbid")
    code: str = Field(pattern=_CODE, description="1 to 40 small letters, digits or -, starting with a letter")
    name: str = Field(min_length=1, max_length=200, pattern=_PLAIN)
    description: str | None = Field(default=None, max_length=2000)
    event_types: list[EventType] = Field(min_length=1, max_length=20)
    origins: list[TriggerOrigin] = Field(default=DEFAULT_ORIGINS, min_length=1, max_length=5, description=_ORIGINS_TEXT)
    organization_id: uuid.UUID | None = Field(default=None, description="Null: every organization")
    class_code: str | None = Field(default=None, pattern=_CLASS, description=_CLASS_TEXT)
    condition: Condition | None = Field(default=None, description=_CONDITION_TEXT)
    lifecycle_to: list[Annotated[str, Field(pattern=_STATE)]] | None = Field(
        default=None, min_length=1, max_length=20, description=_LIFECYCLE_TEXT
    )
    action: TriggerAction = Field(default="webhook", description=_ACTION_TEXT)
    webhook: str | None = Field(default=None, pattern=_CODE, description="The code of the webhook to call (webhook)")
    recipients: RecipientsIn | None = Field(default=None, description="Who it tells (notify)")
    enabled: bool = True

    _check_texts = field_validator("name", "description")(_texts)

    @model_validator(mode="after")
    def fits_the_action(self) -> TriggerIn:
        if self.action == "webhook" and (self.webhook is None or self.recipients is not None):
            raise ValueError("a trigger that calls a webhook needs `webhook` and no `recipients`")
        if self.action == "notify" and (self.recipients is None or self.webhook is not None):
            raise ValueError("a trigger that notifies people needs `recipients` and no `webhook`")
        return self


_PATCH_FIELDS = (
    "name",
    "description",
    "event_types",
    "origins",
    "organization_id",
    "class_code",
    "condition",
    "lifecycle_to",
    "action",
    "webhook",
    "recipients",
    "enabled",
)


class TriggerPatch(BaseModel):
    """The fields to change; the others stay. `organization_id: null` means every organization, `class_code: null`
    every class and `condition: null` every item."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200, pattern=_PLAIN)
    description: str | None = Field(default=None, max_length=2000)
    event_types: list[EventType] | None = Field(default=None, min_length=1, max_length=20)
    origins: list[TriggerOrigin] | None = Field(default=None, min_length=1, max_length=5, description=_ORIGINS_TEXT)
    organization_id: uuid.UUID | None = None
    class_code: str | None = Field(default=None, pattern=_CLASS, description=_CLASS_TEXT)
    condition: Condition | None = Field(default=None, description=_CONDITION_TEXT)
    lifecycle_to: list[Annotated[str, Field(pattern=_STATE)]] | None = Field(
        default=None, min_length=1, max_length=20, description=_LIFECYCLE_TEXT
    )
    action: TriggerAction | None = Field(
        default=None, description="A new action: notify drops the webhook, webhook drops the recipients"
    )
    webhook: str | None = Field(default=None, pattern=_CODE)
    recipients: RecipientsIn | None = Field(
        default=None,
        description="Who it tells, for the action notify only: a trigger that is or stays webhook gets 422",
    )
    enabled: bool | None = None
    row_version: int | None = Field(default=None, ge=1)

    _check_texts = field_validator("name", "description")(_texts)

    @model_validator(mode="after")
    def not_null(self) -> TriggerPatch:
        fields = _PATCH_FIELDS
        nullable = ("description", "organization_id", "class_code", "condition", "lifecycle_to")
        for name in fields:
            if name not in nullable and name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        if not any(name in self.model_fields_set for name in fields):
            raise ValueError("give a field to change")
        if self.action == "webhook" and self.recipients is not None:
            # A trigger that stays webhook is refused by notify.update_trigger, with the same words.
            raise ValueError("a trigger that calls a webhook has no recipients: choose the action notify")
        return self

    def changes(self) -> dict[str, object]:
        found: dict[str, object] = {}
        dumped = self.model_dump(mode="json", by_alias=True, exclude_unset=True, include={"condition"})
        for name in _PATCH_FIELDS:
            if name in self.model_fields_set:
                value = dumped.get("condition") if name == "condition" else getattr(self, name)
                if isinstance(value, str):
                    value = value.strip() or (None if name == "description" else value)
                elif isinstance(value, uuid.UUID):
                    value = str(value)
                elif isinstance(value, RecipientsIn):
                    value = value.document()
                found[name] = value
        return found


# --- Webhooks --------------------------------------------------------------------------------------------------------

CodePath = Annotated[str, Path(pattern=_CODE, max_length=40, description="The code of the webhook")]
TriggerCode = Annotated[str, Path(pattern=_CODE, max_length=40, description="The code of the trigger")]


@router.get("/webhooks", operation_id="list_webhooks", responses=_ADMIN)
async def list_webhooks(request: Request) -> WebhookList:
    """The webhooks, by name, each with its triggers and the count of its deliveries. Administrators only."""
    admin_only(request)
    async with session(request) as s:
        row = await s.fetch("list webhooks", store.WEBHOOKS)
    items = row.get("items") if isinstance(row, dict) else []
    return WebhookList.model_validate({"on": _guard(request).on, "items": items})


@router.post("/webhooks", operation_id="add_webhook", status_code=201, responses=_ADD_WEBHOOK)
async def add_webhook(
    body: WebhookIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Webhook:
    """Add a webhook, and its first trigger when given. Administrators only. The address must be allowed by the
    deployer; the secret is named, and read by the worker at each call."""
    admin_only(request)
    url = body.url.strip()
    _check_url(request, url)
    values: dict[str, object] = {
        "code": body.code,
        "name": body.name.strip(),
        "url": url,
        "secret_name": body.secret_name,
        "previous_secret_name": body.previous_secret_name,
        "enabled": body.enabled,
    }
    if body.trigger is not None:
        org = body.trigger.organization_id
        values["trigger"] = {"event_types": body.trigger.event_types, "organization_id": str(org) if org else None}
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("add webhook", store.ADD_WEBHOOK, {"body": json_param(values)})
    return Webhook.model_validate(row)


@router.get("/webhooks/{code}", operation_id="get_webhook", responses=_ONE_WEBHOOK)
async def get_webhook(code: CodePath, request: Request) -> Webhook:
    """One webhook, with its triggers and the count of its deliveries. Administrators only."""
    admin_only(request)
    async with session(request) as s:
        row = await s.fetch("get webhook", store.WEBHOOK, {"code": code})
    return Webhook.model_validate(_found(row, "webhook"))


@router.patch("/webhooks/{code}", operation_id="update_webhook", responses=_UPDATE_WEBHOOK)
async def update_webhook(
    code: CodePath,
    body: WebhookPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Webhook:
    """Change a webhook: its name, address, secrets, or turn it on or off. Its code never changes. Administrators
    only. Turning it on again clears why Cairn turned it off."""
    admin_only(request)
    changes = body.changes()
    if isinstance(changes.get("url"), str):
        _check_url(request, str(changes["url"]))
    params = {"code": code, "changes": json_param(changes), "row_version": body.row_version}
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update webhook", store.UPDATE_WEBHOOK, params)
    found = _found(row, "webhook")
    if isinstance(found, dict) and found.get("stale") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the webhook changed since you read it: read it again")
    return Webhook.model_validate(found)


@router.delete("/webhooks/{code}", operation_id="delete_webhook", status_code=204, responses=_ONE_WEBHOOK)
async def delete_webhook(
    code: CodePath,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Remove a webhook, with its triggers and its deliveries (their versions stay). Administrators only."""
    admin_only(request)
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _found(await s.fetch("delete webhook", store.DELETE_WEBHOOK, {"code": code}), "webhook")
    return Response(status_code=204)


@router.post("/webhooks/{code}/test", operation_id="test_webhook", status_code=202, responses=_TEST_WEBHOOK)
async def test_webhook(
    code: CodePath,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Delivery:
    """Queue a test call of the webhook: one event `test.ping`, signed and sent by the job worker like the others,
    within about a minute. Its delivery shows the outcome. Administrators only."""
    admin_only(request)
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("test webhook", store.QUEUE_TEST, {"code": code})
    found = _found(row, "webhook")
    if isinstance(found, dict) and found.get("off") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the webhook is turned off: turn it on first")
    return Delivery.model_validate(found)


@router.get("/webhooks/{code}/deliveries", operation_id="webhook_deliveries", responses=_ONE_WEBHOOK)
async def webhook_deliveries(
    code: CodePath,
    request: Request,
    state: Annotated[DeliveryState | None, Query(description="Only the deliveries in this state")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> DeliveryPage:
    """The deliveries of a webhook, newest first: state, attempts, the status of the last answer and a short error
    code. Never a body. Administrators only."""
    admin_only(request)
    params = {"code": code, "state": state, "limit": limit, "offset": offset}
    async with session(request) as s:
        row = await s.fetch("webhook deliveries", store.DELIVERIES, params)
    return DeliveryPage.model_validate(_found(row, "webhook"))


@router.post("/webhooks/{code}/deliveries/retry", operation_id="retry_delivery", responses=_RETRY)
async def retry_delivery(
    code: CodePath,
    request: Request,
    id: Annotated[int, Query(ge=1, description="The id of the delivery")],  # noqa: A002
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Delivery:
    """Queue again a delivery that failed, from its first attempt, to be sent now. Administrators only."""
    admin_only(request)
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("retry delivery", store.RETRY_DELIVERY, {"code": code, "id": id})
    found = _found(row, "delivery")
    if isinstance(found, dict) and found.get("not_failed") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "only a delivery that failed can be sent again")
    return Delivery.model_validate(found)


# --- Triggers --------------------------------------------------------------------------------------------------------


@router.get("/triggers", operation_id="list_triggers", responses=_ADMIN)
async def list_triggers(request: Request) -> NotifyTriggerList:
    """The triggers, by name. Administrators only."""
    admin_only(request)
    async with session(request) as s:
        row = await s.fetch("list triggers", store.TRIGGERS)
    return NotifyTriggerList.model_validate(row)


@router.post("/triggers", operation_id="add_trigger", status_code=201, responses=_ADD_TRIGGER)
async def add_trigger(
    body: TriggerIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> NotifyTrigger:
    """Add a trigger: events of these types, from these origins, in this organization (and those under it), of
    items of this class that fit the condition, call this webhook or notify these people. An event of another
    organization never reaches it.
    Administrators only."""
    admin_only(request)
    values = {
        "code": body.code,
        "name": body.name.strip(),
        "description": (body.description or "").strip() or None,
        "event_types": body.event_types,
        "origins": body.origins,
        "organization_id": str(body.organization_id) if body.organization_id else None,
        "class_code": body.class_code,
        "condition": body.model_dump(mode="json", by_alias=True, exclude_unset=True, include={"condition"}).get(
            "condition"
        ),
        "lifecycle_to": body.lifecycle_to,
        "action": body.action,
        "webhook": body.webhook,
        "recipients": body.recipients.document() if body.recipients is not None else None,
        "enabled": body.enabled,
    }
    _texts_of(values)
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("add trigger", store.ADD_TRIGGER, {"body": json_param(values)})
    return NotifyTrigger.model_validate(row)


@router.get("/triggers/{code}", operation_id="get_trigger", responses=_ONE_TRIGGER)
async def get_trigger(code: TriggerCode, request: Request) -> NotifyTrigger:
    """One trigger. Administrators only."""
    admin_only(request)
    async with session(request) as s:
        row = await s.fetch("get trigger", store.TRIGGER, {"code": code})
    return NotifyTrigger.model_validate(_found(row, "trigger"))


@router.patch("/triggers/{code}", operation_id="update_trigger", responses=_UPDATE_TRIGGER)
async def update_trigger(
    code: TriggerCode,
    body: TriggerPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> NotifyTrigger:
    """Change a trigger: its name, event types, origins, organization, class, condition, action, webhook, recipients,
    or turn it on or off. A changed class or condition is checked again. Administrators only."""
    admin_only(request)
    changes = body.changes()
    _texts_of(changes)
    params = {"code": code, "changes": json_param(changes), "row_version": body.row_version}
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update trigger", store.UPDATE_TRIGGER, params)
    found = _found(row, "trigger")
    if isinstance(found, dict) and found.get("stale") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the trigger changed since you read it: read it again")
    return NotifyTrigger.model_validate(found)


@router.delete("/triggers/{code}", operation_id="delete_trigger", status_code=204, responses=_ONE_TRIGGER)
async def delete_trigger(
    code: TriggerCode,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Remove a trigger (its versions stay). Administrators only."""
    admin_only(request)
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _found(await s.fetch("delete trigger", store.DELETE_TRIGGER, {"code": code}), "trigger")
    return Response(status_code=204)
