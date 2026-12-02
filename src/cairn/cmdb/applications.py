"""Product owners declare applications: environments, servers and the software components of an SBOM.

The work is done by SQL functions (migration 0006). This file checks the shape of the request (including that
an SBOM is CycloneDX 1.5 or 1.6) and returns what the database answers.
"""

import json
import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from cairn.cmdb import store
from cairn.cmdb.api import Actor, Reason, Ticket, _change

router = APIRouter(tags=["applications"])

SBOM_VERSIONS = ("1.5", "1.6")  # CycloneDX spec versions accepted
MAX_SBOM_BYTES = 64 * 1024 * 1024

_ERRORS: dict[int | str, dict[str, object]] = {
    404: {"description": "No such application or application instance"},
    422: {"description": "Invalid request, unknown server, or not a CycloneDX 1.5/1.6 JSON document"},
}

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ApplicationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    owner: Name = Field(description="The product owner, as free text until sign-in exists (#12)")
    business_criticality: int = Field(ge=1, le=4, description="1 is the most critical, 4 the least")
    environments: list[Name] = Field(min_length=1, max_length=50, description="e.g. `prod`, `test`")


class ServersIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_ids: list[uuid.UUID] = Field(min_length=1, max_length=500, description="Existing servers or VMs")


class Named(BaseModel):
    id: uuid.UUID
    name: str


class Host(Named):
    class_: str = Field(alias="class")

    model_config = ConfigDict(populate_by_name=True)


class Component(Named):
    purl: str
    version: str | None


class Environment(BaseModel):
    environment: str
    instance: Named
    servers: list[Host]
    components: list[Component]


class Application(Named):
    owner: str
    business_criticality: int
    business_services: list[Named]
    environments: list[Environment]


class SbomResult(BaseModel):
    components: int = Field(description="Distinct components with a purl in the SBOM, nested ones included")
    software_created: int
    linked: int = Field(description="Links created to the instance")
    unlinked: int = Field(description="Links ended because the component is no longer in the SBOM (history kept)")
    unchanged: int
    skipped_without_purl: int = Field(description="Components with no purl: they cannot be matched, so not recorded")


def _422(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail)


def _check_components(components: object, where: str) -> None:
    """Shape of the `components` array, nested levels included (iterative: the depth is not bounded by us)."""
    stack: list[tuple[object, str]] = [(components, where)]
    while stack:
        items, path = stack.pop()
        if not isinstance(items, list):
            raise _422(f"{path} must be an array")
        for n, item in enumerate(items):
            here = f"{path}[{n}]"
            if not isinstance(item, dict):
                raise _422(f"{here} must be an object")
            for key in ("name", "group", "version", "purl"):
                if key in item and not isinstance(item[key], str):
                    raise _422(f"{here}.{key} must be a string")
            purl = item.get("purl")
            if isinstance(purl, str) and purl != "" and not (purl.startswith("pkg:") and "/" in purl):
                raise _422(f"{here}.purl is not a package URL")
            if "components" in item:
                stack.append((item["components"], f"{here}.components"))


def parse_sbom(raw: bytes) -> dict[str, JsonValue]:
    """The CycloneDX document, or a 422 saying what is wrong."""
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise _422("the body is not valid JSON") from exc
    if not isinstance(doc, dict) or doc.get("bomFormat") != "CycloneDX":
        raise _422("not a CycloneDX document: bomFormat must be CycloneDX")
    if doc.get("specVersion") not in SBOM_VERSIONS:
        raise _422(f"unsupported CycloneDX specVersion: accepted are {', '.join(SBOM_VERSIONS)}")
    _check_components(doc.get("components", []), "components")
    return doc


@router.post("/applications", operation_id="declare_application", status_code=201, responses={422: _ERRORS[422]})
async def declare_application(
    body: ApplicationIn, request: Request, x_actor: Actor = None, x_reason: Reason = None, x_ticket: Ticket = None
) -> Application:
    """Create the application, its business service and one application instance per environment."""
    async with store.session(request, _change(x_actor, x_reason, x_ticket)) as s:
        app_id = await s.fetch(
            "declare application",
            store.DECLARE_APPLICATION,
            {
                "name": body.name,
                "owner": body.owner,
                "criticality": body.business_criticality,
                "envs": body.environments,
            },
        )
        row = await s.fetch("select application", store.APPLICATION_DETAIL, {"id": app_id})
    return Application.model_validate(row)


@router.get("/applications/{app_id}", operation_id="get_application", responses={404: _ERRORS[404]})
async def get_application(app_id: uuid.UUID, request: Request) -> Application:
    """The application with its environments, and for each its instance, servers and software components."""
    async with store.session(request) as s:
        row = await s.fetch("select application", store.APPLICATION_DETAIL, {"id": app_id})
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "application not found")
    return Application.model_validate(row)


async def _application_of(s: store.Session, instance_id: uuid.UUID) -> uuid.UUID:
    row = await s.fetch("select instance application", store.INSTANCE_APPLICATION, {"id": instance_id})
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "application instance not found")
    return uuid.UUID(str(row))


@router.post(
    "/application-instances/{instance_id}/servers",
    operation_id="attach_servers",
    responses={404: _ERRORS[404], 422: _ERRORS[422]},
)
async def attach_servers(
    instance_id: uuid.UUID,
    body: ServersIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
) -> Application:
    """Make the instance run on these servers (`runs on`). Unknown servers fail the whole call with 422."""
    async with store.session(request, _change(x_actor, x_reason, x_ticket)) as s:
        app_id = await _application_of(s, instance_id)
        await s.fetch("attach servers", store.ATTACH_SERVERS, {"instance": instance_id, "servers": body.server_ids})
        row = await s.fetch("select application", store.APPLICATION_DETAIL, {"id": app_id})
    return Application.model_validate(row)


@router.post(
    "/application-instances/{instance_id}/sbom",
    operation_id="upload_sbom",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": {"type": "object", "description": "CycloneDX 1.5 or 1.6"}}},
        }
    },
    responses={404: _ERRORS[404], 413: {"description": "SBOM too large"}, 422: _ERRORS[422]},
)
async def upload_sbom(
    instance_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
) -> SbomResult:
    """Make the software of the instance equal to the components of a CycloneDX SBOM (JSON).

    Each component with a package URL becomes a software CI (one per purl) linked to the instance. Uploading the
    same SBOM again changes nothing; a component that is gone has its link ended, and the history keeps it.
    """
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_SBOM_BYTES:
            raise HTTPException(413, "SBOM too large")
    bom = parse_sbom(bytes(raw))
    async with store.session(request, _change(x_actor, x_reason, x_ticket)) as s:
        await _application_of(s, instance_id)
        row = await s.fetch("apply sbom", store.APPLY_SBOM, {"instance": instance_id, "bom": store.json_param(bom)})
    return SbomResult.model_validate(row)
