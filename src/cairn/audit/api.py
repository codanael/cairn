"""Public interface of the audit module: the log of API calls (roadmap 1.4, ADR 0014).

`ApiLog` and `ApiLogMiddleware` note every write call and every refused call and write them after the response;
`router` serves `GET /audit/calls` to administrators and the RSSI. The retention job is in `cairn.audit.jobs`.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, HTTPException, Query, Request, status
from psycopg_pool import PoolTimeout
from pydantic import AwareDatetime, BaseModel, Field

from cairn.audit import store
from cairn.audit.log import ApiLog, ApiLogMiddleware
from cairn.auth.api import identity
from cairn.db import http_error

__all__ = ["READER_ROLES", "ApiLog", "ApiLogMiddleware", "router"]

# Who may read the log (sign-in on). With sign-in off, everyone may, as for every other route.
READER_ROLES = frozenset({"admin", "rssi"})

router = APIRouter(tags=["audit"])


class ApiCall(BaseModel):
    """One write call or refused call. Never the body, the token or the query string."""

    id: int
    at: datetime = Field(description="When the call came in")
    method: Literal["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"]
    route: str = Field(description="The route template, e.g. `/cis/{ci_id}`")
    path_params: dict[str, str] = Field(description="The values of the route's parameters, e.g. `ci_id`")
    status: int = Field(description="The HTTP status of the answer")
    actor: str | None = Field(
        description="The user (or machine client) of the token, or the declared `X-Actor` with sign-in off; null "
        "when the token was refused"
    )
    actor_subject: str | None = Field(description="Keycloak subject of the actor; null with sign-in off")
    roles: list[str] = Field(description="Cairn's roles of the caller, sorted")
    origin: Literal["ui", "api"] = Field(description="`ui` when the web UI made the call")
    client_id: str | None = Field(description="The client the token was issued to (`azp`)")
    request_id: uuid.UUID = Field(description="Also the `request_id` of the change set the call wrote")
    trace_id: str | None = Field(description="The OpenTelemetry trace of the call")
    duration_ms: int
    change_set_id: int | None = Field(description="The change set the call wrote, when it wrote one")


class ApiCallPage(BaseModel):
    items: list[ApiCall] = Field(description="Newest first")
    limit: int
    offset: int
    more: bool = Field(description="True when older calls match too: ask again with `offset` + `limit`")


_FORBIDDEN = "only an administrator or the RSSI can read the log of API calls"


def _check_reader(request: Request) -> None:
    who = identity(request)
    if who.mode == "oidc" and not who.roles & READER_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, _FORBIDDEN)


@asynccontextmanager
async def _db(request: Request) -> AsyncIterator[store.Db]:
    """The statement runner of this app. Database errors become HTTP answers as in the other modules."""
    try:
        yield store.Db(request.app.state.pool, request.app.state.telemetry)
    except (PoolTimeout, psycopg.Error) as exc:
        answer = http_error(exc)
        if answer is None:
            raise
        raise answer from exc


@router.get("/audit/calls", operation_id="list_api_calls", responses={403: {"description": _FORBIDDEN}})
async def list_api_calls(
    request: Request,
    actor: Annotated[str | None, Query(max_length=200, description="Only the calls of this actor")] = None,
    status_: Annotated[
        list[Annotated[int, Field(ge=100, le=599)]] | None,
        Query(alias="status", max_length=20, description="Only these statuses (repeat it: `status=401&status=403`)"),
    ] = None,
    route: Annotated[
        str | None, Query(max_length=200, description="Only this route template, e.g. `/cis/{ci_id}`")
    ] = None,
    ci_id: Annotated[
        uuid.UUID | None, Query(description="Only the calls whose address names this item (`ci_id`)")
    ] = None,
    since: Annotated[AwareDatetime | None, Query(alias="from", description="From this time on (included)")] = None,
    until: Annotated[AwareDatetime | None, Query(alias="to", description="Before this time (excluded)")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> ApiCallPage:
    """Write calls and refused calls, newest first (administrators and the RSSI only)."""
    _check_reader(request)
    async with _db(request) as db:
        query, params = store.list_calls(
            actor=actor or None,
            statuses=status_ or None,
            route=route or None,
            ci_id=str(ci_id) if ci_id else None,  # lower case; the store lowers the address too
            since=since,
            until=until,
            limit=limit,
            offset=offset,
        )
        row = await db.fetch("list api calls", query, params)
    return ApiCallPage.model_validate(row)
