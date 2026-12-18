"""Public interface of the recon module: sources, runs and raw records (roadmap 4.1, part 1, ADR 0028); mappings,
identification and owner rules, the plan of a run and the review queue (roadmap 4.1, part 2, ADR 0029); claims,
"which source wins" rules and the manual lock (roadmap 4.2, part 1, ADR 0030); the apply step, approve and cancel
(roadmap 4.1, part 3, ADR 0031); the mapped CSV import (roadmap 4.4, part 1, ADR 0033).

A source is an origin of data (vCenter DC1, the directory, a finance file). Administrators add and change sources. A
source's machine client sends its records with the push API: open a run, send batches of records (safe to send twice),
then complete the run with the counts it sent. The database checks who may send (CMD03) and stores the latest state of
each record; nothing reads the records yet (step 2). Payloads are data of the source: they never go into logs, spans or
error messages.
"""

import json
import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, status
from fastapi.exceptions import RequestValidationError
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, model_validator

from cairn.auth.api import identity
from cairn.cmdb.api import (
    CSV_MAX_BYTES,
    CSV_MAX_ROWS,
    Actor,
    CsvError,
    CsvTable,
    Origin,
    Reason,
    Ticket,
    change_of,
    read_csv,
    session,
)
from cairn.recon import bundle, store

__all__ = ["RUN_NEEDS_ACTION", "router"]

RUN_NEEDS_ACTION = store.NEEDS_ACTION
"""The SQL test of a run `r` of recon.run that needs a person (a constant fragment, no value): the filter "needs
action" of `GET /sync-runs`, and the runs of the "To do" counts of Home (`GET /home/todo`)."""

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
Role = Literal["importer", "product-owner", "operator", "risk-manager", "rssi", "it-manager"]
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
    silent_since: datetime | None = Field(
        default=None,
        description="No successful run since then (the daily check; only a note, nothing is retired); null when it"
        " runs, or when you may not read its runs",
    )
    config: SourceConfig | None = Field(description="Its settings; only for administrators")


class ChangeSetRef(BaseModel):
    actor: str
    reason: str | None
    ticket: str | None
    origin: str | None


class SourceChange(BaseModel):
    id: int
    at: datetime
    kind: Literal["source", "config", "mapping", "owner_rules", "ident_rules"] = Field(
        description="`source`, `config`, `mapping`, `owner_rules`: the source, its settings, mapping, owner rules"
    )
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


class RunProgress(BaseModel):
    done: int = Field(description="Batches applied")
    total: int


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
    stop_reason: str | None = Field(
        default=None,
        description="Why a planned run waits for a person (the safety stop): every reason, separated by `; `",
    )
    approved_by: str | None = Field(default=None, description="Who approved the run, when it waited for a person")
    approved_at: datetime | None = None
    heartbeat_at: datetime | None = Field(default=None, description="The last time the apply step wrote a batch")
    progress: RunProgress | None = Field(default=None, description="Batches of the apply step; null before it starts")
    atomic: bool = Field(default=False, description="Applied all or nothing, in one transaction (a file)")
    file: bool = Field(default=False, description="The run of a CSV file (`POST /sources/{code}/files`)")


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


async def _read_body(request: Request, max_bytes: int, too_large: str) -> bytes:
    """The body, read with a byte counter: 413 as soon as it is over max_bytes (also for a chunked body with no
    Content-Length), so a large body never sits in memory."""
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > max_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, too_large)
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > max_bytes:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, too_large)
    return bytes(raw)


async def _read_batch(request: Request) -> RecordBatch:
    """The body of a batch, read with a byte counter: 413 as soon as it is over MAX_BYTES (also for a chunked body
    with no Content-Length), so a large body never sits in memory. The caller is authenticated before (the router's
    dependency runs before the route reads the body)."""
    raw = await _read_body(request, MAX_BYTES, _TOO_LARGE)
    try:
        return RecordBatch.model_validate_json(raw)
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
    needs_action: Annotated[
        bool,
        Query(
            description="Only the runs that need a person: waiting for approval (held by the safety stop or not), or"
            " failed and the newest run of their source"
        ),
    ] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> RunPage:
    """Runs of the sources whose organization you may write, newest first."""
    async with session(request) as s:
        row = await s.fetch(
            "list sync runs",
            store.LIST_RUNS,
            {
                "source": source,
                "run_id": run_id,
                "state": state,
                "needs_action": needs_action,
                "limit": limit,
                "offset": offset,
            },
        )
    return RunPage.model_validate(row)


_MANAGE_ERRORS: dict[int | str, dict[str, object]] = {
    403: {
        "description": "Only an administrator, or an importer with write access to the organization of the source;"
        " only an administrator approves the first run of a source"
    },
    404: {"description": "No such run that you may read"},
    422: {"description": "The run is not in a state that allows it, or invalid request"},
}


@router.post("/sync-runs/approve", operation_id="approve_sync_run", responses=_MANAGE_ERRORS)
async def approve_sync_run(
    request: Request,
    run_id: Annotated[int, Query(ge=1, description="The run")],
    atomic: Annotated[
        bool,
        Query(
            description="All or nothing: apply the run of a file (at most 20,000 records) in one transaction; any"
            " refused record writes nothing. Default: in batches, refused records are reported and the others applied"
        ),
    ] = False,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Run:
    """Approve a planned run that waits for a person (the safety stop: mode `review`, the first run of its source, too
    many missing records, creates or updates, too few records, no record). It is planned again (data may have moved)
    and applied without the stop. The run of a file is approved by the person who sent it (or an administrator)."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("approve sync run", store.APPROVE_RUN, {"run": run_id, "atomic": atomic})
    return Run.model_validate(_or_404(row, "run"))


@router.post("/sync-runs/cancel", operation_id="cancel_sync_run", responses=_MANAGE_ERRORS)
async def cancel_sync_run(
    request: Request,
    run_id: Annotated[int, Query(ge=1, description="The run")],
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Run:
    """Give up a run that is not finished. A run that is applying stops after its current batch; what was applied
    stays."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("cancel sync run", store.CANCEL_RUN, {"run": run_id})
    return Run.model_validate(_or_404(row, "run"))


# --- Step 2: mapping, rules, the plan and the review queue (ADR 0029) ------------------------------------------------

_CONFIG_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Only administrators change mappings and rules"},
    404: {"description": "No such source or class"},
    409: {"description": "The mapping changed since `version` (read it again)"},
    422: {"description": "A rule is broken (an unknown class, attribute or identifier kind), or invalid request"},
}
Target = Annotated[
    str,
    Field(
        pattern=r"^(identity|class|name|lifecycle|organization|attr:[a-z][a-z0-9_]*|identifier:[a-z][a-z0-9_]*)$",
        description=(
            "`class`, `name`, `lifecycle`, `organization`, `attr:<code>` or `identifier:<kind>`; or `identity`: the"
            " record type uses Cairn's field names (the only row of its type, no field of the record)"
        ),
    ),
]
FieldPath = Annotated[
    str,
    Field(
        max_length=200,
        pattern=r"^[^.]+(\.[^.]+)*$",
        description="A key of the record; a dot goes one level down (`config.hardware.numCPU`)",
    ),
]
ClassCode = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=63)]
IdentKind = Annotated[
    str, Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=50, description="An identifier kind, or `name`")
]
Transform = Literal["none", "trim", "lower", "upper", "map", "const"]
Action = Literal["create", "update", "unchanged", "link", "retire", "delete", "missing", "review", "error", "skip"]
ItemStatus = Literal["new", "matched", "ambiguous", "conflict", "suppressed", "unmatched", "error"]
ReviewStatus = Literal["ambiguous", "conflict", "unmatched", "suppressed"]


class MappingRow(BaseModel):
    """One field of an item, from one field of the records of one type."""

    model_config = ConfigDict(extra="forbid")
    record_type: RecordType
    target: Target
    from_field: FieldPath | None = Field(default=None, description="Null only for `const` and `identity`")
    transform: Transform = "none"
    transform_arg: JsonValue = Field(
        default=None, description='For `map`: `{"from": "to"}` (`"*"` for any other value); for `const`: the value'
    )
    class_code: ClassCode | None = Field(default=None, description="The class of the items of this record type")
    may_create: bool = Field(
        default=False, description="On the `name` or `identity` row: the source may create items (default: it may not)"
    )

    @model_validator(mode="after")
    def _consistent(self) -> MappingRow:
        if self.target == "identity":
            if self.from_field is not None or self.transform != "none" or self.transform_arg is not None:
                raise ValueError("the row `identity` takes no field of the record and no transform")
            if self.class_code is not None:
                raise ValueError("the row `identity` takes no class: the records give it")
            return self
        if (self.transform == "const") != (self.from_field is None):
            raise ValueError("give `from_field`, except for the transform `const`")
        if self.transform == "map" and not isinstance(self.transform_arg, dict):
            raise ValueError("the transform `map` needs a value table (a JSON object) in `transform_arg`")
        if self.transform == "const" and self.transform_arg is None:
            raise ValueError("the transform `const` needs its value in `transform_arg`")
        if self.may_create and self.target != "name":
            raise ValueError("`may_create` goes on the `name` or the `identity` row")
        return self


class MappingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[MappingRow] = Field(max_length=500, description="Replaces the whole mapping of the source")
    version: int | None = Field(
        default=None, ge=1, description="Change it only if it is still at this version; else 409"
    )


class Mapping(BaseModel):
    source: str
    version: int | None = Field(description="The last save; null when the source uses the identity mapping only")
    rows: list[MappingRow] = Field(
        description="By record type and target; a type without rows uses the identity mapping and creates no items"
    )


class OwnerRuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_field: FieldPath
    match: Literal["equals", "prefix", "org_path"] = Field(
        description="`equals`, `prefix`: the field is, or starts with, `value`; `org_path`: it names the organization"
    )
    value: str | None = Field(default=None, min_length=1, max_length=500, description="Not for `org_path`")
    organization_id: uuid.UUID | None = Field(default=None, description="The owner; not for `org_path`")
    on_existing: Literal["keep", "move"] = Field(
        default="keep", description="`keep`: an item that exists keeps its owner; `move`: the source claims the owner"
    )

    @model_validator(mode="after")
    def _consistent(self) -> OwnerRuleIn:
        path = self.match == "org_path"
        if path != (self.value is None) or path != (self.organization_id is None):
            raise ValueError("`org_path` takes no value and no organization; `equals` and `prefix` take both")
        return self


class OwnerRulesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: list[OwnerRuleIn] = Field(max_length=100, description="In order: the first rule that fits gives the owner")


class OwnerRule(BaseModel):
    priority: int
    from_field: str
    match: Literal["equals", "prefix", "org_path"]
    value: str | None
    organization_id: uuid.UUID | None
    organization: SourceOrganization | None = Field(description="Null when you may not read it (or for `org_path`)")
    on_existing: Literal["keep", "move"]


class OwnerRules(BaseModel):
    source: str
    rules: list[OwnerRule]


class IdentRuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kinds: list[IdentKind] = Field(
        min_length=1, max_length=5, description="Every kind must match; `name`: class and name"
    )
    scope: Literal["organization", "global"] = Field(
        description="`organization`: only items of the owner organization of the record; `global`: every item"
    )


class IdentRulesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: list[IdentRuleIn] = Field(max_length=20, description="In order; empty: the rules of the class above hold")


class IdentRule(BaseModel):
    class_code: str = Field(description="Holds for this class and its subclasses without rules of their own")
    class_label: str
    priority: int
    kinds: list[str]
    scope: Literal["organization", "global"]


class ItemRef(BaseModel):
    id: uuid.UUID
    name: str
    class_code: str
    class_label: str
    deleted: bool


class RunItem(BaseModel):
    record_id: int
    record_type: str
    key: str
    action: Action | None
    status: ItemStatus | None
    class_code: str | None
    name: str | None
    organization: SourceOrganization | None = Field(description="The owner of a new item; null when hidden from you")
    item: ItemRef | None = Field(description="The item it matches; null when none, or hidden from you")
    matched_by: str | None = Field(description="`decision`, `sticky` (the link of the run before), or the rule's kinds")
    candidates: list[ItemRef] = Field(description="The items it matches that you may read")
    changes: dict[str, JsonValue] | None = Field(description='For an update: `{"field": [old, new]}`')
    messages: list[str] = Field(description="Errors")
    note: str | None
    result: Literal["created", "updated", "unchanged", "gone", "retired", "deleted", "error"] | None = Field(
        default=None,
        description="What the apply step did: `unchanged` when nothing was written (or another claim wins, see `note`);"
        " for a missing record: `gone` (its claims were removed), `retired` or `deleted`; null before the apply step",
    )


class RunItemPage(BaseModel):
    run_id: int
    items: list[RunItem]
    limit: int
    offset: int
    more: bool


class ReviewRecord(BaseModel):
    id: int
    source: str
    source_label: str
    record_type: str
    key: str
    status: str
    class_code: str | None
    name: str | None
    message: str | None
    payload: dict[str, JsonValue] | None = Field(
        description="The record as the source gave it; null when you may not read the records of its source (a role"
        " that only reads, or no write access to the organization of the source)"
    )
    item: ItemRef | None
    candidates: list[ItemRef] = Field(description="The items it matched that you may read")
    decision: Literal["link", "create", "ignore"] | None
    decided_by: str | None
    decided_at: datetime | None
    last_seen_at: datetime
    processed_run: int | None


class ReviewPage(BaseModel):
    items: list[ReviewRecord] = Field(description="Oldest first")
    limit: int
    offset: int
    more: bool


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["link", "create", "ignore", "clear"] = Field(
        description="`link` to the item `ci_id`, `create` a new item, `ignore` the record, or `clear` the decision"
    )
    ci_id: uuid.UUID | None = Field(default=None, description="For `link` only")

    @model_validator(mode="after")
    def _item_for_link(self) -> DecisionIn:
        if (self.decision == "link") != (self.ci_id is not None):
            raise ValueError("give `ci_id` for `link`, and only for it")
        return self


def _conflict(row: object | None, what: str) -> object:
    found = _or_404(row, what)
    if isinstance(found, dict) and found.get("conflict") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, f"the {what} was changed by someone else: read it again")
    return found


@router.get("/sources/{code}/mapping", operation_id="get_mapping", responses={404: _SOURCE_ERRORS[404]})
async def get_mapping(code: str, request: Request) -> Mapping:
    """How the records of a source become the fields of items."""
    async with session(request) as s:
        row = await s.fetch("select mapping", store.GET_MAPPING, {"code": code})
    return Mapping.model_validate(_or_404(row, "source"))


@router.put("/sources/{code}/mapping", operation_id="set_mapping", responses=_CONFIG_ERRORS)
async def set_mapping(
    code: str,
    body: MappingIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Mapping:
    """Replace the mapping of a source (administrators only). The next run maps every record again."""
    rows = [r.model_dump(mode="json") for r in body.rows]
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "update mapping", store.SET_MAPPING, {"code": code, "rows": Jsonb(rows), "version": body.version}
        )
    return Mapping.model_validate(_conflict(row, "mapping"))


@router.get("/sources/{code}/owner-rules", operation_id="get_owner_rules", responses={404: _SOURCE_ERRORS[404]})
async def get_owner_rules(code: str, request: Request) -> OwnerRules:
    """The rules that give the owner organization of the items a source creates, in order."""
    async with session(request) as s:
        row = await s.fetch("select owner rules", store.GET_OWNER_RULES, {"code": code})
    return OwnerRules.model_validate(_or_404(row, "source"))


@router.put("/sources/{code}/owner-rules", operation_id="set_owner_rules", responses=_CONFIG_ERRORS)
async def set_owner_rules(
    code: str,
    body: OwnerRulesIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> OwnerRules:
    """Replace the owner rules of a source (administrators only)."""
    rules = [r.model_dump(mode="json") for r in body.rules]
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update owner rules", store.SET_OWNER_RULES, {"code": code, "rules": Jsonb(rules)})
    return OwnerRules.model_validate(_or_404(row, "source"))


@router.get("/identification-rules", operation_id="list_identification_rules")
async def list_identification_rules(request: Request) -> list[IdentRule]:
    """How records find their items: the rules of each class, in order."""
    async with session(request) as s:
        row = await s.fetch("list identification rules", store.LIST_IDENT_RULES)
    return [IdentRule.model_validate(v) for v in _as_list(row)]


@router.put("/identification-rules/{code}", operation_id="set_identification_rules", responses=_CONFIG_ERRORS)
async def set_identification_rules(
    code: str,
    body: IdentRulesIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> list[IdentRule]:
    """Replace the identification rules of the class `code` (administrators only). Returns every rule."""
    rules = [r.model_dump(mode="json") for r in body.rules]
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "update identification rules", store.SET_IDENT_RULES, {"class": code, "rules": Jsonb(rules)}
        )
    return [IdentRule.model_validate(v) for v in _as_list(_or_404(row, "class"))]


@router.get("/sync-runs/items", operation_id="list_sync_run_items", responses={404: {"description": _NOT_FOUND}})
async def list_sync_run_items(
    request: Request,
    run_id: Annotated[int, Query(ge=1, description="The run")],
    action: Annotated[Action | None, Query(description="Only the items with this action")] = None,
    errors: Annotated[
        bool,
        Query(description="Only the records with an error: refused by the plan or the apply step, or with a message"),
    ] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=10_000_000)] = 0,
) -> RunItemPage:
    """The plan of a run: the records it acts on, with their action, item and messages."""
    async with session(request) as s:
        row = await s.fetch(
            "list sync run items",
            store.RUN_ITEMS,
            {"run": run_id, "action": action, "errors": errors, "limit": limit, "offset": offset},
        )
    return RunItemPage.model_validate(_or_404(row, "run"))


class RunChangeSet(BaseModel):
    id: int = Field(description="The change set")
    batch: int = Field(description="The batch of the run that wrote it")
    kind: Literal["write", "claims", "links", "missing", "seen"] = Field(
        description="What the batch wrote: items (`write`), claims only, relationships (`links`), the missing records,"
        " or when items were last seen"
    )
    at: datetime
    actor: str
    origin: str | None
    reason: str | None
    ticket: str | None
    items: int = Field(description="Items the batch created, updated, retired or deleted that you may read")
    first_items: list[ItemRef] = Field(description="The first 20 of them; each item page shows its history")


class RunChangeSets(BaseModel):
    run_id: int
    change_sets: list[RunChangeSet] = Field(description="Oldest first")


@router.get(
    "/sync-runs/change-sets", operation_id="list_sync_run_change_sets", responses={404: {"description": _NOT_FOUND}}
)
async def list_sync_run_change_sets(
    request: Request, run_id: Annotated[int, Query(ge=1, description="The run")]
) -> RunChangeSets:
    """The change sets a run wrote (one per batch), with the items each one changed."""
    async with session(request) as s:
        row = await s.fetch("list sync run change sets", store.RUN_CHANGE_SETS, {"run": run_id})
    return RunChangeSets.model_validate(_or_404(row, "run"))


@router.get("/sync-review", operation_id="list_sync_review")
async def list_sync_review(
    request: Request,
    source: Annotated[
        str | None, Query(max_length=63, description="Only the records of this source (its code)")
    ] = None,
    status_: Annotated[ReviewStatus | None, Query(alias="status", description="Only the records in this state")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> ReviewPage:
    """Records that wait for a person: ambiguous, in conflict, with no item, or whose item a person deleted
    (`suppressed`), of the sources whose organization you may write."""
    async with session(request) as s:
        row = await s.fetch(
            "list sync review",
            store.REVIEW_PAGE,
            {"source": source, "status": status_, "limit": limit, "offset": offset},
        )
    return ReviewPage.model_validate(row)


@router.post(
    "/sync-review/{record_id}/decide",
    operation_id="decide_sync_record",
    responses={
        403: {
            "description": "Only an administrator, or an importer who may write the source's organization (and, to"
            " link, the item's organization)"
        },
        404: {"description": "No such record that you may read"},
        422: {"description": "The item to link does not exist, or invalid request"},
    },
)
async def decide_sync_record(
    record_id: int,
    body: DecisionIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> ReviewRecord:
    """Decide about a record: link it to an item, create a new item, ignore it, or clear the decision. The next run
    of the source follows it."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "decide sync record",
            store.DECIDE,
            {"record": record_id, "decision": body.decision, "ci": body.ci_id},
        )
    return ReviewRecord.model_validate(_or_404(row, "record"))


# --- Step 3: claims, winner rules and the manual lock (ADR 0030) -----------------------------------------------------

_FIELD = r"^(name|lifecycle|organization|criticality|product_model|os_model|attr:[a-z][a-z0-9_]*)$"
RuleField = Annotated[
    str,
    Field(
        pattern=r"^(\*|" + _FIELD[2:],
        max_length=70,
        description="A field of the item (`name`, `lifecycle`, `organization`, `criticality`, `product_model`,"
        " `os_model`, `attr:<code>`), or `*` for every field",
    ),
]


class ClaimRule(BaseModel):
    """The "which source wins" rule that gave a claim its priority."""

    class_code: str
    class_label: str | None
    attr: str = Field(description="The field, or `*` for every field")


class Claim(BaseModel):
    """What one source says about one field of the item."""

    source: str
    source_label: str
    kind: Literal["manual", "file", "push", "connector"]
    value: JsonValue = Field(description="As the item stores it; null when empty, or when `hidden`")
    observed_at: datetime | None = Field(description="When the source last gave it; null when `hidden`")
    actor: str | None = Field(description="Who made the edit, for edits by hand; null when `hidden`")
    run_id: int | None = Field(description="The run of the source that gave it; null when `hidden`")
    hidden: bool = Field(
        description="Written while the item belonged to an organization you may not read: value, time and actor"
        " are not shown"
    )
    priority: int = Field(description="Lower wins")
    rule: ClaimRule | None = Field(description="The rule that gave the priority; null: the source's own priority")
    wins: bool
    why: str | None = Field(description="Why it lost, in plain words; null for the winner")


class SetByHand(BaseModel):
    actor: str | None = Field(description="Null when hidden from you")
    at: datetime | None = Field(description="Null when hidden from you")
    wins: bool = Field(description="False when a rule puts another source above edits by hand")


class FieldSources(BaseModel):
    field: str
    label: str
    value: JsonValue = Field(description="The value on the item")
    claimed: bool = Field(description="False: no source claims this value")
    winner: Claim | None
    differs: bool = Field(description="The winning value is not the value on the item yet")
    set_by_hand: SetByHand | None = Field(description="The edit by hand that locks this field, if any")
    claims: list[Claim] = Field(description="Every claim, the winner first")


class SourceRecordRef(BaseModel):
    """A record of a source that is linked to the item (only those of sources whose runs you may read)."""

    id: int
    source: str
    source_label: str
    record_type: str
    key: str
    status: str
    matched_by: str | None
    first_seen_run: int
    last_seen_run: int
    last_seen_at: datetime
    payload: dict[str, JsonValue] | None = Field(
        description="The record as the source gave it; null when you may not see the records of the source (a role"
        " that only reads, or the organization of the source is outside your write scope)"
    )


class CiSources(BaseModel):
    ci_id: uuid.UUID
    name: str
    may_unlock: bool = Field(description="You may change the item, so you may unlock its fields")
    fields: list[FieldSources]
    records: list[SourceRecordRef]


class ReconRuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    class_code: ClassCode = Field(description="Holds for this class and its subclasses")
    attr: RuleField
    source: SourceCode
    priority: int = Field(ge=0, le=1000, description="Lower wins; edits by hand have 0 by default")


class ReconRulesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: list[ReconRuleIn] = Field(max_length=1000, description="Replaces every rule")


class ReconRule(BaseModel):
    class_code: str
    class_label: str
    attr: str
    attr_label: str
    source: str
    source_label: str
    priority: int


@router.get("/cis/{ci_id}/sources", operation_id="ci_sources", responses={404: {"description": "No such CI"}})
async def ci_sources(ci_id: uuid.UUID, request: Request) -> CiSources:
    """What the sources say about a CI: for each field the winning source, the other claims and why they lost, and
    who set it by hand; the records of the sources linked to it."""
    async with session(request) as s:
        row = await s.fetch("select ci sources", store.CI_SOURCES, {"ci": ci_id})
    return CiSources.model_validate(_or_404(row, "CI"))


@router.delete(
    "/cis/{ci_id}/claims/{attr}",
    operation_id="unlock_ci_field",
    responses={
        403: {
            "description": "Your roles or your write scope do not allow changing this CI, or the next value comes"
            " from a claim you may not read"
        },
        404: {"description": "No such CI, or the field is not set by hand"},
        422: {"description": "The value of the next source breaks a rule (e.g. a lifecycle transition)"},
    },
)
async def unlock_ci_field(
    ci_id: uuid.UUID,
    attr: Annotated[str, Path(pattern=_FIELD, max_length=70)],
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> CiSources:
    """Unlock a field set by hand: its manual claim goes, and the value of the next winning source (if any) is
    written to the CI in the same statement. Returns what the sources say about the CI now."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("unlock ci field", store.UNLOCK_CLAIM, {"ci": ci_id, "field": attr})
    return CiSources.model_validate(_or_404(row, "field set by hand"))


@router.get("/recon-rules", operation_id="list_recon_rules")
async def list_recon_rules(request: Request) -> list[ReconRule]:
    """Which source wins: the priority of a source for a field of a class. Without a rule, the source's own priority
    holds."""
    async with session(request) as s:
        row = await s.fetch("list recon rules", store.LIST_RECON_RULES)
    return [ReconRule.model_validate(v) for v in _as_list(row)]


@router.put(
    "/recon-rules",
    operation_id="set_recon_rules",
    responses={
        403: {"description": "Only administrators change the rules"},
        422: {"description": "An unknown class, attribute or source, a rule given twice, or invalid request"},
    },
)
async def set_recon_rules(
    body: ReconRulesIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> list[ReconRule]:
    """Replace every "which source wins" rule (administrators only). Returns every rule."""
    rules = [r.model_dump(mode="json") for r in body.rules]
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update recon rules", store.SET_RECON_RULES, {"rules": Jsonb(rules)})
    return [ReconRule.model_validate(v) for v in _as_list(row)]


# --- Step 7: the mapped CSV import (ADR 0033) ------------------------------------------------------------------------

_FILE_ERRORS: dict[int | str, dict[str, object]] = {
    403: {
        "description": "Your roles do not allow sending files to this source (the import by hand: a role that may"
        " write; a named file source: an administrator, or an importer with write access to its organization)"
    },
    404: {"description": "No such source"},
    413: {"description": f"The file is larger than {CSV_MAX_BYTES // (1024 * 1024)} MiB"},
    422: {
        "description": "The file cannot be read, the source takes no files or is off, it has a run in progress, or"
        " the key column is missing, empty or not unique"
    },
}
_FILE_RUN_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Only the person who sent the file, or an administrator (a named source: as for its runs)"},
    404: {"description": "No such run of a file that you may read"},
    422: {"description": "The run is not in a state that allows it, a rule of the mapping is broken, or bad request"},
}
_FILE_BODY: dict[str, object] = {
    "requestBody": {
        "required": True,
        "content": {"text/csv": {"schema": {"type": "string"}}},
        "description": f"The CSV file, UTF-8, comma, semicolon or tab separated, at most {CSV_MAX_ROWS:,} rows",
    }
}
KeyColumn = Annotated[
    str | None,
    Query(
        max_length=200,
        description="The column that gives the key of each row (the same row in the next file); default: the line."
        " Not for the import by hand",
    ),
]


class FileSample(BaseModel):
    key: str = Field(description="The key of the record: the key column, else the line (`<run>:<line>` by hand)")
    cells: dict[str, JsonValue] = Field(description="The cells of the row, by column")


class FileRun(BaseModel):
    """The run of a CSV file: what the mapping step needs."""

    run: Run
    header: list[str] = Field(description="The columns of the file, in order (lower case)")
    key_column: str | None = Field(description="The column that gives the key of each row; null: the line")
    samples: list[FileSample] = Field(description="The first rows of the file (at most 5)")
    rows: list[MappingRow] = Field(
        description="The mapping of the run (record type `row`): saved on the source, else proposed from the header"
    )


class RunMappingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[MappingRow] = Field(max_length=500, description="Replaces the whole mapping of the run")
    save: bool = Field(default=False, description="Also save it on the source for the next file (administrators only)")


async def _read_file(request: Request) -> CsvTable:
    """The CSV body, read with a byte counter (413 as soon as it is too large), then read as the CSV import does."""
    raw = await _read_body(request, CSV_MAX_BYTES, "the file is too large")
    try:
        return read_csv(raw)
    except CsvError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


def _file_rows(table: CsvTable) -> list[dict[str, object]]:
    """The rows of the file as records: the cells by column name, with the line. A row with more cells than the header
    is refused (422), as in the CSV import."""
    rows: list[dict[str, object]] = []
    width = len(table.header)
    for line, cells in table.rows:
        if any(c.strip() for c in cells[width:]):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"line {line}: the row has {len(cells)} cells but the header has {width} columns",
            )
        rows.append({"line": line, "cells": dict(zip(table.header, cells, strict=False))})
    return rows


@router.post(
    "/sources/{code}/files",
    operation_id="upload_file",
    status_code=201,
    openapi_extra=_FILE_BODY,
    responses=_FILE_ERRORS,
)
async def upload_file(
    code: str,
    request: Request,
    key: KeyColumn = None,
    full: Annotated[
        bool, Query(description="The file holds the whole list of the source: rows not in it are missing")
    ] = False,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> FileRun:
    """Send a CSV file to a source of the kind `file` (`manual-import`: the import by hand). It becomes a run in mode
    review that waits for its mapping: the answer has the columns, the first rows and a proposed mapping (the one
    saved on the source, else the columns named as in the CSV import: `class`, `name`, `lifecycle`, `organization`,
    `identifier:<kind>`, attribute codes). Then change the mapping (`PUT /sync-runs/mapping`), plan the run
    (`POST /sync-runs/plan`), read the plan, and approve it (`POST /sync-runs/approve`), all or nothing or in batches.
    The run writes as you: your roles and your write scope. Nothing is written before the approval."""
    change = change_of(request, x_actor, x_reason, x_ticket, x_origin)
    table = await _read_file(request)
    rows = _file_rows(table)
    async with session(request, change) as s:
        row = await s.fetch(
            "upload file",
            store.UPLOAD_FILE,
            {
                "code": code,
                "header": table.header,
                "rows": Jsonb(rows),
                "key": None if key is None else key.strip().lower(),
                "full": full,
                "decimal_comma": table.decimal_comma,
            },
        )
    return FileRun.model_validate(_or_404(row, "source"))


@router.get("/sync-runs/file", operation_id="get_file_run", responses={404: _FILE_RUN_ERRORS[404]})
async def get_file_run(request: Request, run_id: Annotated[int, Query(ge=1, description="The run")]) -> FileRun:
    """The run of a CSV file: its columns, its first rows and its mapping."""
    async with session(request) as s:
        row = await s.fetch("select file run", store.FILE_RUN, {"run": run_id})
    return FileRun.model_validate(_or_404(row, "run"))


@router.put("/sync-runs/mapping", operation_id="set_file_run_mapping", responses=_FILE_RUN_ERRORS)
async def set_file_run_mapping(
    request: Request,
    body: RunMappingIn,
    run_id: Annotated[int, Query(ge=1, description="The run")],
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> FileRun:
    """Map the columns of a CSV file to the fields of items (record type `row`), before its plan or while the plan
    waits for you: a planned run is planned again. With `save`, the mapping is also saved on the source for the next
    file (administrators only)."""
    rows = [r.model_dump(mode="json") for r in body.rows]
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "set file run mapping", store.SET_RUN_MAPPING, {"run": run_id, "rows": Jsonb(rows), "save": body.save}
        )
    return FileRun.model_validate(_or_404(row, "run"))


@router.post("/sync-runs/plan", operation_id="plan_file_run", responses=_FILE_RUN_ERRORS)
async def plan_file_run(
    request: Request,
    run_id: Annotated[int, Query(ge=1, description="The run")],
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Run:
    """Plan the run of a CSV file (the dry run): the job maps, matches and plans it, then it waits at `planned` with
    its plan (`GET /sync-runs/items`). Nothing is written. A run already planned is returned as it is."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("plan file run", store.PLAN_FILE_RUN, {"run": run_id})
    return Run.model_validate(_or_404(row, "run"))


# --- The JSON bundle (step 8, ADR 0034) ------------------------------------------------------------------------------

# The body of load_bundle is read and checked by the route (cairn.recon.bundle, shared with the command line loader);
# these models only describe it in openapi.json.


class BundleIdentifier(BaseModel):
    kind: str = Field(description="An identifier kind, e.g. `serial_number`")
    value: str


class BundleLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rel_type: str = Field(description="A relationship type, e.g. `runs_on`")
    to: str | None = Field(default=None, description="The key of another item of the bundle")
    to_identifier: BundleIdentifier | None = Field(default=None, description="Or an item found by an identifier")
    direction: Literal["out", "in"] = Field(default="out", description="`out`: this item is the source")


class BundleItem(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    key: str = Field(min_length=1, max_length=500, description="The id of the item in the bundle")
    class_: str = Field(alias="class", description="The class code, e.g. `server`")
    name: str
    lifecycle: str | None = None
    organization: str | None = Field(default=None, description="The owner: a name or a path, e.g. `Group/Retail`")
    attrs: dict[str, JsonValue] | None = None
    identifiers: dict[str, JsonValue] | None = Field(default=None, description="A value or a list of values per kind")
    links: list[BundleLink] = Field(default_factory=list)


class BundleRelationship(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    from_: str = Field(alias="from", description="The key of the item the relationship starts from")
    rel_type: str
    to: str = Field(description="The key of another item of the bundle")
    direction: Literal["out", "in"] = "out"


class BundleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: SourceCode = Field(description="The code of a push source with the mapping row `identity`")
    full: bool = Field(default=False, description="The bundle holds every item of the source")
    cis: list[BundleItem] = Field(min_length=1)
    relationships: list[BundleRelationship] = Field(default_factory=list)


class BundleLoaded(BaseModel):
    run: Run = Field(description="The run of the bundle: `loaded`, the worker plans and applies it")
    items: int = Field(description="Items in the bundle")
    relationships: int = Field(description="Relationships given apart from the items (`relationships`)")


_BUNDLE_BODY: dict[str, object] = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": _inline(BundleIn.model_json_schema(by_alias=True))}},
        "description": f"At most {MAX_BYTES // (1024 * 1024)} MiB; a larger bundle: `python -m cairn.recon.load`",
    }
}


@router.post(
    "/imports/bundle",
    operation_id="load_bundle",
    status_code=201,
    openapi_extra=_BUNDLE_BODY,
    responses={
        **_RUN_ERRORS,
        413: {"description": f"The body is larger than {MAX_BYTES // (1024 * 1024)} MiB"},
        422: {"description": "The bundle has problems (every one is listed), or a rule refuses the run"},
    },
)
async def load_bundle(
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> BundleLoaded:
    """Load a JSON bundle of items and their links (Cairn's own field names) as one run of its source, as the push API
    would: the run is `loaded`, and the worker plans and applies it. A link to a key that is not in the bundle is a
    problem: nothing is loaded, and the answer lists every problem. Loading the same bundle again changes nothing."""
    raw = await _read_body(request, MAX_BYTES, "the bundle is too large: load it with python -m cairn.recon.load")
    try:
        found = bundle.parse(json.loads(raw))
    except bundle.BundleError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"the bundle was not loaded: {exc}") from None
    except ValueError, RecursionError:  # RecursionError: JSON nested too deeply
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "the bundle is not JSON") from None
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "load bundle",
            store.LOAD_BUNDLE,
            {"code": found.source, "full": found.full, "records": Jsonb(found.records)},
        )
    run = Run.model_validate(_or_404(row, "source"))
    return BundleLoaded(run=run, items=len(found.records), relationships=found.relationships)


# --- Application delivery sources, step 2: links from a record to an item (roadmap 8.2, ADR 0050) -------------------

LinkMethod = Literal["manual", "suggestion", "rule", "chain"]
RecordFilter = Literal["all", "to_link", "ignored"]


class RecordSeen(BaseModel):
    """A record as its source last gave it. Only for those who may read the records of its source."""

    name: str | None = Field(description="The name the mapping gave it, if any")
    last_seen_at: datetime
    gone: bool = Field(
        description="The source no longer sends it: marked gone, missing in as many full runs as the source allows,"
        " or not seen for longer than the source's `stale_after_hours`"
    )
    summary: dict[str, JsonValue] | None = Field(
        description="Up to 12 text, number and true/false fields of the record, by key; null when you may not read"
        " its payload"
    )
    url: str | None = Field(
        description="The address of the record in its tool (http or https); null when it has none, or when you may"
        " not read its payload"
    )


class RecordLink(BaseModel):
    record_id: int
    source: str
    source_label: str
    record_type: str
    key: str
    role: str = Field(description="A code of the list `record_link_role`")
    role_label: str
    method: LinkMethod = Field(description="How the link was made")
    evidence: dict[str, JsonValue] | None = Field(description="For `suggestion`, `rule` and `chain`: what matched")
    linked_by: str
    linked_at: datetime
    item: ItemRef = Field(description="The item the record is linked to")
    own: bool = Field(description="The link is on this item; false: on one of its components or instances")
    record: RecordSeen | None = Field(description="Null when you may not read the records of the source")


class LinkRefusal(BaseModel):
    record_id: int
    source: str
    source_label: str
    record_type: str
    key: str
    refused_by: str
    refused_at: datetime


class LinkChange(BaseModel):
    kind: Literal["link", "refusal"]
    op: Literal["I", "U", "D"] = Field(description="Added, changed or removed")
    at: datetime
    record_id: int
    source_label: str | None
    record_type: str | None
    key: str | None
    role_label: str | None = Field(description="For a link: its role")
    actor: str | None
    reason: str | None
    ticket: str | None


class LinkRole(BaseModel):
    code: str
    label: str


class RecordLinks(BaseModel):
    ci_id: uuid.UUID
    name: str
    class_: str = Field(alias="class")
    may_change: bool = Field(description="You may link and unlink records of this item")
    roles: list[LinkRole] = Field(description="The roles a new link may take")
    links: list[RecordLink] = Field(
        description="By source; on an application also, read only, the links of its components and instances"
    )
    refusals: list[LinkRefusal] = Field(description="Links a person said are wrong")
    history: list[LinkChange] = Field(description="The last 50 changes of the links of this item, newest first")

    model_config = ConfigDict(populate_by_name=True)


class RecordLinksIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_ids: list[Annotated[int, Field(ge=1)]] = Field(min_length=1, max_length=100, description="The records")
    role: str = Field(min_length=1, max_length=50, description="A code of the list `record_link_role`")


class RecordLinkRef(BaseModel):
    item: ItemRef | None = Field(description="Null when the item is deleted for good")
    role: str
    role_label: str
    method: LinkMethod


class SourceRecordItem(BaseModel):
    id: int
    source: str
    source_label: str
    record_type: str
    key: str
    decision: Literal["link", "create", "ignore"] | None = Field(description="The decision of the review, if any")
    record: RecordSeen | None
    item: ItemRef | None = Field(description="The item the reconciliation linked it to, when you may read it")
    links: list[RecordLinkRef] = Field(description="The items it is linked to that you may read")


class SourceRecordPage(BaseModel):
    source: str | None
    items: list[SourceRecordItem] = Field(description="By source, type and key")
    limit: int
    offset: int
    more: bool


_LINK_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Your roles or your write scope do not allow changing this item"},
    404: {"description": "No such item that you may read, or no such link"},
    422: {"description": "An unknown record or role, a deleted item, or invalid request"},
}


@router.get("/cis/{ci_id}/record-links", operation_id="ci_record_links", responses={404: {"description": "No such CI"}})
async def ci_record_links(ci_id: uuid.UUID, request: Request) -> RecordLinks:
    """The records of the delivery tools linked to an item (a Git repository, a Sonar project, a package), with how
    each link was made, the refused links and the last changes. On an application, also the links of its components
    and instances, read only."""
    async with session(request) as s:
        row = await s.fetch("select record links", store.CI_RECORD_LINKS, {"ci": ci_id})
    return RecordLinks.model_validate(_or_404(row, "CI"))


@router.post("/cis/{ci_id}/record-links", operation_id="add_record_links", responses=_LINK_ERRORS)
async def add_record_links(
    ci_id: uuid.UUID,
    body: RecordLinksIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> RecordLinks:
    """Link records to an item by hand, with a role. A record may be linked to several items. A record linked already
    takes the new role; a refusal of the same link goes. Returns the links of the item."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "add record links", store.ADD_RECORD_LINKS, {"ci": ci_id, "records": body.record_ids, "role": body.role}
        )
    return RecordLinks.model_validate(_or_404(row, "CI"))


@router.delete("/cis/{ci_id}/record-links/{record_id}", operation_id="remove_record_link", responses=_LINK_ERRORS)
async def remove_record_link(
    ci_id: uuid.UUID,
    record_id: int,
    request: Request,
    wrong: Annotated[
        bool, Query(description="The link is wrong: also refuse it, so that no suggestion offers it again")
    ] = False,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> RecordLinks:
    """Remove the link of a record and an item (it stays in the history). A link found from another link is removed
    with that link, or marked wrong. Returns the links of the item."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "remove record link", store.REMOVE_RECORD_LINK, {"ci": ci_id, "record": record_id, "wrong": wrong}
        )
    return RecordLinks.model_validate(_or_404(row, "link"))


@router.delete("/cis/{ci_id}/record-refusals/{record_id}", operation_id="remove_link_refusal", responses=_LINK_ERRORS)
async def remove_link_refusal(
    ci_id: uuid.UUID,
    record_id: int,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> RecordLinks:
    """Remove a refusal: the link may be suggested again. Returns the links of the item."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("remove link refusal", store.REMOVE_LINK_REFUSAL, {"ci": ci_id, "record": record_id})
    return RecordLinks.model_validate(_or_404(row, "refusal"))


@router.get("/source-records", operation_id="list_source_records", responses={404: {"description": _NOT_FOUND}})
async def list_source_records(
    request: Request,
    source: Annotated[
        str | None, Query(max_length=63, description="Only the records of this source (its code)")
    ] = None,
    q: Annotated[
        str | None, Query(min_length=1, max_length=200, description="A part of the key, of the name or of the URL")
    ] = None,
    filter_: Annotated[
        RecordFilter,
        Query(
            alias="filter",
            description="`to_link`: records with no item and not ignored; `ignored`: records a person ignored",
        ),
    ] = "all",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> SourceRecordPage:
    """Records of the sources whose records you may read (administrators, and people with write access to the
    organization of the source), with the items they are linked to: the search of "Link a source" and the page
    "Records to link". Records of people, teams and software lists are left out."""
    async with session(request) as s:
        row = await s.fetch(
            "list source records",
            store.SOURCE_RECORDS,
            {"source": source, "q": q, "filter": filter_, "limit": limit, "offset": offset},
        )
    return SourceRecordPage.model_validate(_or_404(row, "source"))
