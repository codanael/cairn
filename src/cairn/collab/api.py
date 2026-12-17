"""Public interface of the collab module: notes and web links on an item (roadmap 7.1, phase 7 step 1, ADR 0067).

Notes: `GET /cis/{ci_id}/notes` (newest first, a page at a time), `POST /cis/{ci_id}/notes` and `DELETE
/notes/{note_id}`. A note is Markdown, never changed: its author or an administrator removes it, and then its text is
erased while who and when stay. Whoever reads the item and has it in their scope may add a note, also the read-only
roles: these two calls carry the mark `NOTES_BY_READERS`; they stay in the log of API calls.

Web links: `GET /cis/{ci_id}/links`, `POST /cis/{ci_id}/links`, `PATCH /links/{link_id}` and `DELETE
/links/{link_id}`. Only who may change the item adds, changes or removes a link (class right `update`, write access to
its organization). The address is http or https, checked by the database.

Files (phase 7 step 2, ADR 0068): `POST /cis/{ci_id}/attachments?name=` (the raw file as the body), `GET
/cis/{ci_id}/attachments`, `GET /attachments/content?id=` and `DELETE /attachments/{attachment_id}`. Only who may
change the item adds or removes a file. The type comes from the first bytes (`sniff`), a program is refused, and the
virus scan (`scan`) runs before the insert. A download is always a file (`Content-Disposition: attachment`), with
headers that stop a browser from running it as a page. Uploads and downloads stay in the log of API calls, never
their content.

Ticket links (phase 7 step 3, ADR 0069) are in `cairn.collab.tickets`, whose routes this router includes.

Every call is one statement, as the caller: an item the caller may not read answers 404, as one that does not exist.
"""

import hashlib
import logging
import re
import uuid
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cairn.auth.api import NOTES_BY_READERS, identity, keep_in_api_log, refer_in_api_log
from cairn.cmdb.api import Actor, Origin, Reason, Ticket, change_of, json_param, session, texts_ok
from cairn.collab import scan, sniff, store
from cairn.collab.tickets import router as tickets_router
from cairn.config import ATTACHMENT_MAX_BYTES, Settings
from cairn.telemetry import LOGGER_NAME, Telemetry

__all__ = ["router"]

router = APIRouter(tags=["collab"])

_ITEM_NOT_FOUND = "No such item, or one you may not read"
_NOTE_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "You may not add a note to this item: you need a grant on its organization"},
    404: {"description": _ITEM_NOT_FOUND},
    422: {"description": "The note is empty or too long, mentions more than 50 names, or the item is deleted"},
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


class NoteMention(BaseModel):
    """A person a note mentions (`@username`) that you may see."""

    person_id: uuid.UUID
    username: str = Field(description="Their user name now: the `@username` of the text")
    name: str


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
    mentions: list[NoteMention] = Field(
        description="The people its `@username` names that you may see now, by user name; empty for a removed note. "
        "Another `@name` is plain text: unknown and hidden people look the same"
    )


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
    item (or the scope check is off). A note is never changed: remove it and add a new one. Each `@username` of the
    text that names a person you may see is a mention: that person is told, if they may read the item (ADR 0075)."""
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


# --- Files (phase 7 step 2, ADR 0068) --------------------------------------------------------------------------------

log = logging.getLogger(f"{LOGGER_NAME}.collab")

MAX_FILES = 50
"""The most files (not removed) of one item; `collab.attachment_max_files()` of migration 0080 checks it again."""
_MIB = 1024 * 1024
# No path and no control or invisible format character: the list of `collab.file_name_ok` of migration 0080 and of
# `NOT_IN_FILE_NAME` of ui/src/app/ci-files.ts.
_FILE_NAME = re.compile(r"[/\\\u0000-\u001f\u007f-\u009f\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]")
_FILE_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Your roles or your write access do not allow changing this item"},
    404: {"description": _ITEM_NOT_FOUND},
    413: {"description": f"The file is larger than the limit ({ATTACHMENT_MAX_BYTES // _MIB} MiB at most)"},
    422: {
        "description": "A file name that is not valid, an empty file, a program or a script, a file refused by the "
        f"virus scan, an item with {MAX_FILES} files already, or a deleted item (the message says why)"
    },
    503: {"description": "The virus scan did not answer: nothing was stored, try again later"},
}
_FILE_BODY: dict[str, object] = {
    "requestBody": {
        "required": True,
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        "description": "The file itself, as the body. Its `Content-Type` is ignored: the type comes from the bytes",
    }
}
# A download is never shown as a page of Cairn: always a file, the type not guessed, no script, no other origin.
_DOWNLOAD_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "private, no-store",
}


class Attachment(BaseModel):
    id: uuid.UUID
    ci_id: uuid.UUID
    file_name: str
    size_bytes: int = Field(description="The size of the file, in bytes")
    sha256: str = Field(description="The SHA-256 of the file, in hexadecimal")
    media_type: str = Field(description="The type found from the first bytes of the file, never the one sent")
    scan_state: Literal["clean", "not_scanned"] = Field(
        description="clean: the virus scan found nothing; not_scanned: no virus scan is set up"
    )
    created_by: str
    created_at: datetime


class AttachmentList(BaseModel):
    ci_id: uuid.UUID
    max_files: int = Field(description="The most files an item holds")
    max_bytes: int = Field(description="The largest file, in bytes")
    items: list[Attachment] = Field(description="Newest first; removed files are not listed")


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _uploaded(request: Request, outcome: str, size: int = 0) -> None:
    """The metrics of an upload: `cairn.attachments.uploaded` by outcome, `cairn.attachments.bytes` of stored files."""
    telemetry: Telemetry = request.app.state.telemetry
    meter = telemetry.meter_provider.get_meter("cairn.collab")
    meter.create_counter("cairn.attachments.uploaded", unit="{file}", description="Uploads of files, by outcome").add(
        1, {"outcome": outcome}
    )
    if outcome == "stored":
        meter.create_counter("cairn.attachments.bytes", unit="By", description="Bytes of the files stored").add(size)
    log.info("attachment upload", extra={"attachment_outcome": outcome, "attachment_bytes": size})


def _refuse(request: Request, outcome: str, code: int, message: str) -> HTTPException:
    _uploaded(request, outcome)
    return HTTPException(code, message)


async def _read_file(request: Request, limit: int) -> bytearray:
    """The body, read with a byte counter: at most `limit` + 1 bytes are kept, then 413 (also for a chunked body)."""
    too_large = f"the file is larger than {limit:,} bytes"
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise _refuse(request, "too_large", status.HTTP_413_CONTENT_TOO_LARGE, too_large)
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk[: limit + 1 - len(raw)]
        if len(raw) > limit:
            raise _refuse(request, "too_large", status.HTTP_413_CONTENT_TOO_LARGE, too_large)
    return raw


def _file_name(name: str) -> str:
    value = name.strip()
    if not value or value in (".", "..") or len(value) > 255 or _FILE_NAME.search(value) or not texts_ok(value):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "the file name holds 1 to 255 characters, no / or \\ and no invisible character",
        )
    return value


@router.get("/cis/{ci_id}/attachments", operation_id="ci_attachments", responses={404: _FILE_ERRORS[404]})
async def ci_attachments(ci_id: uuid.UUID, request: Request) -> AttachmentList:
    """The files of an item, newest first, without their content. Removed files are not listed."""
    async with session(request) as s:
        row = await s.fetch("list attachments", store.ATTACHMENTS, {"ci": ci_id})
    found = _found(row, "configuration item")
    if not isinstance(found, dict):
        raise TypeError("expected a JSON object")
    return AttachmentList.model_validate({**found, "max_bytes": _settings(request).attachment_max_bytes})


@router.post(
    "/cis/{ci_id}/attachments",
    operation_id="add_attachment",
    status_code=201,
    responses=_FILE_ERRORS,
    openapi_extra=_FILE_BODY,
)
async def add_attachment(
    ci_id: uuid.UUID,
    request: Request,
    name: Annotated[str, Query(min_length=1, max_length=255, description="The file name, without a path")],
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Attachment:
    """Add a file to an item: the raw file is the body. Needs the right to change the item. At most 10 MiB (or the
    limit of the deployment) and 50 files per item. Programs and scripts are refused. With a virus scan set up, the
    file is scanned first: refused (422) when a virus is found, and not stored (503) when the scan does not answer."""
    settings = _settings(request)
    file_name = _file_name(name)
    data = await _read_file(request, settings.attachment_max_bytes)
    if not data:
        raise _refuse(request, "refused_type", status.HTTP_422_UNPROCESSABLE_CONTENT, "the file is empty")
    if sniff.is_executable(data):
        raise _refuse(
            request, "refused_type", status.HTTP_422_UNPROCESSABLE_CONTENT, "programs and scripts are refused"
        )
    media_type = sniff.media_type(data)
    telemetry: Telemetry = request.app.state.telemetry
    try:
        state = await scan.scan(
            data,
            settings.clamd_address,
            settings.clamd_timeout_ms / 1000,
            telemetry.tracer_provider.get_tracer("cairn.collab"),
        )
    except scan.Infected as exc:
        raise _refuse(request, "infected", status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except scan.ScanFailed as exc:
        raise _refuse(
            request,
            "scan_error",
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "the virus scan did not answer: nothing was stored, try again later",
        ) from exc
    params = {
        "ci": ci_id,
        "name": file_name,
        "media_type": media_type,
        "scan_state": state,
        "sha256": hashlib.sha256(data).hexdigest(),
        "data": data,
    }
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("add attachment", store.ADD_ATTACHMENT, params)
    found = Attachment.model_validate(_found(row, "configuration item"))
    _uploaded(request, "stored", found.size_bytes)
    return found


@router.get(
    "/attachments/content",
    operation_id="attachment_content",
    response_class=Response,
    responses={
        200: {
            "description": "The file, always as an attachment",
            "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        },
        404: {"description": "No such file, a removed one, or one you may not read"},
    },
)
async def attachment_content(
    request: Request, file_id: Annotated[uuid.UUID, Query(alias="id", description="The id of the file")]
) -> Response:
    """Download a file. Always as an attachment, never shown in the page, also an image or a PDF; the type is the one
    found at the upload, or `application/octet-stream`. In the log of API calls, as every file download, with the id of
    the file and of its item."""
    keep_in_api_log(request)
    refer_in_api_log(request, attachment_id=file_id)  # the id is in the query string, which the log never keeps
    async with session(request) as s:
        row = await s.fetch_row("attachment content", store.ATTACHMENT_CONTENT, {"id": file_id})
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "file not found")
    meta, data = row
    found = Attachment.model_validate(meta)
    refer_in_api_log(request, ci_id=found.ci_id)  # its item, once the row is read (a file you may read)
    if not isinstance(data, bytes):
        raise TypeError("expected the bytes of the file")
    media_type = found.media_type if found.media_type in sniff.MEDIA_TYPES else sniff.OTHER
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(found.file_name, safe='')}",
        **_DOWNLOAD_HEADERS,
    }
    return Response(content=data, media_type=media_type, headers=headers)


@router.delete(
    "/attachments/{attachment_id}",
    operation_id="remove_attachment",
    status_code=204,
    responses={
        403: _FILE_ERRORS[403],
        404: {"description": "No such file, a removed one, or one you may not read"},
        422: {"description": "The item is deleted"},
    },
)
async def remove_attachment(
    attachment_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Remove a file: it is no longer listed nor downloaded; who removed it and when stay, and its content is deleted
    30 days later. Needs the right to change its item."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _found(await s.fetch("remove attachment", store.REMOVE_ATTACHMENT, {"id": attachment_id}), "file")
    return Response(status_code=204)


# --- Ticket links (phase 7 step 3, ADR 0069) -------------------------------------------------------------------------

router.include_router(tickets_router)
