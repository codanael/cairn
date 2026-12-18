"""Alerts before a date of the notify module (roadmap 7.3, phase 7 step 10, migration 0088, ADR 0076).

An alert says "tell these people N days before this date of these items": the end of support of an item, or an
attribute of type date (`attr:<code>`, for example the end of a licence). Administrators only (with sign-in off, every
caller), as triggers.

- `GET /date-alerts`, `POST /date-alerts`; `GET`, `PATCH`, `DELETE /date-alerts/{code}`.
- `POST /date-alerts/preview`: how many items an alert (saved or not) would fire for tonight, among the items the
  caller reads. Nothing is written.

The job `notify.date_alerts` (`cairn.notify.jobs`) runs the alerts every night; the pump makes the notifications. Every
call is one statement, as the caller; the policies of the tables allow administrators only.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from cairn.cmdb.api import (
    Actor,
    Condition,
    Origin,
    Reason,
    Ticket,
    change_of,
    json_param,
    search_time_limit,
    session,
    texts_ok,
)
from cairn.notify import store
from cairn.notify.webhooks import Recipients, RecipientsIn, TriggerOrganization, admin_only

__all__ = ["router"]

router = APIRouter(tags=["notify"])

_PLAIN = r"^[^\u0000-\u001f\u007f-\u009f\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]*$"
_CODE = r"^[a-z][a-z0-9-]{0,39}$"
_CLASS = r"^[a-z][a-z0-9_]{0,62}$"
_FIELD = r"^(end_of_support|attr:[a-z][a-z0-9_]{0,62})$"
_MESSAGE = "only an administrator manages the alerts before a date"

Responses = dict[int | str, dict[str, object]]
_ADMIN: Responses = {403: {"description": "Only an administrator manages the alerts before a date"}}
_ONE: Responses = {**_ADMIN, 404: {"description": "No such alert"}}
_BAD: Responses = {
    422: {
        "description": "A code, a name or days that are not valid, an unknown organization, class, person, team or "
        "role, a date field that is not a date, or a condition that does not fit the model (the message says why)"
    },
}
_ADD: Responses = {**_ADMIN, **_BAD, 409: {"description": "An alert with this code exists already"}}
_UPDATE: Responses = {**_ONE, **_BAD, 409: {"description": "The alert changed since `row_version`: read it again"}}
_PREVIEW: Responses = {**_ADMIN, **_BAD}

_FIELD_TEXT = "The date: end_of_support (of the product model or the operating system), or attr:<code> of type date"
_DAYS_TEXT = (
    "How many days before the date to tell, for example [90, 30, 7]. Each item fires once per threshold and date; an "
    "item first seen with 25 days left fires 30 only. A night that was missed is caught up the next night"
)
_CLASS_TEXT = "Only items of this class and of its subclasses (the code of a class); null: every class"
_CONDITION_TEXT = "Only the items that fit this condition (a `where` of the filter engine); null: every item"
_ORG_TEXT = "Only the items of this organization and of those under it; null: every organization"

Days = Annotated[int, Field(ge=0, le=3650)]


def _texts(value: str | None) -> str | None:
    if value is not None and not texts_ok(value):
        raise ValueError("a text holds a NUL character or a broken Unicode character")
    return value


def _texts_of(values: object) -> None:
    if not texts_ok(values):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a text holds a NUL or a broken Unicode character")


def _found(row: object | None) -> object:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "alert not found")
    return row


def _condition(model: BaseModel) -> object:
    return model.model_dump(mode="json", by_alias=True, exclude_unset=True, include={"condition"}).get("condition")


class DateAlert(BaseModel):
    code: str
    name: str
    description: str | None
    class_code: str | None = Field(description=_CLASS_TEXT)
    class_label: str | None = Field(description="The label of the class; null when there is none or it is gone")
    condition: dict[str, JsonValue] | None = Field(description=_CONDITION_TEXT)
    date_field: str = Field(description=_FIELD_TEXT)
    date_field_label: str | None = Field(description="The label of the date field; null when it is gone")
    days_before: list[int] = Field(description="The thresholds in days, largest first")
    organization: TriggerOrganization | None = Field(description=_ORG_TEXT)
    recipients: Recipients = Field(description="Who it tells")
    enabled: bool
    state: Literal["ok", "needs_fix"] = Field(
        description="needs_fix: its scope or date field no longer fits the model (see `problem`); it is skipped"
    )
    problem: str | None = Field(description="Why it needs a fix, in words")
    sent: int = Field(description="How many thresholds it fired for items and dates still to come")
    created_by: str
    created_at: datetime
    updated_by: str
    updated_at: datetime
    row_version: int


class DateAlertList(BaseModel):
    items: list[DateAlert] = Field(description="By name")


class DateAlertIn(BaseModel):
    """An alert to add: tell these people these numbers of days before this date of the items of the scope."""

    model_config = ConfigDict(extra="forbid")
    code: str = Field(pattern=_CODE, description="1 to 40 small letters, digits or -, starting with a letter")
    name: str = Field(min_length=1, max_length=200, pattern=_PLAIN)
    description: str | None = Field(default=None, max_length=2000)
    class_code: str | None = Field(default=None, pattern=_CLASS, description=_CLASS_TEXT)
    condition: Condition | None = Field(default=None, description=_CONDITION_TEXT)
    date_field: str = Field(pattern=_FIELD, description=_FIELD_TEXT)
    days_before: list[Days] = Field(min_length=1, max_length=10, description=_DAYS_TEXT)
    organization_id: uuid.UUID | None = Field(default=None, description=_ORG_TEXT)
    recipients: RecipientsIn = Field(description="Who it tells: people, teams, contact roles of the item")
    enabled: bool = True

    _check_texts = field_validator("name", "description")(_texts)


_PATCH_FIELDS = (
    "name",
    "description",
    "class_code",
    "condition",
    "date_field",
    "days_before",
    "organization_id",
    "recipients",
    "enabled",
)


class DateAlertPatch(BaseModel):
    """The fields to change; the others stay. `class_code: null` means every class, `condition: null` every item and
    `organization_id: null` every organization. `row_version` refuses the change when it changed since."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200, pattern=_PLAIN)
    description: str | None = Field(default=None, max_length=2000)
    class_code: str | None = Field(default=None, pattern=_CLASS, description=_CLASS_TEXT)
    condition: Condition | None = Field(default=None, description=_CONDITION_TEXT)
    date_field: str | None = Field(default=None, pattern=_FIELD, description=_FIELD_TEXT)
    days_before: list[Days] | None = Field(default=None, min_length=1, max_length=10, description=_DAYS_TEXT)
    organization_id: uuid.UUID | None = None
    recipients: RecipientsIn | None = None
    enabled: bool | None = None
    row_version: int | None = Field(default=None, ge=1)

    _check_texts = field_validator("name", "description")(_texts)

    @model_validator(mode="after")
    def not_null(self) -> DateAlertPatch:
        nullable = ("description", "class_code", "condition", "organization_id")
        for name in _PATCH_FIELDS:
            if name not in nullable and name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        if not any(name in self.model_fields_set for name in _PATCH_FIELDS):
            raise ValueError("give a field to change")
        return self

    def changes(self) -> dict[str, object]:
        found: dict[str, object] = {}
        for name in _PATCH_FIELDS:
            if name in self.model_fields_set:
                value = _condition(self) if name == "condition" else getattr(self, name)
                if isinstance(value, str):
                    value = value.strip() or (None if name == "description" else value)
                elif isinstance(value, uuid.UUID):
                    value = str(value)
                elif isinstance(value, RecipientsIn):
                    value = value.document()
                found[name] = value
        return found


class DateAlertPreviewIn(BaseModel):
    """An alert as the form holds it. With `code`, the thresholds that saved alert fired already are left out."""

    model_config = ConfigDict(extra="forbid")
    code: str | None = Field(default=None, pattern=_CODE, description="A saved alert: what it fired is left out")
    class_code: str | None = Field(default=None, pattern=_CLASS, description=_CLASS_TEXT)
    condition: Condition | None = Field(default=None, description=_CONDITION_TEXT)
    date_field: str = Field(pattern=_FIELD, description=_FIELD_TEXT)
    days_before: list[Days] = Field(min_length=1, max_length=10, description=_DAYS_TEXT)
    organization_id: uuid.UUID | None = Field(default=None, description=_ORG_TEXT)


class PreviewThreshold(BaseModel):
    days: int
    items: int


class DateAlertPreview(BaseModel):
    day: str = Field(description="The night it counts for (today, in UTC)")
    items: int = Field(description="How many items it would fire for tonight, among those you may read")
    thresholds: list[PreviewThreshold] = Field(description="By threshold, largest first")


CodePath = Annotated[str, Path(pattern=_CODE, max_length=40, description="The code of the alert")]


@router.get("/date-alerts", operation_id="list_date_alerts", responses=_ADMIN)
async def list_date_alerts(request: Request) -> DateAlertList:
    """The alerts before a date, by name. Administrators only."""
    admin_only(request, _MESSAGE)
    async with session(request) as s:
        row = await s.fetch("list date alerts", store.DATE_ALERTS)
    return DateAlertList.model_validate(row)


@router.post("/date-alerts", operation_id="add_date_alert", status_code=201, responses=_ADD)
async def add_date_alert(
    body: DateAlertIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> DateAlert:
    """Add an alert before a date: the items of this class that fit the condition, in this organization (and those
    under it), tell these people these numbers of days before this date. Administrators only."""
    admin_only(request, _MESSAGE)
    values = {
        "code": body.code,
        "name": body.name.strip(),
        "description": (body.description or "").strip() or None,
        "class_code": body.class_code,
        "condition": _condition(body),
        "date_field": body.date_field,
        "days_before": body.days_before,
        "organization_id": str(body.organization_id) if body.organization_id else None,
        "recipients": body.recipients.document(),
        "enabled": body.enabled,
    }
    _texts_of(values)
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("add date alert", store.ADD_DATE_ALERT, {"body": json_param(values)})
    return DateAlert.model_validate(row)


@router.post("/date-alerts/preview", operation_id="preview_date_alert", responses=_PREVIEW)
async def preview_date_alert(body: DateAlertPreviewIn, request: Request) -> DateAlertPreview:
    """How many items this alert would fire for tonight, among the items you may read, by threshold. Nothing is
    written. Administrators only."""
    admin_only(request, _MESSAGE)
    values = body.model_dump(mode="json", by_alias=True, exclude_unset=True)
    values["condition"] = _condition(body)
    _texts_of(values)
    day = datetime.now(UTC).date()
    async with session(request, time_limit=search_time_limit(request)) as s:
        row = await s.fetch("preview date alert", store.PREVIEW_DATE_ALERT, {"body": json_param(values), "day": day})
    found = row if isinstance(row, dict) else {}
    return DateAlertPreview.model_validate({**found, "day": day.isoformat()})


@router.get("/date-alerts/{code}", operation_id="get_date_alert", responses=_ONE)
async def get_date_alert(code: CodePath, request: Request) -> DateAlert:
    """One alert before a date. Administrators only."""
    admin_only(request, _MESSAGE)
    async with session(request) as s:
        row = await s.fetch("get date alert", store.DATE_ALERT, {"code": code})
    return DateAlert.model_validate(_found(row))


@router.patch("/date-alerts/{code}", operation_id="update_date_alert", responses=_UPDATE)
async def update_date_alert(
    code: CodePath,
    body: DateAlertPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> DateAlert:
    """Change an alert: its name, scope, date field, days, organization, recipients, or turn it on or off. A changed
    scope or date field is checked again. Administrators only."""
    admin_only(request, _MESSAGE)
    changes = body.changes()
    _texts_of(changes)
    params = {"code": code, "changes": json_param(changes), "row_version": body.row_version}
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update date alert", store.UPDATE_DATE_ALERT, params)
    found = _found(row)
    if isinstance(found, dict) and found.get("stale") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the alert changed since you read it: read it again")
    return DateAlert.model_validate(found)


@router.delete("/date-alerts/{code}", operation_id="delete_date_alert", status_code=204, responses=_ONE)
async def delete_date_alert(
    code: CodePath,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Remove an alert (its versions stay). Administrators only."""
    admin_only(request, _MESSAGE)
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _found(await s.fetch("delete date alert", store.DELETE_DATE_ALERT, {"code": code}))
    return Response(status_code=204)
