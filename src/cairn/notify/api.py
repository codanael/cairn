"""Public interface of the notify module: the events (roadmap 7.2, phase 7 step 4, migration 0082, ADR 0070).

`GET /events?type=&organization=&ci_id=&limit=&offset=`: the events the caller may read, newest first. Every role
may call it; the policy of `notify.event` keeps the events of the organizations the caller reads (as for items). One
statement, as the caller. Events are made by the job worker (`cairn.notify.jobs`), never by a request.

Webhooks and triggers (phase 7 step 5, ADR 0071) are in `cairn.notify.webhooks`, and the notifications in Cairn (the
bell, phase 7 step 7, ADR 0073) in `cairn.notify.inbox`, the email settings and the channels (phase 7 step 8, ADR 0074)
in `cairn.notify.channels`: this router includes their routes.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, JsonValue

from cairn.cmdb.api import session
from cairn.notify import store
from cairn.notify.channels import router as channels_router
from cairn.notify.events import EVENT_TYPES, EventType
from cairn.notify.inbox import router as inbox_router
from cairn.notify.webhooks import router as webhooks_router

__all__ = ["EVENT_TYPES", "EventType", "router"]

router = APIRouter(tags=["notify"])


class EventOrganization(BaseModel):
    id: uuid.UUID
    name: str | None = Field(description="Null when the organization no longer exists")


class EventItem(BaseModel):
    id: uuid.UUID
    name: str | None = Field(description="The name of the item at that version (the old name for ci.moved_out)")
    # Field name `class` in the answer.
    class_code: str | None = Field(alias="class", description="The code of its class")


class NotifyEvent(BaseModel):
    id: int = Field(description="Gives the order of the events")
    type: EventType
    at: datetime = Field(description="When it happened")
    collected_at: datetime = Field(description="When Cairn made the event (a few seconds to a minute later)")
    organization: EventOrganization = Field(description="The organization the event belongs to")
    item: EventItem | None
    changed: list[str] = Field(description="Codes of the changed fields (attrs.<code> for an attribute)")
    origin: str | None = Field(description="Where the change came from: ui, api, csv, sync or job")
    actor: str = Field(description="Who made the change")
    change_set_id: int | None
    data: dict[str, JsonValue] = Field(description="A few more facts, by type (for example the lifecycle before)")


class NotifyEventPage(BaseModel):
    limit: int
    offset: int
    more: bool = Field(description="An older page exists")
    items: list[NotifyEvent] = Field(description="Newest first")


@router.get("/events", operation_id="list_events")
async def list_events(
    request: Request,
    type: Annotated[list[EventType] | None, Query(description="Only these types")] = None,  # noqa: A002
    organization: Annotated[uuid.UUID | None, Query(description="Only the events of this organization")] = None,
    ci_id: Annotated[uuid.UUID | None, Query(description="Only the events of this item")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> NotifyEventPage:
    """The events you may read, newest first: what happened to the items of your organizations."""
    params = {"types": type or None, "org": organization, "ci": ci_id, "limit": limit, "offset": offset}
    async with session(request) as s:
        row = await s.fetch("list events", store.EVENTS, params)
    return NotifyEventPage.model_validate(row)


router.include_router(webhooks_router)
router.include_router(inbox_router)
router.include_router(channels_router)
