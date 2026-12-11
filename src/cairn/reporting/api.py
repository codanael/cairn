"""Public interface of the reporting module: saved searches and favourites (roadmap 6.3, phase 6 step 6, ADR 0055).

`GET /saved-queries` (mine and those shared with me), `POST /saved-queries`, `GET`, `PATCH` and `DELETE
/saved-queries/{code}`, `GET /saved-queries/{code}/items` (run it: a page of its items), `GET
/saved-queries/{code}/export` (export by URL, with a bearer token) and `PUT`, `DELETE /saved-queries/{code}/favourite`.

A saved search is a definition, not data: running or exporting it runs the filter engine of the cmdb module as the
caller, so each caller gets the items they may read. Every role may save private searches and set stars (they are the
person's own settings); the database checks the owner and the rights of sharing (CMD03, 403). Writes of these settings
carry the mark `OWN_SETTINGS`, so the read-only roles pass the role check; they stay in the log of API calls. The
export by URL carries `LOGGED_GET`: the log keeps who exported which search, and when.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from cairn.auth.api import LOGGED_GET, OWN_SETTINGS, identity
from cairn.cmdb.api import (
    EXPORT_MAX_ROWS,
    EXPORT_RESPONSES,
    Actor,
    Origin,
    Reason,
    SearchPage,
    SearchQuery,
    Ticket,
    change_of,
    export_file,
    export_options,
    json_param,
    search_time_limit,
    session,
    texts_ok,
)
from cairn.reporting import store

__all__ = ["router"]

router = APIRouter(tags=["reporting"])

CODE_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"
Code = Annotated[
    str,
    Path(max_length=80, pattern=CODE_PATTERN, description="The code of the saved search, e.g. `linux-servers`"),
]
Visibility = Literal["private", "organization", "everyone"]

_NOT_FOUND = "No such saved search, or one you may not open"
_ERRORS: dict[int | str, dict[str, object]] = {
    403: {
        "description": "Only the owner or an administrator changes a saved search; sharing with an organization needs "
        "a role that may write and write access to it; sharing with everyone needs an administrator"
    },
    404: {"description": _NOT_FOUND},
    422: {"description": "A name, a query or an organization that is not valid (the message says why)"},
}
_SAVE_ERRORS = {k: v for k, v in _ERRORS.items() if k != 404}
_RUN_ERRORS: dict[int | str, dict[str, object]] = {
    404: {"description": _NOT_FOUND},
    422: {"description": "The search needs a fix: it names what the data model no longer has (the message says what)"},
    503: {"description": "The search takes too long: add a class or a condition"},
}
_PLAIN_TEXT = r"^[^\x00-\x1f\x7f]*$"


def _texts(value: str | None) -> str | None:
    if value is not None and not texts_ok(value):
        raise ValueError("a text holds a NUL character or a broken Unicode character")
    return value


class SavedQueryIn(BaseModel):
    """A search to save: its name, the query, and who sees it."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200, pattern=_PLAIN_TEXT)
    description: str | None = Field(default=None, max_length=2000)
    query: SearchQuery
    visibility: Visibility = Field(
        default="private",
        description="private: only you; organization: the people who read `organization_id` (needs a role that may "
        "write and write access to it); everyone: every user (needs an administrator)",
    )
    organization_id: uuid.UUID | None = Field(default=None, description="For visibility `organization` only")

    _check_texts = field_validator("name", "description")(_texts)

    @model_validator(mode="after")
    def organization(self) -> SavedQueryIn:
        if (self.visibility == "organization") != (self.organization_id is not None):
            raise ValueError("give organization_id with visibility organization, and only then")
        if not self.name.strip():
            raise ValueError("the name is blank")
        return self


class SavedQueryPatch(BaseModel):
    """The fields to change; the others stay. `row_version` refuses the change when the search changed since."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200, pattern=_PLAIN_TEXT)
    description: str | None = Field(default=None, max_length=2000)
    query: SearchQuery | None = None
    visibility: Visibility | None = None
    organization_id: uuid.UUID | None = Field(
        default=None, description="With visibility `organization` (given now, or already)"
    )
    row_version: int | None = Field(default=None, ge=1)

    _check_texts = field_validator("name", "description")(_texts)

    @model_validator(mode="after")
    def consistent(self) -> SavedQueryPatch:
        if self.organization_id is not None and self.visibility not in (None, "organization"):
            raise ValueError("organization_id goes with visibility organization only")
        for name in ("name", "query", "visibility"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        if self.name is not None and not self.name.strip():
            raise ValueError("the name is blank")
        return self

    def changes(self) -> dict[str, object]:
        out: dict[str, object] = {}
        for name in ("name", "description", "visibility", "organization_id"):
            if name in self.model_fields_set:
                value = getattr(self, name)
                out[name] = None if value is None else str(value)
        if self.query is not None:
            out["query"] = self.query.document()
        return out


class SharedWith(BaseModel):
    id: uuid.UUID
    name: str | None = Field(description="Null when you may not read the organization")


class SavedQuery(BaseModel):
    code: str = Field(description="Its address: `/saved-queries/{code}`. Never changes")
    name: str
    description: str | None
    query: dict[str, JsonValue] = Field(description="The query, as for `POST /search/cis`")
    class_: str | None = Field(alias="class", description="The class of the query; null for every class")
    owner_name: str = Field(description="Who saved it")
    mine: bool = Field(description="You saved it")
    may_change: bool = Field(description="You may change and delete it (the owner, or an administrator)")
    visibility: Visibility
    organization: SharedWith | None = Field(description="With visibility `organization`: shared with them")
    favourite: bool = Field(description="It has your star")
    needs_fix: bool = Field(description="The query names what the data model no longer has: it does not run")
    problem: str | None = Field(description="What needs a fix, in words")
    row_version: int
    created_at: datetime
    updated_at: datetime
    updated_by: str


class SavedQueryList(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[SavedQuery]


class SavedQueryPage(SearchPage):
    """A page of the items of a saved search, as `POST /search/cis` gives it, among the items you may read."""

    code: str
    name: str


class Favourite(BaseModel):
    favourite: bool = Field(description="The search has your star now")


def _me(request: Request) -> str | None:
    """The caller as the owner of searches and stars: the Keycloak subject; None with sign-in off (no identity:
    every search is visible and may be changed, as every item)."""
    return identity(request).subject


def _found(row: object | None) -> object:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "saved search not found")
    return row


@router.get("/saved-queries", operation_id="list_saved_queries")
async def list_saved_queries(
    request: Request,
    favourites: Annotated[bool, Query(description="Only the searches with your star, in their order")] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> SavedQueryList:
    """Your saved searches and those shared with you: favourites first, then by name. A search that names what the
    data model no longer has is marked `needs_fix`."""
    params = {"me": _me(request), "favourites": favourites, "limit": limit, "offset": offset}
    async with session(request) as s:
        row = await s.fetch("list saved queries", store.SAVED_QUERIES, params)
    return SavedQueryList.model_validate(row)


@router.post(
    "/saved-queries",
    operation_id="save_query",
    status_code=201,
    responses=_SAVE_ERRORS,
    openapi_extra=dict(OWN_SETTINGS),
)
async def save_query(
    body: SavedQueryIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> SavedQuery:
    """Save a search. The server makes its code from the name (`linux-servers`, then `linux-servers-2`). Every role
    may save a private search; the query must run on the data model of today."""
    document = body.query.document()
    if not texts_ok(document):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a text of the query holds a NUL character")
    params = {
        "name": body.name.strip(),
        "description": body.description,
        "query": json_param(document),
        "visibility": body.visibility,
        "organization": body.organization_id,
    }
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("save query", store.SAVE_QUERY, params)
    return SavedQuery.model_validate(row)


@router.get("/saved-queries/{code}", operation_id="get_saved_query", responses={404: _ERRORS[404]})
async def get_saved_query(code: Code, request: Request) -> SavedQuery:
    """One saved search: yours, one shared with you, or any for an administrator."""
    async with session(request) as s:
        row = await s.fetch("get saved query", store.SAVED_QUERY, {"code": code, "me": _me(request)})
    return SavedQuery.model_validate(_found(row))


@router.patch(
    "/saved-queries/{code}",
    operation_id="update_saved_query",
    responses={**_ERRORS, 409: {"description": "The search changed since `row_version`: read it again"}},
    openapi_extra=dict(OWN_SETTINGS),
)
async def update_saved_query(
    code: Code,
    body: SavedQueryPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> SavedQuery:
    """Change the name, the description, the query or who sees a search. Only its owner or an administrator."""
    changes = body.changes()
    if not texts_ok(changes):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a text of the query holds a NUL character")
    params = {"code": code, "me": _me(request), "changes": json_param(changes), "row_version": body.row_version}
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update saved query", store.UPDATE_QUERY, params)
    if isinstance(row, dict) and row.get("stale") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the saved search changed since you read it: read it again")
    return SavedQuery.model_validate(_found(row))


@router.delete(
    "/saved-queries/{code}",
    operation_id="delete_saved_query",
    status_code=204,
    responses={k: v for k, v in _ERRORS.items() if k != 422},
    openapi_extra=dict(OWN_SETTINGS),
)
async def delete_saved_query(
    code: Code,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Delete a search, and the stars people gave it. Only its owner or an administrator."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _found(await s.fetch("delete saved query", store.DELETE_QUERY, {"code": code, "me": _me(request)}))
    return Response(status_code=204)


@router.get("/saved-queries/{code}/items", operation_id="run_saved_query", responses=_RUN_ERRORS)
async def run_saved_query(
    code: Code,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> SavedQueryPage:
    """Run a saved search: a page of the items that match it now, among those you may read (one statement reads the
    search and runs it as you). Two people who open the same shared search see different items, each their own."""
    params = {"code": code, "me": _me(request), "limit": limit, "offset": offset}
    async with session(request, time_limit=search_time_limit(request)) as s:
        row = await s.fetch("run saved query", store.RUN_QUERY, params)
    return SavedQueryPage.model_validate(_found(row))


@router.get(
    "/saved-queries/{code}/export",
    operation_id="export_saved_query",
    responses={**EXPORT_RESPONSES, 404: {"description": _NOT_FOUND}},
    response_class=StreamingResponse,
    openapi_extra=dict(LOGGED_GET),
)
async def export_saved_query(
    code: Code,
    request: Request,
    file_format: Annotated[
        Literal["csv", "xlsx"], Query(alias="format", description="csv (default) or xlsx (Excel)")
    ] = "csv",
    separator: Annotated[
        Literal["comma", "semicolon"],
        Query(description="CSV only: comma (default) or semicolon (Excel in French)"),
    ] = "comma",
    headers: Annotated[
        Literal["codes", "labels"],
        Query(description="codes (default): the column names of the CSV import; labels: the labels people read"),
    ] = "codes",
    raw: Annotated[
        bool, Query(description="CSV only: true leaves cells that start with =, +, - or @ as they are (for scripts)")
    ] = False,
) -> StreamingResponse:
    """The items of a saved search as a CSV or an Excel file, among the items you may read, as `POST /exports/cis`
    gives them (ADR 0054): export by URL, for a script or a spreadsheet, with a bearer token (a person's or a machine
    client's); there are no links with a secret. The log of API calls keeps who exported which search, and when."""
    options = export_options(file_format, separator, headers, raw)
    params = {"code": code, "me": _me(request), "max": EXPORT_MAX_ROWS}
    name = f"cairn-{code}-{datetime.now(UTC).date().isoformat()}.{file_format}"
    return await export_file(request, "export saved query", store.QUERY_ROWS, params, options, name)


async def _favourite(request: Request, code: str, on: bool, change_headers: tuple[str | None, ...]) -> Favourite:
    actor, reason, ticket, origin = change_headers
    async with session(request, change_of(request, actor, reason, ticket, origin)) as s:
        row = await s.fetch("set favourite", store.SET_FAVOURITE, {"code": code, "me": _me(request), "on": on})
    return Favourite(favourite=bool(_found(row)))


@router.put(
    "/saved-queries/{code}/favourite",
    operation_id="add_favourite",
    responses={404: _ERRORS[404]},
    openapi_extra=dict(OWN_SETTINGS),
)
async def add_favourite(
    code: Code,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Favourite:
    """Star a saved search (yours or one shared with you): it shows under "My searches"."""
    return await _favourite(request, code, True, (x_actor, x_reason, x_ticket, x_origin))


@router.delete(
    "/saved-queries/{code}/favourite",
    operation_id="remove_favourite",
    responses={404: _ERRORS[404]},
    openapi_extra=dict(OWN_SETTINGS),
)
async def remove_favourite(
    code: Code,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Favourite:
    """Remove your star from a saved search."""
    return await _favourite(request, code, False, (x_actor, x_reason, x_ticket, x_origin))
