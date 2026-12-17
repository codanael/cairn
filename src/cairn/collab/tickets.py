"""Ticket links of the collab module (roadmap 7.4, phase 7 step 3, migration 0081, ADR 0069).

Ticket tools: `GET /ticket-systems` (every caller: the web UI links the ticket of a change to the default tool),
`POST /ticket-systems`, `PATCH /ticket-systems/{code}` and `DELETE /ticket-systems/{code}` (administrators only). A
tool has a URL template with `{ref}` once, after the host, and an optional pattern of its references.

`GET /ticket-links?ref=` gives, for the tickets of changes (`change_set.ticket_ref`), the address of each one in the
default tool, or null when it does not match the pattern of the tool: the database runs the pattern, never the browser.

Ticket links of an item: `GET /cis/{ci_id}/tickets`, `POST /cis/{ci_id}/tickets` and `DELETE /tickets/{ticket_id}`.
Only who may change the item adds or removes one, as for its web links. `GET /tickets?system=&ref=` lists the items
linked to one ticket that the caller reads.

The address of a ticket is built by the database (`collab.ticket_url`, the reference percent-encoded): every answer
carries it, so that every screen shows the same link. Cairn never calls the ticket tool. Every call is one statement,
as the caller.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cairn.auth.api import identity
from cairn.cmdb.api import Actor, Origin, Reason, Ticket, change_of, json_param, session, texts_ok
from cairn.collab import store

__all__ = ["router"]

router = APIRouter(tags=["collab"])

# No control character nor invisible format character: the list of `collab.label_ok` (migration 0079) and of
# `collab.ticket_ref_ok` (migration 0081).
_PLAIN = r"^[^\u0000-\u001f\u007f-\u009f\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]*$"
_CODE = r"^[a-z][a-z0-9-]{0,39}$"
_TEMPLATE = (
    "The address of a ticket, with {ref} where the reference goes, once and after the host: for example "
    "https://jira.example/browse/{ref}. Starts with https:// or http://"
)
_PATTERN = (
    "A regular expression that every reference must match as a whole, for example ^[A-Z][A-Z0-9]+-[0-9]+$; "
    "no back reference. Null: any reference"
)
_SYSTEM_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Only an administrator changes the ticket tools"},
    409: {"description": "A ticket tool with this code exists already"},
    422: {"description": "A code, a name, an address or a pattern that is not valid (the message says why)"},
}
_ONE_SYSTEM_ERRORS: dict[int | str, dict[str, object]] = {
    403: _SYSTEM_ERRORS[403],
    404: {"description": "No such ticket tool"},
    422: _SYSTEM_ERRORS[422],
}
_TICKET_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Your roles or your write access do not allow changing this item"},
    404: {"description": "No such item, or one you may not read"},
    409: {"description": "This item has a link to this ticket already"},
    422: {
        "description": "An unknown ticket tool or one turned off, a reference that does not have the form of the "
        "references of the tool, or a deleted item (the message says why)"
    },
}


def _texts(value: str | None) -> str | None:
    if value is not None and not texts_ok(value):
        raise ValueError("a text holds a NUL character or a broken Unicode character")
    return value


def _admin_only(request: Request) -> None:
    """Refuse a caller who is not an administrator, before any lookup; with sign-in off everyone may (as the database:
    collab.may_manage)."""
    who = identity(request)
    if who.mode != "open" and "admin" not in who.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only an administrator changes the ticket tools")


def _found(row: object | None, what: str) -> object:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")
    return row


# --- Ticket tools ----------------------------------------------------------------------------------------------------


class TicketSystemIn(BaseModel):
    """A ticket tool to add."""

    model_config = ConfigDict(extra="forbid")
    code: str = Field(pattern=_CODE, description="1 to 40 small letters, digits or -, starting with a letter")
    name: str = Field(min_length=1, max_length=200, pattern=_PLAIN)
    url_template: str = Field(min_length=1, max_length=2000, description=_TEMPLATE)
    ref_pattern: str | None = Field(default=None, min_length=1, max_length=200, description=_PATTERN)
    is_default: bool = Field(default=False, description="The tool of the ticket of a change; one at most")
    active: bool = Field(default=True, description="Off: no new ticket link to it; the links stay")

    _check_texts = field_validator("name", "url_template", "ref_pattern")(_texts)


class TicketSystemPatch(BaseModel):
    """The fields to change; the others stay. `ref_pattern: null` takes the pattern away. `row_version` refuses the
    change when the tool changed since."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200, pattern=_PLAIN)
    url_template: str | None = Field(default=None, min_length=1, max_length=2000, description=_TEMPLATE)
    ref_pattern: str | None = Field(default=None, min_length=1, max_length=200, description=_PATTERN)
    is_default: bool | None = None
    active: bool | None = None
    row_version: int | None = Field(default=None, ge=1)

    _check_texts = field_validator("name", "url_template", "ref_pattern")(_texts)

    @model_validator(mode="after")
    def not_null(self) -> TicketSystemPatch:
        fields = ("name", "url_template", "ref_pattern", "is_default", "active")
        for name in fields:
            if name != "ref_pattern" and name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        if not any(name in self.model_fields_set for name in fields):
            raise ValueError("give a field to change")
        return self

    def changes(self) -> dict[str, object]:
        found: dict[str, object] = {}
        for name in ("name", "url_template", "ref_pattern", "is_default", "active"):
            if name in self.model_fields_set:
                value = getattr(self, name)
                found[name] = value.strip() if isinstance(value, str) else value
        return found


class TicketSystem(BaseModel):
    code: str
    name: str
    url_template: str
    ref_pattern: str | None
    is_default: bool
    active: bool
    created_by: str
    created_at: datetime
    updated_by: str
    updated_at: datetime
    row_version: int


class TicketSystemList(BaseModel):
    items: list[TicketSystem] = Field(description="By name, also the ones turned off")
    default_code: str | None = Field(description="The code of the default tool, if one is set")
    may_manage: bool = Field(description="You may add, change and remove ticket tools")


@router.get("/ticket-systems", operation_id="ticket_systems")
async def ticket_systems(request: Request) -> TicketSystemList:
    """The ticket tools, by name. Every caller may read them: they hold no data of an organization."""
    async with session(request) as s:
        row = await s.fetch("list ticket systems", store.TICKET_SYSTEMS)
    return TicketSystemList.model_validate(row)


@router.post("/ticket-systems", operation_id="add_ticket_system", status_code=201, responses=_SYSTEM_ERRORS)
async def add_ticket_system(
    body: TicketSystemIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> TicketSystem:
    """Add a ticket tool. Administrators only. A new default tool takes the place of the one before."""
    _admin_only(request)
    values = {
        "code": body.code,
        "name": body.name.strip(),
        "url_template": body.url_template.strip(),
        "ref_pattern": body.ref_pattern.strip() if body.ref_pattern is not None else None,
        "is_default": body.is_default,
        "active": body.active,
    }
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("add ticket system", store.ADD_TICKET_SYSTEM, {"body": json_param(values)})
    return TicketSystem.model_validate(row)


CodePath = Annotated[str, Path(pattern=_CODE, description="The code of the ticket tool")]


@router.patch(
    "/ticket-systems/{code}",
    operation_id="update_ticket_system",
    responses={**_ONE_SYSTEM_ERRORS, 409: {"description": "The tool changed since `row_version`: read it again"}},
)
async def update_ticket_system(
    code: CodePath,
    body: TicketSystemPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> TicketSystem:
    """Change a ticket tool: its name, address, pattern, whether it is the default and whether it is on. Its code
    never changes. Administrators only. A changed address changes the links of every ticket of the tool."""
    _admin_only(request)
    params = {"code": code, "changes": json_param(body.changes()), "row_version": body.row_version}
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update ticket system", store.UPDATE_TICKET_SYSTEM, params)
    found = _found(row, "ticket tool")
    if isinstance(found, dict) and found.get("stale") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the ticket tool changed since you read it: read it again")
    return TicketSystem.model_validate(found)


@router.delete(
    "/ticket-systems/{code}",
    operation_id="delete_ticket_system",
    status_code=204,
    responses={
        **_ONE_SYSTEM_ERRORS,
        422: {"description": "The tool has ticket links on items: turn it off instead"},
    },
)
async def delete_ticket_system(
    code: CodePath,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Remove a ticket tool that has no ticket links (turn off one that has). Administrators only."""
    _admin_only(request)
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _found(await s.fetch("delete ticket system", store.DELETE_TICKET_SYSTEM, {"code": code}), "ticket tool")
    return Response(status_code=204)


# --- Ticket links of an item -----------------------------------------------------------------------------------------


class TicketLinkIn(BaseModel):
    """A link from the item to one ticket."""

    model_config = ConfigDict(extra="forbid")
    system: str = Field(pattern=_CODE, description="The code of the ticket tool")
    ref: str = Field(min_length=1, max_length=100, pattern=_PLAIN, description="The reference, such as OPS-12")
    label: str | None = Field(default=None, max_length=200, pattern=_PLAIN, description="Optional words on it")

    _check_texts = field_validator("ref", "label")(_texts)


class TicketLink(BaseModel):
    id: uuid.UUID
    ci_id: uuid.UUID
    system: str = Field(description="The code of the ticket tool")
    system_name: str
    ref: str
    label: str | None
    url: str = Field(description="The address of the ticket, with the reference percent-encoded")
    created_by: str
    created_at: datetime


class TicketLinkList(BaseModel):
    ci_id: uuid.UUID
    items: list[TicketLink] = Field(description="By tool, then by reference")


@router.get("/cis/{ci_id}/tickets", operation_id="ci_tickets", responses={404: _TICKET_ERRORS[404]})
async def ci_tickets(ci_id: uuid.UUID, request: Request) -> TicketLinkList:
    """The ticket links of an item, each with the address of its ticket."""
    async with session(request) as s:
        row = await s.fetch("list ci tickets", store.CI_TICKETS, {"ci": ci_id})
    return TicketLinkList.model_validate(_found(row, "configuration item"))


@router.post("/cis/{ci_id}/tickets", operation_id="add_ci_ticket", status_code=201, responses=_TICKET_ERRORS)
async def add_ci_ticket(
    ci_id: uuid.UUID,
    body: TicketLinkIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> TicketLink:
    """Link an item to a ticket of a ticket tool that is on. Needs the right to change the item. The reference must
    have the form of the references of the tool, when it has a pattern."""
    label = body.label.strip() if body.label is not None else None
    params = {"ci": ci_id, "system": body.system, "ref": body.ref.strip(), "label": label or None}
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("add ci ticket", store.ADD_CI_TICKET, params)
    return TicketLink.model_validate(_found(row, "configuration item"))


@router.delete(
    "/tickets/{ticket_id}",
    operation_id="delete_ci_ticket",
    status_code=204,
    responses={
        403: _TICKET_ERRORS[403],
        404: {"description": "No such ticket link, or one you may not read"},
        422: {"description": "The item is deleted"},
    },
)
async def delete_ci_ticket(
    ticket_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Remove a ticket link (its versions stay). Needs the right to change its item."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _found(await s.fetch("delete ci ticket", store.DELETE_CI_TICKET, {"id": ticket_id}), "ticket link")
    return Response(status_code=204)


class TicketItem(BaseModel):
    ticket_id: uuid.UUID = Field(description="The id of the ticket link")
    ci_id: uuid.UUID
    name: str
    class_: str = Field(alias="class", description="The class code of the item")
    class_label: str
    deleted: bool = Field(description="The item is deleted")
    label: str | None
    created_by: str
    created_at: datetime


class TicketItems(BaseModel):
    system: str
    system_name: str
    ref: str
    url: str = Field(description="The address of the ticket")
    items: list[TicketItem] = Field(description="The items you may read that link to the ticket, by name")


@router.get("/tickets", operation_id="ticket_items", responses={404: {"description": "No such ticket tool"}})
async def ticket_items(
    request: Request,
    system: Annotated[str, Query(pattern=_CODE, description="The code of the ticket tool")],
    ref: Annotated[str, Query(min_length=1, max_length=100, description="The reference of the ticket")],
) -> TicketItems:
    """The items linked to one ticket, among those you may read."""
    async with session(request) as s:
        row = await s.fetch("ticket items", store.TICKET_ITEMS, {"system": system, "ref": ref.strip()})
    return TicketItems.model_validate(_found(row, "ticket tool"))


# --- Tickets of changes ----------------------------------------------------------------------------------------------

_MAX_REFS = 100
_MAX_REF = 100


class ChangeTicketLink(BaseModel):
    ref: str = Field(description="The reference, as asked")
    url: str | None = Field(
        description="The address of the ticket in the default tool; null when no tool is the default, the default "
        "tool is turned off, or the reference is not valid or does not have the form of the references of the tool"
    )


class ChangeTicketLinks(BaseModel):
    items: list[ChangeTicketLink] = Field(description="One for each reference asked, in the same order")


@router.get(
    "/ticket-links",
    operation_id="change_ticket_links",
    responses={422: {"description": "No reference, or more than 100"}},
)
async def change_ticket_links(
    request: Request,
    ref: Annotated[
        list[str],
        Query(
            min_length=1,
            max_length=_MAX_REFS,
            description="The tickets of changes (`ticket_ref`), 1 to 100 of them; one longer than 100 characters "
            "gets null",
        ),
    ],
) -> ChangeTicketLinks:
    """The address of the ticket of each change in the default ticket tool, for the history of an item. The database
    checks each reference against the pattern of the tool. Every caller may read it: it tells nothing about items."""
    # A reference the database would refuse to read (a NUL character) or that is too long gets null without a lookup.
    asked = [r if len(r) <= _MAX_REF and texts_ok(r) else None for r in ref]
    async with session(request) as s:
        urls = await s.fetch("change ticket links", store.CHANGE_TICKET_URLS, {"refs": asked})
    found = urls if isinstance(urls, list) else []
    return ChangeTicketLinks(
        items=[ChangeTicketLink(ref=r, url=u if isinstance(u, str) else None) for r, u in zip(ref, found, strict=True)]
    )
