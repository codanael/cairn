"""Notifications in Cairn, the bell (roadmap 7.3, phase 7 step 7, migration 0085, ADR 0073).

- `GET /notifications?unread=&limit=&offset=`: the caller's own lines, newest first, with the count of the unread.
- `GET /notifications/unread-count`: is the caller a person of Cairn, and how many of their lines are unread (the bell
  asks it once a minute).
- `POST /notifications/read`: mark some of the caller's lines read (`ids`), or all of them (`all`).

Every role may call them, the read-only roles too: a person reads and marks only their own lines. A line is made by the
job worker for a trigger with the action `notify`, or for a mention in a note (`@username`, ADR 0075), only for a
person who may read its organization; the policy of `notify.notification` hides a line whose organization the person
no longer reads. With sign-in off nobody is a person:
the answers are empty. Each call is one statement, as the caller. A line holds names and codes only (`params`): the
UI builds the sentence.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from cairn.auth.api import OWN_NOTIFICATIONS
from cairn.cmdb.api import session
from cairn.notify import store

__all__ = ["router"]

router = APIRouter(tags=["notify"])

NotificationKind = Literal["trigger", "mention", "date_alert", "system"]


class NotificationOrganization(BaseModel):
    id: uuid.UUID
    name: str | None = Field(description="Null when the organization no longer exists")


class Notification(BaseModel):
    id: int = Field(description="Gives the order")
    kind: NotificationKind = Field(
        description="trigger: a trigger with the action notify; mention: a note names you (`@username`)"
    )
    created_at: datetime
    read_at: datetime | None = Field(description="Null while it is unread")
    organization: NotificationOrganization = Field(description="The organization of the change")
    ci_id: uuid.UUID | None = Field(description="The item, when the line is about one item")
    item_count: int = Field(description="How many items of the change it is about (a bulk change: many)")
    change_set_id: int | None = Field(description="The change it is about")
    params: dict[str, JsonValue] = Field(
        description="Names and codes to build the sentence: trigger, trigger_name, types (event types), actor, item "
        "(name, class) when it is one item, lifecycle (from, to) for a lifecycle change. For a mention: note_id (the "
        "note, on the tab Activity of the item), actor (who wrote it) and item"
    )


class NotificationPage(BaseModel):
    limit: int
    offset: int
    more: bool = Field(description="An older page exists")
    unread: int = Field(description="How many of your lines are unread, in all")
    items: list[Notification] = Field(description="Newest first")


class UnreadCount(BaseModel):
    person: bool = Field(description="You are a person of Cairn (your sign-in is known): only then is there a bell")
    unread: int


class MarkRead(BaseModel):
    """Which of your lines to mark read: some (`ids`) or all (`all: true`)."""

    model_config = ConfigDict(extra="forbid")
    ids: list[Annotated[int, Field(ge=1)]] | None = Field(default=None, min_length=1, max_length=500)
    all: bool = False

    @model_validator(mode="after")
    def one_way(self) -> MarkRead:
        if (self.ids is None) == (not self.all):
            raise ValueError("give `ids`, or `all: true`, not both")
        return self


class Marked(BaseModel):
    marked: int = Field(description="Lines marked read now (a line read already is not counted)")
    unread: int = Field(description="Your lines still unread")


@router.get("/notifications", operation_id="list_notifications")
async def list_notifications(
    request: Request,
    unread: Annotated[bool, Query(description="Only the unread lines")] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> NotificationPage:
    """Your notifications, newest first: what happened to the items you follow, in the organizations you read."""
    params = {"unread": unread, "limit": limit, "offset": offset}
    async with session(request) as s:
        row = await s.fetch("list notifications", store.NOTIFICATIONS, params)
    return NotificationPage.model_validate(row)


@router.get("/notifications/unread-count", operation_id="unread_notifications")
async def unread_notifications(request: Request) -> UnreadCount:
    """How many of your notifications are unread, and whether you are a person of Cairn."""
    async with session(request) as s:
        row = await s.fetch("unread notifications", store.UNREAD_COUNT)
    return UnreadCount.model_validate(row)


@router.post("/notifications/read", operation_id="mark_notifications_read", openapi_extra=OWN_NOTIFICATIONS)
async def mark_notifications_read(body: MarkRead, request: Request) -> Marked:
    """Mark some of your notifications read, or all of them. Only your own lines change."""
    params = {"all": body.all, "ids": body.ids or []}
    async with session(request) as s:
        row = await s.fetch("mark notifications read", store.MARK_READ, params)
    return Marked.model_validate(row)
