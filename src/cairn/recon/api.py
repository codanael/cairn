"""Public interface of the recon module: sources, runs and raw records (roadmap 4.1, part 1, ADR 0027).

A source is an origin of data (vCenter DC1, the directory, a finance file). Administrators add and change sources. A
source's machine client sends its records with the push API: open a run, send batches of records (safe to send twice),
then complete the run with the counts it sent. The database checks who may send (CMD03) and stores the latest state of
each record; nothing reads the records yet (step 2). Payloads are data of the source: they never go into logs, spans or
error messages.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, model_validator

from cairn.auth.api import identity
from cairn.cmdb.api import Actor, Origin, Reason, Ticket, change_of, session
from cairn.recon import store

__all__ = ["router"]

router = APIRouter(tags=["recon"])

# At most this many records in one batch, and this many bytes in its body.
MAX_RECORDS = 5_000
MAX_BYTES = 10 * 1024 * 1024

_ADMIN = "Only administrators change sources and read their history"
_SENDER = "Only the client of the source (role `importer`, the source's subject) or an administrator sends records"
_NOT_FOUND = "No such source, or no such run of it that you may read"
_RULE = "A rule is broken (e.g. the run is not open, the source is off), or invalid request"
_SOURCE_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": _ADMIN},
    404: {"description": _NOT_FOUND},
    409: {"description": "The code is taken, or the source changed since `row_version` (read it again)"},
    422: {"description": _RULE},
}
_RUN_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": _SENDER},
    404: {"description": _NOT_FOUND},
    422: {"description": _RULE},
}

SourceCode = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{1,62}$", description="e.g. `vcenter-dc1`")]
RecordType = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$", description="e.g. `vm`, `host`, `person`")]
SourceKind = Literal["file", "push", "connector"]
Connector = Literal["ldap", "vcenter", "openshift"]
# Never `admin`: a run writes as a normal client, under the class rights and the write scope.
Role = Literal["importer", "product-owner", "risk-manager", "rssi", "it-manager"]
OnMissing = Literal["nothing", "mark", "retire", "delete"]
RunState = Literal["open", "loaded", "matching", "planned", "applying", "done", "held", "failed", "cancelled"]
RunMode = Literal["auto", "review"]
Percent = Annotated[int, Field(ge=0, le=100)]
_TEXT = r"^\s*\S[\s\S]*$"
Label = Annotated[str, Field(min_length=1, max_length=200, pattern=_TEXT)]
Subject = Annotated[
    str, Field(max_length=200, pattern=_TEXT, description="Keycloak subject (`sub`) of the source's machine client")
]
RowVersion = Annotated[
    int | None,
    Field(default=None, ge=1, le=2_147_483_647, description="Change it only if it is still at this version; else 409"),
]


class SourceConfig(BaseModel):
    """Connection settings of a connector. Never a password or a token: name the secret instead."""

    model_config = ConfigDict(extra="forbid")
    settings: dict[str, JsonValue] = Field(default_factory=dict, description="e.g. the URL, base DN, filters")
    secret_name: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9_.-]{1,200}$",
        description="The name of the secret the worker reads (a mounted file or a variable)",
    )


class SourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: SourceCode = Field(description="Never changes")
    label: Label
    kind: SourceKind
    connector: Connector | None = Field(default=None, description="Only for the kind `connector`, and required there")
    priority: int | None = Field(
        default=None, ge=0, le=1000, description="Lower wins; default 50 for files, 100 for the others"
    )
    organization_id: uuid.UUID = Field(description="Default owner organization of the items the source creates")
    subject: Subject | None = None
    roles: list[Role] = Field(default=["importer"], max_length=6, description="The roles its runs write with")
    enabled: bool = True
    on_missing: OnMissing = "mark"
    missing_grace_runs: int = Field(default=2, ge=1, le=100)
    stale_after_hours: int | None = Field(default=None, ge=1, le=87_600)
    stop_missing_pct: Percent | None = 10
    stop_update_pct: Percent | None = None
    stop_create_pct: Percent | None = None
    stop_min_records_pct: Percent | None = 50
    config: SourceConfig | None = None

    @model_validator(mode="after")
    def _connector_for_connectors(self) -> SourceIn:
        if (self.kind == "connector") != (self.connector is not None):
            raise ValueError("a connector is given for the kind `connector`, and only for it")
        return self


class SourcePatch(BaseModel):
    """Changes to a source: only the fields sent change. The code and the kind never change."""

    model_config = ConfigDict(extra="forbid")
    label: Label | None = None
    connector: Connector | None = None
    priority: int | None = Field(default=None, ge=0, le=1000)
    organization_id: uuid.UUID | None = None
    subject: Subject | None = None
    roles: list[Role] | None = Field(default=None, max_length=6)
    enabled: bool | None = None
    on_missing: OnMissing | None = None
    missing_grace_runs: int | None = Field(default=None, ge=1, le=100)
    stale_after_hours: int | None = Field(default=None, ge=1, le=87_600)
    stop_missing_pct: Percent | None = None
    stop_update_pct: Percent | None = None
    stop_create_pct: Percent | None = None
    stop_min_records_pct: Percent | None = None
    config: SourceConfig | None = Field(default=None, description="Replaces the settings")
    row_version: RowVersion = None


class SourceOrganization(BaseModel):
    """The owner organization of a source."""

    id: uuid.UUID
    name: str


class LastRun(BaseModel):
    id: int
    state: RunState
    started_at: datetime
    ended_at: datetime | None


class Source(BaseModel):
    id: int
    code: str
    label: str
    kind: Literal["manual", "file", "push", "connector"]
    connector: Connector | None
    priority: int
    organization: SourceOrganization | None = Field(description="Null when you may not read the organization")
    subject: str | None
    roles: list[str]
    enabled: bool
    on_missing: OnMissing
    missing_grace_runs: int
    stale_after_hours: int | None
    stop_missing_pct: int | None
    stop_update_pct: int | None
    stop_create_pct: int | None
    stop_min_records_pct: int | None
    first_run_approved: bool
    row_version: int
    created_at: datetime
    updated_at: datetime
    last_run: LastRun | None = Field(description="Its latest run, when you may read its runs")
    config: SourceConfig | None = Field(description="Its settings; only for administrators")


class ChangeSetRef(BaseModel):
    actor: str
    reason: str | None
    ticket: str | None
    origin: str | None


class SourceChange(BaseModel):
    id: int
    at: datetime
    kind: Literal["source", "config"] = Field(description="`source`: the source; `config`: its settings")
    op: Literal["I", "U", "D"]
    diff: dict[str, JsonValue] = Field(description='`{"field": [old, new]}`')
    change_set: ChangeSetRef | None = Field(description="Null for a change made without a change set (a migration)")


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full: bool = Field(
        default=False, description="The source sends its whole list of `record_types`: missing records can be found"
    )
    record_types: list[RecordType] = Field(default_factory=list, max_length=50)
    mode: RunMode = Field(default="auto", description="`review`: wait for a person after the plan (later steps)")


class Run(BaseModel):
    id: int
    uid: uuid.UUID = Field(description="The request id of every change set the run writes")
    source: str
    source_label: str
    state: RunState
    full: bool
    record_types: list[str]
    mode: RunMode
    expected: dict[str, int] | None = Field(description="Records by type the source said it sent")
    received: dict[str, int] = Field(description="Records by type that arrived (filled when completed)")
    counts: dict[str, int]
    message: str | None = Field(description="Why the run failed or was cancelled")
    started_by: str
    started_at: datetime
    loaded_at: datetime | None
    ended_at: datetime | None


class RunPage(BaseModel):
    items: list[Run] = Field(description="Newest first")
    limit: int
    offset: int
    more: bool = Field(description="True when older runs match too: ask again with `offset` + `limit`")


class RecordIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: RecordType
    key: str = Field(min_length=1, max_length=500, description="The id of the record in the source")
    payload: dict[str, JsonValue] = Field(description="The record as the source gives it")
    links: list[dict[str, JsonValue]] = Field(default_factory=list, max_length=1000)


class RecordBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    records: list[RecordIn] = Field(min_length=1, max_length=MAX_RECORDS)


class BatchResult(BaseModel):
    run_id: int
    accepted: int = Field(description="Records in the batch")
    written: int = Field(description="Records stored or changed by the batch; 0 when it was sent before")
    new: int = Field(description="Records first seen in this run")
    changed: int = Field(description="Records whose content changed")
    received: int = Field(description="Records of the run so far, every batch together")


class RunComplete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    counts: dict[RecordType, Annotated[int, Field(ge=0)]] = Field(
        max_length=50, description="Records sent by type; a type with none may be left out"
    )


def _check_admin(request: Request) -> None:
    who = identity(request)
    if who.mode == "oidc" and "admin" not in who.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only an administrator can read the history of sources")


def _or_404(row: object | None, what: str) -> object:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")
    return row


def _as_list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise TypeError("expected a JSON array")
    return value


def _inline(schema: dict[str, object]) -> dict[str, object]:
    """The JSON schema of a model with its `$defs` put in place: it goes into openapi.json as it is."""
    defs = schema.pop("$defs", {})
    if not isinstance(defs, dict):
        raise TypeError("expected the $defs of a model")

    def resolve(node: object) -> object:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                return resolve(defs[ref.removeprefix("#/$defs/")])
            return {k: resolve(v) for k, v in node.items()}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    found = resolve(schema)
    if not isinstance(found, dict):
        raise TypeError("expected a JSON schema")
    return found


_TOO_LARGE = "the batch is too large: send smaller batches"
# The body of send_records is read by the route itself (to stop at MAX_BYTES), so its schema is given here.
_BATCH_BODY: dict[str, object] = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": _inline(RecordBatch.model_json_schema())}},
        "description": f"At most {MAX_RECORDS:,} records and {MAX_BYTES // (1024 * 1024)} MiB",
    }
}


async def _read_batch(request: Request) -> RecordBatch:
    """The body of a batch, read with a byte counter: 413 as soon as it is over MAX_BYTES (also for a chunked body
    with no Content-Length), so a large body never sits in memory. The caller is authenticated before (the router's
    dependency runs before the route reads the body)."""
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, _TOO_LARGE)
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, _TOO_LARGE)
    try:
        return RecordBatch.model_validate_json(bytes(raw))
    except ValidationError as exc:
        # The same answer as FastAPI's for a body it reads itself. The input is left out: it is data of the source.
        errors = [
            {"type": e["type"], "loc": ("body", *e["loc"]), "msg": e["msg"]}
            for e in exc.errors(include_url=False, include_input=False, include_context=False)
        ]
        raise RequestValidationError(errors) from None


# --- Sources ---------------------------------------------------------------------------------------------------------


@router.get("/sources", operation_id="list_sources")
async def list_sources(request: Request) -> list[Source]:
    """Every source, by code. The settings only for administrators."""
    async with session(request) as s:
        row = await s.fetch("list sources", store.LIST_SOURCES)
    return [Source.model_validate(v) for v in _as_list(row)]


@router.post("/sources", operation_id="create_source", status_code=201, responses=_SOURCE_ERRORS)
async def create_source(
    body: SourceIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Source:
    """Add a source (administrators only)."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("insert source", store.CREATE_SOURCE, {"source": Jsonb(body.model_dump(mode="json"))})
    return Source.model_validate(row)


@router.get("/sources/{code}", operation_id="get_source", responses={404: _SOURCE_ERRORS[404]})
async def get_source(code: str, request: Request) -> Source:
    """One source. The settings only for administrators."""
    async with session(request) as s:
        row = await s.fetch("select source", store.GET_SOURCE, {"code": code})
    return Source.model_validate(_or_404(row, "source"))


@router.patch("/sources/{code}", operation_id="update_source", responses=_SOURCE_ERRORS)
async def update_source(
    code: str,
    body: SourcePatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Source:
    """Change a source (administrators only): only the fields sent change; `null` clears a field that may be empty."""
    patch = body.model_dump(mode="json", include=body.model_fields_set - {"row_version"})
    for required in ("label", "priority", "organization_id", "roles", "enabled", "on_missing", "missing_grace_runs"):
        if required in patch and patch[required] is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{required} cannot be empty")
    if "config" in patch and patch["config"] is None:
        patch["config"] = {"settings": {}, "secret_name": None}
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "update source",
            store.UPDATE_SOURCE,
            {"code": code, "patch": Jsonb(patch), "row_version": body.row_version},
        )
    found = _or_404(row, "source")
    if isinstance(found, dict) and found.get("conflict") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the source was changed by someone else: read it again")
    return Source.model_validate(found)


@router.get(
    "/sources/{code}/history",
    operation_id="source_history",
    responses={403: {"description": _ADMIN}, 404: _SOURCE_ERRORS[404]},
)
async def source_history(
    code: str, request: Request, limit: Annotated[int, Query(ge=1, le=500)] = 50
) -> list[SourceChange]:
    """The changes of a source and of its settings, newest first (administrators only)."""
    _check_admin(request)
    async with session(request) as s:
        row = await s.fetch("source history", store.SOURCE_HISTORY, {"code": code, "limit": limit})
    return [SourceChange.model_validate(v) for v in _as_list(_or_404(row, "source"))]


# --- The push API ----------------------------------------------------------------------------------------------------


@router.post("/sources/{code}/runs", operation_id="open_run", status_code=201, responses=_RUN_ERRORS)
async def open_run(
    code: str,
    body: RunIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Run:
    """Open a run of the source: then send its records in batches, and complete it. Refused (422) while the source
    has a run that is open or loaded (waiting to be matched), also when two calls come at the same time."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "open run",
            store.OPEN_RUN,
            {"code": code, "full": body.full, "record_types": body.record_types, "mode": body.mode},
        )
    return Run.model_validate(_or_404(row, "source"))


@router.post(
    "/sources/{code}/runs/{run_id}/records",
    operation_id="send_records",
    openapi_extra=_BATCH_BODY,
    responses={**_RUN_ERRORS, 413: {"description": f"The body is larger than {MAX_BYTES // (1024 * 1024)} MiB"}},
)
async def send_records(
    code: str,
    run_id: int,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> BatchResult:
    """Store a batch of records of an open run (at most 5,000). A record is known by its type and key; a batch sent
    twice changes nothing."""
    body = await _read_batch(request)
    records = [r.model_dump(mode="json") for r in body.records]
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "send records", store.SEND_RECORDS, {"code": code, "run": run_id, "records": Jsonb(records)}
        )
    return BatchResult.model_validate(_or_404(row, "run"))


@router.post(
    "/sources/{code}/runs/{run_id}/complete",
    operation_id="complete_run",
    responses={**_RUN_ERRORS, 409: {"description": "The counts do not match what arrived: the run failed"}},
)
async def complete_run(
    code: str,
    run_id: int,
    body: RunComplete,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Run:
    """Close the run with the counts by type the source sent. When they differ from what arrived, the run fails
    (409) and nothing of it is applied. The same call again after a success (a retry) returns the run."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "complete run", store.COMPLETE_RUN, {"code": code, "run": run_id, "counts": Jsonb(body.counts)}
        )
    run = Run.model_validate(_or_404(row, "run"))
    # The failed state is committed above; only then does the caller get the error.
    if run.state == "failed":
        raise HTTPException(status.HTTP_409_CONFLICT, run.message or "the run failed")
    return run


@router.post("/sources/{code}/runs/{run_id}/abort", operation_id="abort_run", responses=_RUN_ERRORS)
async def abort_run(
    code: str,
    run_id: int,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Run:
    """Give up an open run: nothing of it is applied."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("abort run", store.ABORT_RUN, {"code": code, "run": run_id})
    return Run.model_validate(_or_404(row, "run"))


@router.get("/sync-runs", operation_id="list_sync_runs")
async def list_sync_runs(
    request: Request,
    source: Annotated[str | None, Query(max_length=63, description="Only the runs of this source (its code)")] = None,
    run_id: Annotated[int | None, Query(ge=1, description="Only this run")] = None,
    state: Annotated[RunState | None, Query(description="Only the runs in this state")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> RunPage:
    """Runs of the sources whose organization you may write, newest first."""
    async with session(request) as s:
        row = await s.fetch(
            "list sync runs",
            store.LIST_RUNS,
            {"source": source, "run_id": run_id, "state": state, "limit": limit, "offset": offset},
        )
    return RunPage.model_validate(row)
