"""Public interface of the reporting module: saved searches and favourites (roadmap 6.3, phase 6 step 6, ADR 0055),
and data quality rules (roadmap 6.4, phase 6 step 7, ADR 0058).

`GET /saved-queries` (mine and those shared with me), `POST /saved-queries`, `GET`, `PATCH` and `DELETE
/saved-queries/{code}`, `GET /saved-queries/{code}/items` (run it: a page of its items), `GET
/saved-queries/{code}/export` (export by URL, with a bearer token) and `PUT`, `DELETE /saved-queries/{code}/favourite`.

A saved search is a definition, not data: running or exporting it runs the filter engine of the cmdb module as the
caller, so each caller gets the items they may read. Every role may save private searches and set stars (they are the
person's own settings); the database checks the owner and the rights of sharing (CMD03, 403). Writes of these settings
carry the mark `OWN_SETTINGS`, so the read-only roles pass the role check; they stay in the log of API calls. The
export by URL carries `LOGGED_GET`: the log keeps who exported which search, and when.

Data quality: `GET /quality-rules` (every rule with its counts), `POST /quality-rules`, `GET`, `PATCH` and `DELETE
/quality-rules/{code}`, `POST /quality-rules/run` (run now), `GET /quality/summary` and `GET /quality/runs`. Every role
reads the rules; only an administrator writes them or runs them now (the database checks it: CMD03, 403). The rules run
in the worker on the whole CMDB (`cairn.reporting.jobs`); the counts each caller reads are those of the items they may
read.

Data quality screens (phase 6 step 8): `GET /quality-rules/{code}/items` (the error list of a rule, a page at a time),
`GET /quality-rules/{code}/export` (the same list as a CSV or an Excel file, with the limits of every export and in the
log of API calls) and `GET /cis/{ci_id}/quality` (the rules an item breaks). All three read as the caller: a unit sees
only its own findings.

Dashboards (phase 6 step 11, ADR 0059): `GET /dashboards` (mine and those shared with me), `GET /dashboards/{code}` (the
definition) and `GET /dashboards/{code}/data` (the numbers of every widget). A dashboard is a list of widgets over
queries of the filter engine: one statement computes every widget as the caller, so two people who open the same shared
dashboard see different numbers, each those of the items they may read. A widget that does not run (it names what the
data model no longer has) gives its message and `needs_fix`; the others still show.

The dashboard editor (phase 6 step 12): `POST /dashboards`, `PATCH` and `DELETE /dashboards/{code}`, `POST
/dashboards/preview` (the numbers of widgets that are not saved yet, as the caller; it writes nothing) and `PUT`,
`DELETE /dashboards/{code}/favourite`. Every role may make private dashboards and stars; the triggers of the database
check the owner and the rights of sharing (CMD03, 403) and that each widget runs (CMD01, 422). These calls carry the
mark `OWN_DASHBOARDS`, so the read-only roles pass the role check; they stay in the log of API calls.

Home of the Editor profile (UX plan step U7): `GET /home/attention` ("Needs your action": counts and the items that
need the caller, with why) and `GET /home/changes` (the newest changes to the caller's items). The caller's items are
those of the search "My items" of Home: their person or one of their teams is the owner, the business owner, the
technical owner or the support team. Each is one statement, as the caller: row level security keeps the items, the
exposures, the findings and the versions of other units out.

Home of Data care (UX plan step U15): `GET /home/todo`, the "To do" counts (runs that need a person, records to
review, records to link, possible duplicates, data quality errors), each the number of the page that lists them, in
one statement, as the caller.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from cairn.auth.api import LOGGED_GET, OWN_DASHBOARDS, OWN_SETTINGS, identity
from cairn.cmdb.api import (
    EXPORT_MAX_ROWS,
    EXPORT_RESPONSES,
    Actor,
    Condition,
    Criticality,
    OrganizationScope,
    Origin,
    Reason,
    SearchItem,
    SearchPage,
    SearchQuery,
    Ticket,
    TimeLimit,
    change_of,
    export_file,
    export_options,
    json_array_param,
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
    """Star a saved search (yours or one shared with you): it shows under "Starred searches" on Home."""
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


# --- Data quality rules (phase 6 step 7, ADR 0058) -------------------------------------------------------------------

Severity = Literal["low", "medium", "high"]
TestFinds = Literal["errors", "valid"]
RuleCode = Annotated[
    str,
    Path(
        max_length=80,
        pattern=CODE_PATTERN,
        description="The code of the data quality rule, e.g. `server-without-location`",
    ),
]
QualityOrganization = Annotated[
    uuid.UUID | None,
    Query(description="Only the counts of the items of this organization (among the organizations you may read)"),
]
FindingOrganizationFilter = Annotated[
    uuid.UUID | None,
    Query(description="Only the findings of this organization (among the organizations you may read)"),
]
QualitySubOrganizations = Annotated[
    bool, Query(description="With `organization`: also the organizations below it, at any depth")
]

_RULE_NOT_FOUND = "No such data quality rule"
_RULE_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Only an administrator creates, changes or deletes a data quality rule"},
    404: {"description": _RULE_NOT_FOUND},
    422: {"description": "A scope or a test that the filter engine refuses (the message says what and where)"},
}
_SCOPE_DESCRIPTION = (
    "The items the rule checks: a query of the filter engine as for `POST /search/cis`, without `columns` and `sort`"
)
_TEST_DESCRIPTION = "A filter of the filter engine (a condition), applied to the items of the scope"
_TEST_FINDS_DESCRIPTION = (
    "errors: the items of the scope that match the test are wrong; valid: the items of the scope that do not match "
    "it are wrong (an item without the field does not match)"
)


def _scope_document(scope: SearchQuery) -> dict[str, JsonValue]:
    if scope.columns is not None or scope.sort is not None:
        raise ValueError("the scope of a rule has no columns and no sort order")
    if scope.at is not None:
        raise ValueError("the scope of a rule checks the items of today: it has no date (at)")
    return scope.document()


class QualityRuleIn(BaseModel):
    """A new data quality rule."""

    model_config = ConfigDict(extra="forbid")
    code: str = Field(max_length=80, pattern=CODE_PATTERN, description="Its address: `/quality-rules/{code}`")
    name: str = Field(min_length=1, max_length=200, pattern=_PLAIN_TEXT)
    description: str | None = Field(default=None, max_length=2000, description="What is wrong and how to fix it")
    category: str = Field(default="other", min_length=1, max_length=50, pattern=_PLAIN_TEXT)
    scope: SearchQuery = Field(description=_SCOPE_DESCRIPTION)
    test: Condition = Field(description=_TEST_DESCRIPTION)
    test_finds: TestFinds = Field(default="errors", description=_TEST_FINDS_DESCRIPTION)
    severity: Severity = Field(default="medium", description="Only for sorting")
    enabled: bool = True

    _check_texts = field_validator("name", "description", "category")(_texts)

    @model_validator(mode="after")
    def shape(self) -> QualityRuleIn:
        _scope_document(self.scope)
        if not self.name.strip() or not self.category.strip():
            raise ValueError("the name or the category is blank")
        return self

    def document(self) -> dict[str, object]:
        out: dict[str, object] = self.model_dump(mode="json", by_alias=True, exclude_unset=True)
        out["scope"] = _scope_document(self.scope)
        out["name"] = self.name.strip()
        return out


class QualityRulePatch(BaseModel):
    """The fields to change; the others stay. `row_version` refuses the change when the rule changed since."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200, pattern=_PLAIN_TEXT)
    description: str | None = Field(default=None, max_length=2000)
    category: str | None = Field(default=None, min_length=1, max_length=50, pattern=_PLAIN_TEXT)
    scope: SearchQuery | None = Field(default=None, description=_SCOPE_DESCRIPTION)
    test: Condition | None = Field(default=None, description=_TEST_DESCRIPTION)
    test_finds: TestFinds | None = Field(default=None, description=_TEST_FINDS_DESCRIPTION)
    severity: Severity | None = None
    enabled: bool | None = Field(default=None, description="False: the rule no longer runs, and its findings go")
    row_version: int | None = Field(default=None, ge=1)

    _check_texts = field_validator("name", "description", "category")(_texts)

    @model_validator(mode="after")
    def consistent(self) -> QualityRulePatch:
        for name in ("name", "category", "scope", "test", "test_finds", "severity", "enabled"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        if self.scope is not None:
            _scope_document(self.scope)
        if (self.name is not None and not self.name.strip()) or (
            self.category is not None and not self.category.strip()
        ):
            raise ValueError("the name or the category is blank")
        return self

    def changes(self) -> dict[str, object]:
        dumped = self.model_dump(mode="json", by_alias=True, exclude_unset=True)
        out: dict[str, object] = {k: v for k, v in dumped.items() if k != "row_version"}
        if self.scope is not None:
            out["scope"] = _scope_document(self.scope)
        if self.name is not None:
            out["name"] = self.name.strip()
        return out


class QualityRule(BaseModel):
    code: str = Field(description="Its address: `/quality-rules/{code}`. Never changes")
    name: str
    description: str | None = Field(description="What is wrong and how to fix the item")
    category: str
    scope: dict[str, JsonValue] = Field(description=_SCOPE_DESCRIPTION)
    test: dict[str, JsonValue] = Field(description=_TEST_DESCRIPTION)
    test_finds: TestFinds = Field(description=_TEST_FINDS_DESCRIPTION)
    severity: Severity
    enabled: bool
    state: Literal["ok", "broken"] = Field(description="broken: the last run could not run the rule (see `problem`)")
    problem: str | None = Field(description="Why the rule is broken, in words")
    checked: int | None = Field(
        description="Items the rule checked at the last run, among those you may read; null before the first run"
    )
    errors: int | None = Field(description="Of them, the items in error")
    percent: float | None = Field(description="errors / checked in percent, one decimal; null when nothing was checked")
    row_version: int
    created_at: datetime
    updated_at: datetime
    updated_by: str


class QualityRuleList(BaseModel):
    day: str | None = Field(description="The day (UTC, YYYY-MM-DD) of the last run, whose counts are shown")
    items: list[QualityRule] = Field(description="Every rule, by category and name")


class QualityRunQueued(BaseModel):
    job_id: int = Field(description="The job of the run (see `GET /jobs`)")
    queued_already: bool = Field(description="A run was waiting already: no other job was added")


class QualityDay(BaseModel):
    day: str = Field(description="A day (UTC, YYYY-MM-DD) with a run")
    checked: int
    errors: int


class QualityRuleSummary(BaseModel):
    code: str
    name: str
    category: str
    severity: Severity
    enabled: bool
    state: Literal["ok", "broken"]
    checked: int | None
    errors: int | None
    percent: float | None
    trend: list[QualityDay] = Field(description="With `days`: the counts of each day with a run, oldest first")


class QualityOrganizationSummary(BaseModel):
    id: uuid.UUID
    name: str | None = Field(description="Null when you may not read the organization")
    checked: int
    errors: int
    percent: float | None


class QualityRunInfo(BaseModel):
    id: int
    state: Literal["running", "done", "stopped"] = Field(
        description="running, done, or stopped (its job ended before the run did)"
    )
    started_at: datetime
    finished_at: datetime | None
    rules: int = Field(description="The rules that were on at the start")
    broken: int | None = Field(description="The rules that are broken at the end; null while it runs")


class QualitySummary(BaseModel):
    day: str | None = Field(description="The day (UTC) of the last run, whose counts are shown; null before it")
    last_run: QualityRunInfo | None
    checked: int = Field(description="Item checks of that day: an item counts once per rule that checks it")
    errors: int = Field(description="Of them, the checks in error")
    rules: list[QualityRuleSummary]
    organizations: list[QualityOrganizationSummary] | None = Field(
        description="With `group=organization`: the counts per organization, most errors first"
    )
    trend: list[QualityDay] = Field(description="With `days`: the counts of each day with a run, oldest first")


def _rule_found(row: object | None) -> object:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "data quality rule not found")
    return row


def _orgs(organization: uuid.UUID | None, subtree: bool, scope: list[uuid.UUID] | None) -> dict[str, object]:
    return {"organization": organization, "subtree": subtree, "scope": scope}


@router.get("/quality-rules", operation_id="list_quality_rules")
async def list_quality_rules(
    request: Request,
    organization: QualityOrganization = None,
    include_sub_organizations: QualitySubOrganizations = True,
    scope: OrganizationScope = None,
) -> QualityRuleList:
    """Every data quality rule, by category and name, with the items it checked and those in error at the last run,
    among the items you may read. Every role reads the rules."""
    async with session(request) as s:
        row = await s.fetch(
            "list quality rules", store.QUALITY_RULES, _orgs(organization, include_sub_organizations, scope)
        )
    return QualityRuleList.model_validate(row)


@router.post("/quality-rules", operation_id="create_quality_rule", status_code=201, responses={
    **{k: v for k, v in _RULE_ERRORS.items() if k != 404},
    409: {"description": "A rule with this code exists already"},
})  # fmt: skip
async def create_quality_rule(
    body: QualityRuleIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> QualityRule:
    """Create a data quality rule. Administrators only. The scope and the test must run on the data model of today;
    the rule runs at the next run (every night, or "Run now")."""
    document = body.document()
    if not texts_ok(document):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a text of the rule holds a NUL character")
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create quality rule", store.CREATE_QUALITY_RULE, {"rule": json_param(document)})
    return QualityRule.model_validate(row)


@router.post(
    "/quality-rules/run",
    operation_id="run_quality_rules",
    status_code=202,
    responses={403: {"description": "Only an administrator runs the data quality rules now"}},
)
async def run_quality_rules(
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> QualityRunQueued:
    """Run the data quality rules now: adds a job for the worker (or gives the one that waits already).
    Administrators only. `GET /quality/runs` shows when it is done."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("run quality rules", store.REQUEST_QUALITY_RUN)
    return QualityRunQueued.model_validate(row)


@router.get("/quality-rules/{code}", operation_id="get_quality_rule", responses={404: _RULE_ERRORS[404]})
async def get_quality_rule(
    code: RuleCode,
    request: Request,
    organization: QualityOrganization = None,
    include_sub_organizations: QualitySubOrganizations = True,
    scope: OrganizationScope = None,
) -> QualityRule:
    """One data quality rule, with its counts at the last run among the items you may read."""
    params = {"code": code, **_orgs(organization, include_sub_organizations, scope)}
    async with session(request) as s:
        row = await s.fetch("get quality rule", store.QUALITY_RULE, params)
    return QualityRule.model_validate(_rule_found(row))


@router.patch(
    "/quality-rules/{code}",
    operation_id="update_quality_rule",
    responses={**_RULE_ERRORS, 409: {"description": "The rule changed since `row_version`: read it again"}},
)
async def update_quality_rule(
    code: RuleCode,
    body: QualityRulePatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> QualityRule:
    """Change a data quality rule. Administrators only. A rule turned off, or whose scope or test changes, loses its
    findings until the next run."""
    changes = body.changes()
    if not texts_ok(changes):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a text of the rule holds a NUL character")
    params = {"code": code, "changes": json_param(changes), "row_version": body.row_version}
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update quality rule", store.UPDATE_QUALITY_RULE, params)
    if isinstance(row, dict) and row.get("stale") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the rule changed since you read it: read it again")
    return QualityRule.model_validate(_rule_found(row))


@router.delete(
    "/quality-rules/{code}",
    operation_id="delete_quality_rule",
    status_code=204,
    responses={k: v for k, v in _RULE_ERRORS.items() if k != 422},
)
async def delete_quality_rule(
    code: RuleCode,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Delete a data quality rule, with its findings and its daily counts. Administrators only. To keep its counts,
    turn it off instead (`enabled: false`)."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _rule_found(await s.fetch("delete quality rule", store.DELETE_QUALITY_RULE, {"code": code}))
    return Response(status_code=204)


@router.get("/quality/summary", operation_id="quality_summary")
async def quality_summary(
    request: Request,
    organization: QualityOrganization = None,
    include_sub_organizations: QualitySubOrganizations = True,
    scope: OrganizationScope = None,
    group: Annotated[
        Literal["rule", "organization"],
        Query(description="rule (default): counts per rule; organization: also the counts per organization"),
    ] = "rule",
    days: Annotated[
        int, Query(ge=0, le=3650, description="The trend: the counts of each day with a run in the last N days")
    ] = 0,
) -> QualitySummary:
    """The data quality at the last run, among the items you may read: the counts in total and per rule, per
    organization with `group=organization`, and the trend of the last `days` days."""
    params = {**_orgs(organization, include_sub_organizations, scope), "by_org": group == "organization", "days": days}
    async with session(request) as s:
        row = await s.fetch("quality summary", store.QUALITY_SUMMARY, params)
    return QualitySummary.model_validate(row)


@router.get("/quality/runs", operation_id="list_quality_runs")
async def list_quality_runs(request: Request, limit: Annotated[int, Query(ge=1, le=200)] = 20) -> list[QualityRunInfo]:
    """The last runs of the data quality rules, newest first: when, the rules run and broken. No count of items."""
    async with session(request) as s:
        row = await s.fetch("list quality runs", store.QUALITY_RUNS, {"limit": limit})
    if not isinstance(row, list):
        raise TypeError("expected a JSON array")
    return [QualityRunInfo.model_validate(v) for v in row]


# --- Data quality screens (phase 6 step 8, ADR 0058) -----------------------------------------------------------------


class FindingOrganization(BaseModel):
    id: uuid.UUID
    name: str | None = Field(description="Null when you may not read the organization")


class QualityFinding(BaseModel):
    """An item that breaks a rule."""

    id: uuid.UUID = Field(description="The item")
    name: str
    class_: str = Field(alias="class", description="The class code of the item")
    class_label: str
    lifecycle: str
    organization: FindingOrganization = Field(description="The organization of the item now")
    since: datetime = Field(description="When a run first found the item wrong")


class QualityFindingPage(BaseModel):
    """A page of the error list of a rule, among the items you may read, by name."""

    code: str
    name: str
    total: int
    limit: int
    offset: int
    items: list[QualityFinding]


class CiFinding(BaseModel):
    """A rule the item breaks."""

    code: str
    name: str
    description: str | None = Field(description="What is wrong and how to fix the item")
    category: str
    severity: Severity
    state: Literal["ok", "broken"]
    since: datetime = Field(description="When a run first found the item wrong")


class CiQuality(BaseModel):
    ci_id: uuid.UUID
    items: list[CiFinding] = Field(description="The rules the item breaks, the most severe first; empty when none")


@router.get(
    "/quality-rules/{code}/items",
    operation_id="quality_rule_items",
    responses={404: _RULE_ERRORS[404]},
)
async def quality_rule_items(
    code: RuleCode,
    request: Request,
    organization: FindingOrganizationFilter = None,
    include_sub_organizations: QualitySubOrganizations = True,
    scope: OrganizationScope = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> QualityFindingPage:
    """The error list of a rule: a page of the items that broke it at the last run, by name, with since when they are
    wrong. Only the items you may read (one statement, as you): a unit sees only its own findings."""
    params = {"code": code, **_orgs(organization, include_sub_organizations, scope), "limit": limit, "offset": offset}
    async with session(request) as s:
        row = await s.fetch("quality rule items", store.QUALITY_ITEMS, params)
    return QualityFindingPage.model_validate(_rule_found(row))


@router.get(
    "/quality-rules/{code}/export",
    operation_id="export_quality_rule",
    responses={**EXPORT_RESPONSES, 404: {"description": _RULE_NOT_FOUND}},
    response_class=StreamingResponse,
)
async def export_quality_rule(
    code: RuleCode,
    request: Request,
    organization: FindingOrganizationFilter = None,
    include_sub_organizations: QualitySubOrganizations = True,
    scope: OrganizationScope = None,
    file_format: Annotated[
        Literal["csv", "xlsx"], Query(alias="format", description="csv (default) or xlsx (Excel)")
    ] = "csv",
    separator: Annotated[
        Literal["comma", "semicolon"],
        Query(description="CSV only: comma (default) or semicolon (Excel in French)"),
    ] = "comma",
    headers: Annotated[
        Literal["codes", "labels"],
        Query(description="codes (default): name, class, organization, lifecycle, since, id; labels: for people"),
    ] = "codes",
    raw: Annotated[
        bool, Query(description="CSV only: true leaves cells that start with =, +, - or @ as they are (for scripts)")
    ] = False,
) -> StreamingResponse:
    """The error list of a rule as a CSV or an Excel file, among the items you may read: name, class, organization,
    lifecycle, since when it is wrong (UTC) and the id of the item. At most 100,000 items, with the limits of every
    export (ADR 0054). The log of API calls keeps who exported which rule, and when (not the content)."""
    options = export_options(file_format, separator, headers, raw)
    params = {"code": code, **_orgs(organization, include_sub_organizations, scope), "max": EXPORT_MAX_ROWS}
    name = f"cairn-quality-{code}-{datetime.now(UTC).date().isoformat()}.{file_format}"
    return await export_file(request, "export quality rule", store.QUALITY_ROWS, params, options, name)


@router.get("/cis/{ci_id}/quality", operation_id="ci_quality", responses={404: {"description": "No such CI"}})
async def ci_quality(ci_id: uuid.UUID, request: Request) -> CiQuality:
    """The data quality rules the item broke at the last run, the most severe first, with since when."""
    async with session(request) as s:
        row = await s.fetch("item quality", store.CI_QUALITY, {"ci": ci_id})
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "configuration item not found")
    return CiQuality.model_validate(row)


# --- Dashboards: data and view (phase 6 step 11, ADR 0059) ----------------------------------------------------------

DashboardCode = Annotated[
    str, Path(max_length=80, pattern=CODE_PATTERN, description="The code of the dashboard, e.g. `overview`")
]
_DASHBOARD_NOT_FOUND = "No such dashboard, or one you may not open"
_DASHBOARD_TOO_SLOW = "this dashboard takes too long; ask its owner to narrow the queries of its widgets"


class DashboardInfo(BaseModel):
    code: str = Field(description="Its address: `/dashboards/{code}`. Never changes")
    name: str
    description: str | None
    owner_name: str = Field(description="Who made it")
    mine: bool = Field(description="You made it")
    may_change: bool = Field(description="You may change and delete it (the owner, or an administrator)")
    visibility: Visibility
    organization: SharedWith | None = Field(description="With visibility `organization`: shared with them")
    favourite: bool = Field(default=False, description="It has your star")
    widget_count: int
    row_version: int
    created_at: datetime
    updated_at: datetime
    updated_by: str


class DashboardSummary(DashboardInfo):
    needs_fix: bool = Field(description="A widget does not run for you: it names what the data model no longer has")


class DashboardList(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[DashboardSummary]


class Widget(BaseModel):
    position: int = Field(description="Its place on the dashboard, from 0")
    title: str | None
    kind: str | None = Field(description="count, groups, list or quality")
    definition: JsonValue = Field(
        description="The widget as stored: `title`, `kind`; `query` (as for `POST /search/cis`) or `saved_query` (the "
        "code of a saved search); for groups `group_by`, `top` (1 to 20) and `chart` (bars or line); for a list `rows` "
        "(1 to 20); for quality `category`"
    )
    needs_fix: bool = Field(description="The widget does not run for you")
    problem: str | None = Field(description="What needs a fix, in words")


class Dashboard(DashboardInfo):
    widgets: list[Widget] = Field(description="In order")


class WidgetGroup(BaseModel):
    key: str | None = Field(
        description="The value: a code, an id (organization, model), `true` or `false`, or a month (YYYY-MM); null for "
        "the items with no value"
    )
    label: str | None = Field(description="For people; null for the items with no value, or a name you may not read")
    count: int


class QualityWidgetRule(BaseModel):
    code: str
    name: str
    category: str
    state: Literal["ok", "broken"]
    checked: int | None = Field(description="Items checked at the last run, among those you may read")
    errors: int | None = Field(description="Of them, the items in error")


class WidgetData(BaseModel):
    """The numbers of a widget, among the items you may read. A count: `total`. Groups: `total`, `field`, `label`,
    `by`, `top`, `groups`, `other` and `other_groups`. A list: `total`, `columns` and `items` (as `POST /search/cis`).
    Quality: `day` and `rules`."""

    total: int | None = Field(default=None, description="The items of the query")
    field: str | None = Field(default=None, description="Groups: the field of the groups")
    label: str | None = Field(default=None, description="Groups: the label of that field")
    by: Literal["value", "month"] | None = Field(default=None, description="Groups: by value, or by month for a date")
    top: int | None = Field(default=None, description="Groups: at most this many groups")
    groups: list[WidgetGroup] | None = Field(
        default=None, description="Groups: the largest first (for months, the latest ones, oldest first)"
    )
    other: int | None = Field(default=None, description="Groups: the items of the other groups")
    other_groups: int | None = Field(default=None, description="Groups: how many other groups")
    columns: list[str] | None = Field(default=None, description="List: the columns of the cells")
    items: list[SearchItem] | None = Field(default=None, description="List: the first items")
    day: str | None = Field(default=None, description="Quality: the day (UTC) of the last run; null before it")
    rules: list[QualityWidgetRule] | None = Field(default=None, description="Quality: most errors first")


class WidgetResult(Widget):
    data: WidgetData | None = Field(description="Null when the widget needs a fix")


class DashboardData(DashboardInfo):
    widgets: list[WidgetResult] = Field(description="In order, each with its numbers or its problem")


def _dashboard_found(row: object | None) -> object:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "dashboard not found")
    return row


@router.get("/dashboards", operation_id="list_dashboards")
async def list_dashboards(
    request: Request,
    favourites: Annotated[bool, Query(description="Only the dashboards with your star, in their order")] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> DashboardList:
    """Your dashboards and those shared with you: those with your star first, then by name. A dashboard with a widget
    that does not run for you is marked `needs_fix`."""
    params = {"me": _me(request), "favourites": favourites, "limit": limit, "offset": offset}
    async with session(request) as s:
        row = await s.fetch("list dashboards", store.DASHBOARDS, params)
    return DashboardList.model_validate(row)


@router.get("/dashboards/{code}", operation_id="get_dashboard", responses={404: {"description": _DASHBOARD_NOT_FOUND}})
async def get_dashboard(code: DashboardCode, request: Request) -> Dashboard:
    """The definition of a dashboard: its widgets in order, each with what needs a fix for you."""
    async with session(request) as s:
        row = await s.fetch("get dashboard", store.DASHBOARD, {"code": code, "me": _me(request)})
    return Dashboard.model_validate(_dashboard_found(row))


@router.get(
    "/dashboards/{code}/data",
    operation_id="dashboard_data",
    responses={
        404: {"description": _DASHBOARD_NOT_FOUND},
        503: {"description": "The dashboard takes too long: its queries need a class or a condition"},
    },
)
async def dashboard_data(code: DashboardCode, request: Request) -> DashboardData:
    """The numbers of every widget of a dashboard, computed now as you, in one statement: the counts, the groups and
    the rows of the items you may read. Two people who open the same shared dashboard see different numbers, each
    their own. A widget that does not run gives `needs_fix` and its problem; the others still show."""
    limit = TimeLimit(request.app.state.settings.dashboard_timeout_ms, _DASHBOARD_TOO_SLOW)
    async with session(request, time_limit=limit) as s:
        row = await s.fetch("dashboard data", store.DASHBOARD_DATA, {"code": code, "me": _me(request)})
    return DashboardData.model_validate(_dashboard_found(row))


# --- Dashboards: the editor (phase 6 step 12, ADR 0059) -------------------------------------------------------------

WidgetKind = Literal["count", "groups", "list", "quality"]
_DASHBOARD_ERRORS: dict[int | str, dict[str, object]] = {
    403: {
        "description": "Only the owner or an administrator changes a dashboard; sharing with an organization needs a "
        "role that may write and write access to it; sharing with everyone needs an administrator"
    },
    404: {"description": _DASHBOARD_NOT_FOUND},
    422: {"description": "A name, a widget or an organization that is not valid (the message says which and why)"},
}
_WIDGETS_DESCRIPTION = "At most 12 widgets, in order. Each must run on the data model of today, for you"


class WidgetIn(BaseModel):
    """A widget of a dashboard. `count`: `query` or `saved_query`. `groups`: the same, `group_by`, `top` and `chart`.
    `list`: the same and `rows`. `quality`: `category` only. The database checks that it runs, for you."""

    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200, pattern=_PLAIN_TEXT)
    kind: WidgetKind
    query: SearchQuery | None = Field(default=None, description="A query, as for `POST /search/cis`")
    saved_query: str | None = Field(
        default=None, max_length=80, pattern=CODE_PATTERN, description="The code of a saved search you may open"
    )
    group_by: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        description="Groups: the field of the groups: the class, the organization, a list value, the criticality, a "
        "yes or no, the product model or the operating system, or a date (by month)",
    )
    top: int | None = Field(default=None, ge=1, le=20, description="Groups: at most this many groups (default 10)")
    chart: Literal["bars", "line"] | None = Field(
        default=None, description="Groups: bars (default), or a line for a date by month"
    )
    rows: int | None = Field(default=None, ge=1, le=20, description="List: the first rows (default 10)")
    category: str | None = Field(
        default=None, min_length=1, max_length=50, pattern=_PLAIN_TEXT, description="Quality: only the rules of it"
    )

    _check_texts = field_validator("title", "category")(_texts)

    @model_validator(mode="after")
    def not_blank(self) -> WidgetIn:
        if not self.title.strip():
            raise ValueError("the title of a widget is blank")
        return self

    def document(self) -> dict[str, object]:
        out: dict[str, object] = self.model_dump(mode="json", exclude_none=True)
        out["title"] = self.title.strip()
        if self.query is not None:
            out["query"] = self.query.document()
        return out


def _widgets_document(widgets: list[WidgetIn]) -> list[dict[str, object]]:
    document = [w.document() for w in widgets]
    if not texts_ok(document):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a text of a widget holds a NUL character")
    return document


class DashboardIn(BaseModel):
    """A new dashboard: its name, its widgets, and who sees it."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200, pattern=_PLAIN_TEXT)
    description: str | None = Field(default=None, max_length=2000)
    widgets: list[WidgetIn] = Field(default_factory=list, max_length=12, description=_WIDGETS_DESCRIPTION)
    visibility: Visibility = Field(
        default="private",
        description="private: only you; organization: the people who read `organization_id` (needs a role that may "
        "write and write access to it); everyone: every user (needs an administrator)",
    )
    organization_id: uuid.UUID | None = Field(default=None, description="For visibility `organization` only")

    _check_texts = field_validator("name", "description")(_texts)

    @model_validator(mode="after")
    def organization(self) -> DashboardIn:
        if (self.visibility == "organization") != (self.organization_id is not None):
            raise ValueError("give organization_id with visibility organization, and only then")
        if not self.name.strip():
            raise ValueError("the name is blank")
        return self


class DashboardPatch(BaseModel):
    """The fields to change; the others stay. `widgets` replaces the whole list. `row_version` refuses the change when
    the dashboard changed since."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200, pattern=_PLAIN_TEXT)
    description: str | None = Field(default=None, max_length=2000)
    widgets: list[WidgetIn] | None = Field(default=None, max_length=12, description=_WIDGETS_DESCRIPTION)
    visibility: Visibility | None = None
    organization_id: uuid.UUID | None = Field(
        default=None, description="With visibility `organization` (given now, or already)"
    )
    row_version: int | None = Field(default=None, ge=1)

    _check_texts = field_validator("name", "description")(_texts)

    @model_validator(mode="after")
    def consistent(self) -> DashboardPatch:
        if self.organization_id is not None and self.visibility not in (None, "organization"):
            raise ValueError("organization_id goes with visibility organization only")
        for name in ("name", "widgets", "visibility"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        if self.name is not None and not self.name.strip():
            raise ValueError("the name is blank")
        return self

    def changes(self) -> dict[str, object]:
        out: dict[str, object] = {}
        for name in ("description", "visibility", "organization_id"):
            if name in self.model_fields_set:
                value = getattr(self, name)
                out[name] = None if value is None else str(value)
        if self.name is not None:
            out["name"] = self.name.strip()
        if self.widgets is not None:
            out["widgets"] = _widgets_document(self.widgets)
        return out


class DashboardPreviewIn(BaseModel):
    """Widgets to compute without saving them."""

    model_config = ConfigDict(extra="forbid")
    widgets: list[WidgetIn] = Field(min_length=1, max_length=12, description="At most 12 widgets, in order")


class DashboardPreview(BaseModel):
    widgets: list[WidgetResult] = Field(description="In order, each with its numbers or its problem")


class DashboardFavourite(BaseModel):
    favourite: bool = Field(description="The dashboard has your star now")


@router.post(
    "/dashboards",
    operation_id="create_dashboard",
    status_code=201,
    responses={k: v for k, v in _DASHBOARD_ERRORS.items() if k != 404},
    openapi_extra=dict(OWN_DASHBOARDS),
)
async def create_dashboard(
    body: DashboardIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Dashboard:
    """Make a dashboard. The server makes its code from the name (`servers`, then `servers-2`). Every role may make a
    private dashboard; each widget must run on the data model of today, for you."""
    params = {
        "name": body.name.strip(),
        "description": body.description,
        "widgets": json_array_param(_widgets_document(body.widgets)),
        "visibility": body.visibility,
        "organization": body.organization_id,
        "me": _me(request),
    }
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create dashboard", store.SAVE_DASHBOARD, params)
    return Dashboard.model_validate(row)


@router.post(
    "/dashboards/preview",
    operation_id="preview_dashboard",
    responses={
        422: {"description": "Widgets of a shape that is not valid"},
        503: {"description": "The widgets take too long: their queries need a class or a condition"},
    },
    openapi_extra=dict(OWN_DASHBOARDS),
)
async def preview_dashboard(body: DashboardPreviewIn, request: Request) -> DashboardPreview:
    """The numbers of widgets that are not saved yet, computed now as you, as `GET /dashboards/{code}/data` gives them:
    for the editor, before a save. A widget that does not run gives `needs_fix` and its problem. Writes nothing."""
    params = {"widgets": json_array_param(_widgets_document(body.widgets)), "me": _me(request)}
    limit = TimeLimit(request.app.state.settings.dashboard_timeout_ms, _DASHBOARD_TOO_SLOW)
    async with session(request, time_limit=limit) as s:
        row = await s.fetch("preview dashboard", store.PREVIEW_DASHBOARD, params)
    return DashboardPreview.model_validate(row)


@router.patch(
    "/dashboards/{code}",
    operation_id="update_dashboard",
    responses={**_DASHBOARD_ERRORS, 409: {"description": "The dashboard changed since `row_version`: read it again"}},
    openapi_extra=dict(OWN_DASHBOARDS),
)
async def update_dashboard(
    code: DashboardCode,
    body: DashboardPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Dashboard:
    """Change the name, the description, the widgets or who sees a dashboard. Only its owner or an administrator."""
    changes = body.changes()
    if not texts_ok(changes):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a text holds a NUL character")
    params = {"code": code, "me": _me(request), "changes": json_param(changes), "row_version": body.row_version}
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update dashboard", store.UPDATE_DASHBOARD, params)
    if isinstance(row, dict) and row.get("stale") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the dashboard changed since you read it: read it again")
    return Dashboard.model_validate(_dashboard_found(row))


@router.delete(
    "/dashboards/{code}",
    operation_id="delete_dashboard",
    status_code=204,
    responses={k: v for k, v in _DASHBOARD_ERRORS.items() if k != 422},
    openapi_extra=dict(OWN_DASHBOARDS),
)
async def delete_dashboard(
    code: DashboardCode,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Delete a dashboard, and the stars people gave it. Only its owner or an administrator."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _dashboard_found(await s.fetch("delete dashboard", store.DELETE_DASHBOARD, {"code": code, "me": _me(request)}))
    return Response(status_code=204)


async def _dashboard_star(
    request: Request, code: str, on: bool, change_headers: tuple[str | None, ...]
) -> DashboardFavourite:
    actor, reason, ticket, origin = change_headers
    params = {"code": code, "me": _me(request), "on": on}
    async with session(request, change_of(request, actor, reason, ticket, origin)) as s:
        row = await s.fetch("set dashboard favourite", store.SET_DASHBOARD_FAVOURITE, params)
    return DashboardFavourite(favourite=bool(_dashboard_found(row)))


@router.put(
    "/dashboards/{code}/favourite",
    operation_id="add_dashboard_favourite",
    responses={404: {"description": _DASHBOARD_NOT_FOUND}},
    openapi_extra=dict(OWN_DASHBOARDS),
)
async def add_dashboard_favourite(
    code: DashboardCode,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> DashboardFavourite:
    """Star a dashboard (yours or one shared with you): it shows first in the list, and under "Starred dashboards" on
    Home."""
    return await _dashboard_star(request, code, True, (x_actor, x_reason, x_ticket, x_origin))


@router.delete(
    "/dashboards/{code}/favourite",
    operation_id="remove_dashboard_favourite",
    responses={404: {"description": _DASHBOARD_NOT_FOUND}},
    openapi_extra=dict(OWN_DASHBOARDS),
)
async def remove_dashboard_favourite(
    code: DashboardCode,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> DashboardFavourite:
    """Remove your star from a dashboard."""
    return await _dashboard_star(request, code, False, (x_actor, x_reason, x_ticket, x_origin))


# --- Home of the Editor profile (UX plan step U7) --------------------------------------------------------------------

AttentionKind = Literal[
    "exploited_vulnerability",
    "critical_vulnerability",
    "end_of_support",
    "no_owner",
    "no_support_team",
    "no_criticality",
    "data_error",
]


class AttentionReason(BaseModel):
    """Why an item needs its owner."""

    kind: AttentionKind = Field(
        description="exploited_vulnerability: an open CVE of the CISA KEV list; critical_vulnerability: an open CVE of "
        "critical severity (both with no decision in force); end_of_support: its support has ended; no_owner, "
        "no_support_team: no contact with that role; no_criticality: an application or a business service with no "
        "criticality; data_error: it breaks a data quality rule"
    )
    detail: str | None = Field(
        description="The worst CVE, the product model whose support ended, or the most severe rule broken; null for a "
        "missing contact or criticality"
    )
    count: int = Field(description="How many: CVEs of this kind, or rules broken; 1 for the others")
    since: date = Field(
        description="Since when (UTC day): the CVE was found on the item, the support ended, the rule first found it "
        "wrong; for a missing contact or criticality, the day the item was created"
    )


class AttentionItem(BaseModel):
    id: uuid.UUID
    name: str
    class_: str = Field(alias="class", description="The class code of the item")
    class_label: str
    criticality: Criticality | None
    since: date = Field(description="The `since` of its first reason")
    reasons: list[AttentionReason] = Field(description="The most urgent first; at least one")


class HomeAttention(BaseModel):
    """What needs you on your items: the items where your person or one of your teams is the owner, the business
    owner, the technical owner or the support team (as the search "My items" of Home), among those you may read."""

    person: bool = Field(description="False when your sign-in is no person of Cairn (then nothing is yours)")
    items: int = Field(description="Your items (not retired or disposed)")
    vulnerable: int = Field(description="Of them, the items with an open vulnerability (not decided not affected)")
    ended: int = Field(description="Of them, the items past their end of support")
    data_errors: int = Field(description="Of them, the items that break a data quality rule at the last run")
    total: int = Field(description="Your items that need an action")
    limit: int
    rows: list[AttentionItem] = Field(description="The first of them: the most critical first, then the most urgent")


class ChangedField(BaseModel):
    code: str = Field(description="`name`, `lifecycle`, `attrs.<code>`...")
    label: str = Field(description="For people")


class HomeChange(BaseModel):
    ci_id: uuid.UUID
    name: str = Field(description="The name of the item now")
    class_label: str
    version: int
    op: Literal["I", "U", "D"] = Field(description="I: created; U: changed; D: deleted")
    at: datetime
    actor: str
    origin: Literal["ui", "api", "csv", "sync", "job"] | None = Field(
        description="ui, api, csv, sync or job; null for very old changes"
    )
    reason: str | None
    fields: list[ChangedField] = Field(description="For a change (U): the fields it changed; empty otherwise")


class HomeChanges(BaseModel):
    """The newest changes to your items (as "My items" of Home, retired ones too), newest first."""

    person: bool = Field(description="False when your sign-in is no person of Cairn (then nothing is yours)")
    limit: int
    items: list[HomeChange]


@router.get("/home/attention", operation_id="home_attention", tags=["home"])
async def home_attention(
    request: Request, limit: Annotated[int, Query(ge=1, le=50, description="The rows to give")] = 10
) -> HomeAttention:
    """ "Needs your action" of Home: on your items, the counts (your items, with an open vulnerability, past end of
    support, with a data error) and the items that need you, with why. One statement, as you: an item of another
    unit never shows, even when one of your teams is its contact. Empty with sign-in off."""
    async with session(request) as s:
        row = await s.fetch("home attention", store.HOME_ATTENTION, {"limit": limit})
    return HomeAttention.model_validate(row)


@router.get("/home/changes", operation_id="home_changes", tags=["home"])
async def home_changes(
    request: Request, limit: Annotated[int, Query(ge=1, le=50, description="The changes to give")] = 10
) -> HomeChanges:
    """ "Recent changes to your items" of Home: the newest versions of your items, with who, from where, why and the
    fields changed (no value: the history of the item has them). One statement, as you: only the versions written
    while the item was in an organization you read. Empty with sign-in off."""
    async with session(request) as s:
        row = await s.fetch("home changes", store.HOME_CHANGES, {"limit": limit})
    return HomeChanges.model_validate(row)


# --- Home of Data care: the "To do" counts (UX plan step U15) -------------------------------------------------------


class TodoRuns(BaseModel):
    """The runs of the filter "needs action" of Sync runs (`GET /sync-runs?needs_action=true`), by why."""

    waiting: int = Field(description="Waiting for approval, with no safety stop (a file to approve, mode review)")
    held: int = Field(description="Held by the safety stop: waiting for approval, with a `stop_reason`")
    failed: int = Field(description="Failed, and the newest run of their source")


class TodoWorstRule(BaseModel):
    code: str
    name: str
    errors: int = Field(description="Its errors at the last run, among the items you read")


class TodoQuality(BaseModel):
    """The errors of the last data quality run, as the summary of "Data quality" (`GET /quality/summary`)."""

    day: date | None = Field(description="The day (UTC) of the last run; null before the first one")
    errors: int = Field(description="Errors in total, among the items you read")
    rules: int = Field(description="Rules with at least one error")
    worst: TodoWorstRule | None = Field(description="The rule with the most errors; null when none has one")


class HomeTodo(BaseModel):
    """What waits for a person in the data: each count is the number of the page of today that lists it, as you."""

    runs: TodoRuns
    bound: int = Field(
        description="Where the counts `to_review` and `to_link` stop: a count above it (`bound` + 1) means more than "
        '`bound` records (the page shows "1,000+")'
    )
    to_review: int = Field(description="Records to review (`GET /sync-review`), at most `bound` + 1")
    to_link: int = Field(description="Records to link (`GET /source-records?filter=to_link`), at most `bound` + 1")
    duplicates: int = Field(description="Pairs of possible duplicates (`GET /reports/duplicates`, its defaults)")
    quality: TodoQuality


@router.get("/home/todo", operation_id="home_todo", tags=["home"])
async def home_todo(request: Request) -> HomeTodo:
    """ "To do" of Data care (Home and the page To do): the runs that need a person, the records to review and to
    link, the pairs of possible duplicates and the data quality errors, each the number of the page that lists them.
    One statement, as you: a unit counts only the runs and records of its own sources and the items it reads."""
    async with session(request) as s:
        row = await s.fetch("home todo", store.HOME_TODO, {"class": None})
    return HomeTodo.model_validate(row)
