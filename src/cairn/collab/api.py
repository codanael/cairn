"""Public interface of the collab module: notes and web links on an item (roadmap 7.1, phase 7 step 1, ADR 0067).

Notes: `GET /cis/{ci_id}/notes` (newest first, a page at a time), `POST /cis/{ci_id}/notes` and `DELETE
/notes/{note_id}`. A note is Markdown, never changed: its author or an administrator removes it, and then its text is
erased while who and when stay. Whoever reads the item and has it in their scope may add a note, also the read-only
roles: these two calls carry the mark `NOTES_BY_READERS`; they stay in the log of API calls.

Web links: `GET /cis/{ci_id}/links`, `POST /cis/{ci_id}/links`, `PATCH /links/{link_id}` and `DELETE
/links/{link_id}`. Only who may change the item adds, changes or removes a link (class right `update`, write access to
its organization). The address is http or https, checked by the database.

Every call is one statement, as the caller: an item the caller may not read answers 404, as one that does not exist.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cairn.auth.api import NOTES_BY_READERS, identity
from cairn.cmdb.api import Actor, Origin, Reason, Ticket, change_of, json_param, session, texts_ok
from cairn.collab import store

__all__ = ["router"]

router = APIRouter(tags=["collab"])

_ITEM_NOT_FOUND = "No such item, or one you may not read"
_NOTE_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "You may not add a note to this item: you need a grant on its organization"},
    404: {"description": _ITEM_NOT_FOUND},
    422: {"description": "The note is empty or too long, or the item is deleted"},
}
_REMOVE_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Only the author of a note or an administrator removes it"},
    404: {"description": "No such note, or one you may not read"},
    422: {"description": "The note was removed already"},
}
_LINK_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Your roles or your write access do not allow changing this item"},
    404: {"description": _ITEM_NOT_FOUND},
    422: {"description": "An address or a label that is not valid, or a deleted item (the message says why)"},
}
_ONE_LINK_ERRORS: dict[int | str, dict[str, object]] = {
    **_LINK_ERRORS,
    404: {"description": "No such link, or one you may not read"},
}


def _texts(value: str | None) -> str | None:
    if value is not None and not texts_ok(value):
        raise ValueError("a text holds a NUL character or a broken Unicode character")
    return value


def _me(request: Request) -> str | None:
    """The Keycloak subject of the caller; None with sign-in off."""
    return identity(request).subject


def _found(row: object | None, what: str) -> object:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")
    return row


# --- Notes -----------------------------------------------------------------------------------------------------------


class NoteIn(BaseModel):
    """A note to add: Markdown, 1 to 20,000 characters."""

    model_config = ConfigDict(extra="forbid")
    body: str = Field(min_length=1, max_length=20000, description="The text, in Markdown (shown without HTML)")

    _check_texts = field_validator("body")(_texts)

    @model_validator(mode="after")
    def not_blank(self) -> NoteIn:
        if not self.body.strip():
            raise ValueError("the note is empty")
        return self


class Note(BaseModel):
    id: uuid.UUID
    ci_id: uuid.UUID
    body: str | None = Field(description="The text, in Markdown; null once the note is removed")
    author: str = Field(description="Who added it")
    created_at: datetime
    removed: bool = Field(description="The note was removed: its text is erased")
    removed_at: datetime | None
    removed_by: str | None = Field(description="Who removed it")
    mine: bool = Field(description="You added it")
    may_remove: bool = Field(description="You may remove it (its author, or an administrator)")


class NotePage(BaseModel):
    total: int
    limit: int
    offset: int
    may_add: bool = Field(description="You may add a note to this item now")
    items: list[Note] = Field(description="Newest first")


@router.get("/cis/{ci_id}/notes", operation_id="ci_notes", responses={404: _NOTE_ERRORS[404]})
async def ci_notes(
    ci_id: uuid.UUID,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> NotePage:
    """The notes of an item, newest first. A removed note shows who removed it and when, without its text."""
    params = {"ci": ci_id, "me": _me(request), "limit": limit, "offset": offset}
    async with session(request) as s:
        row = await s.fetch("list notes", store.NOTES, params)
    return NotePage.model_validate(_found(row, "configuration item"))


@router.post(
    "/cis/{ci_id}/notes",
    operation_id="add_note",
    status_code=201,
    responses=_NOTE_ERRORS,
    openapi_extra=dict(NOTES_BY_READERS),
)
async def add_note(
    ci_id: uuid.UUID,
    body: NoteIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Note:
    """Add a note to an item. Every role may, also the read-only ones, when a grant covers the organization of the
    item (or the scope check is off). A note is never changed: remove it and add a new one."""
    params = {"ci": ci_id, "body": body.body, "me": _me(request)}
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("add note", store.ADD_NOTE, params)
    return Note.model_validate(_found(row, "configuration item"))


@router.delete(
    "/notes/{note_id}",
    operation_id="remove_note",
    responses=_REMOVE_ERRORS,
    openapi_extra=dict(NOTES_BY_READERS),
)
async def remove_note(
    note_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Note:
    """Remove a note: its text is erased, who removed it and when stay. Only its author or an administrator."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("remove note", store.REMOVE_NOTE, {"id": note_id, "me": _me(request)})
    return Note.model_validate(_found(row, "note"))


# --- Web links -------------------------------------------------------------------------------------------------------

# No control character nor invisible format character (bidi marks, zero-width ones): the list of `collab.label_ok` of
# migration 0079 and of `NOT_IN_LABEL` of ui/src/app/ci-files.ts.
_LABEL = r"^[^\u0000-\u001f\u007f-\u009f\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]*$"
_URL_DESCRIPTION = "An http or https address, without a user name or a space, at most 2,000 characters"


class LinkIn(BaseModel):
    """A web link to add."""

    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=200, pattern=_LABEL)
    url: str = Field(min_length=1, max_length=2000, description=_URL_DESCRIPTION)

    _check_texts = field_validator("label", "url")(_texts)


class LinkPatch(BaseModel):
    """The fields to change (at least one of `label` and `url`); the others stay. `row_version` refuses the change
    when the link changed since."""

    model_config = ConfigDict(extra="forbid")
    label: str | None = Field(default=None, min_length=1, max_length=200, pattern=_LABEL)
    url: str | None = Field(default=None, min_length=1, max_length=2000, description=_URL_DESCRIPTION)
    row_version: int | None = Field(default=None, ge=1)

    _check_texts = field_validator("label", "url")(_texts)

    @model_validator(mode="after")
    def not_null(self) -> LinkPatch:
        for name in ("label", "url"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        if self.label is None and self.url is None:
            raise ValueError("give the label or the address to change")
        return self

    def changes(self) -> dict[str, object]:
        return {name: getattr(self, name) for name in ("label", "url") if getattr(self, name) is not None}


class Link(BaseModel):
    id: uuid.UUID
    ci_id: uuid.UUID
    label: str
    url: str
    created_by: str
    created_at: datetime
    updated_by: str
    updated_at: datetime
    row_version: int


class LinkList(BaseModel):
    ci_id: uuid.UUID
    items: list[Link] = Field(description="By label")


@router.get("/cis/{ci_id}/links", operation_id="ci_links", responses={404: _LINK_ERRORS[404]})
async def ci_links(ci_id: uuid.UUID, request: Request) -> LinkList:
    """The web links of an item, by label."""
    async with session(request) as s:
        row = await s.fetch("list links", store.LINKS, {"ci": ci_id})
    return LinkList.model_validate(_found(row, "configuration item"))


@router.post("/cis/{ci_id}/links", operation_id="add_link", status_code=201, responses=_LINK_ERRORS)
async def add_link(
    ci_id: uuid.UUID,
    body: LinkIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Link:
    """Add a web link to an item. Needs the right to change the item."""
    params = {"ci": ci_id, "label": body.label.strip(), "url": body.url.strip()}
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("add link", store.ADD_LINK, params)
    return Link.model_validate(_found(row, "configuration item"))


@router.patch(
    "/links/{link_id}",
    operation_id="update_link",
    responses={**_ONE_LINK_ERRORS, 409: {"description": "The link changed since `row_version`: read it again"}},
)
async def update_link(
    link_id: uuid.UUID,
    body: LinkPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Link:
    """Change the label or the address of a web link. Needs the right to change its item."""
    changes = {k: str(v).strip() for k, v in body.changes().items()}
    params = {"id": link_id, "changes": json_param(changes), "row_version": body.row_version}
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update link", store.UPDATE_LINK, params)
    found = _found(row, "link")
    if isinstance(found, dict) and found.get("stale") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the link changed since you read it: read it again")
    return Link.model_validate(found)


@router.delete(
    "/links/{link_id}",
    operation_id="delete_link",
    status_code=204,
    responses={k: v for k, v in _ONE_LINK_ERRORS.items() if k != 422} | {422: {"description": "The item is deleted"}},
)
async def delete_link(
    link_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Remove a web link (its versions stay). Needs the right to change its item."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _found(await s.fetch("delete link", store.DELETE_LINK, {"id": link_id}), "link")
    return Response(status_code=204)
