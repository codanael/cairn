"""Public interface of the party module: organizations (a tree), teams, people and team memberships (roadmap 2.1 and
2.2, ADR 0015).

They are not CIs. The database checks the rules (no cycle in the tree or in the manager chain, kinds, active
references) and the rights (only `admin` and `importer` write; any Cairn role reads), and writes the history with the
change set of the request, as the cmdb module does (`cairn.cmdb.api.session`). Names and emails are personal data:
they never go into logs, spans or error messages.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from cairn.cmdb.api import Actor, Change, ChangeSet, Origin, Reason, Ticket, change_of, json_param, session
from cairn.party import store

router = APIRouter(tags=["party"])

_WRITERS = "Only administrators and importers change organizations, teams and people"
_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": _WRITERS},
    404: {
        "description": "No such organization, team or person, or one outside the organizations you may read (ADR 0017)"
    },
    409: {"description": "It changed since `row_version` (read it again), or the name, account or id is taken"},
    422: {"description": "A rule is broken (e.g. a cycle in the tree, an inactive organization), or invalid request"},
}
_WRITE: dict[int | str, dict[str, object]] = {403: _ERRORS[403], 409: _ERRORS[409], 422: _ERRORS[422]}
_CHANGE: dict[int | str, dict[str, object]] = {
    403: _ERRORS[403],
    404: _ERRORS[404],
    409: _ERRORS[409],
    422: _ERRORS[422],
}

# A text with at least one character that is not a space (the database trims names).
_TEXT = r"^\s*\S[\s\S]*$"
Name = Annotated[str, Field(min_length=1, max_length=200, pattern=_TEXT)]
Email = Annotated[str, Field(max_length=320, pattern=r"^[^@\s]+@[^@\s]+$", description="Personal data")]
Username = Annotated[
    str, Field(max_length=200, pattern=_TEXT, description="The directory account (AD / LDAP), e.g. `jdoe`")
]
Subject = Annotated[
    str, Field(max_length=200, pattern=_TEXT, description="Keycloak subject (`sub`), to map a signed-in user")
]
ExternalId = Annotated[
    str, Field(max_length=500, pattern=_TEXT, description="The id in the source directory, for imports")
]
RowVersion = Annotated[
    int | None,
    Field(default=None, ge=1, le=2_147_483_647, description="Change it only if it is still at this version; else 409"),
]
TeamRole = Literal["member", "lead"]
IncludeInactive = Annotated[bool, Query(description="Also list inactive (deactivated) ones")]


class PartyRef(BaseModel):
    """An organization, a team or a person, in short."""

    id: uuid.UUID
    name: str
    active: bool


# --- Organizations ---------------------------------------------------------------------------------------------------


class OrganizationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    parent_id: uuid.UUID | None = Field(default=None, description="The parent organization; null for a root")
    external_id: ExternalId | None = None


class OrganizationPatch(BaseModel):
    """Changes to an organization: only the fields sent change; `parent_id: null` makes it a root."""

    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    parent_id: uuid.UUID | None = None
    external_id: ExternalId | None = None
    active: bool | None = Field(default=None, description="`false` deactivates it, `true` makes it active again")
    row_version: RowVersion = None


class Organization(BaseModel):
    id: uuid.UUID
    name: str
    parent_id: uuid.UUID | None
    external_id: str | None
    active: bool
    row_version: int
    created_at: datetime
    updated_at: datetime


class OrganizationDetail(Organization):
    ancestors: list[PartyRef] = Field(description="From the root down to the parent")
    children: list[PartyRef] = Field(description="Sub-organizations, by name, inactive ones included")
    teams: list[PartyRef] = Field(description="Teams of the organization, by name, inactive ones included")
    people_count: int = Field(description="Active people who belong to the organization")


class OrganizationNode(BaseModel):
    """One organization of the tree."""

    id: uuid.UUID
    name: str
    parent_id: uuid.UUID | None
    depth: int = Field(description="0 for a root, 1 for its sub-organizations, and so on")
    active: bool
    children: int = Field(description="Sub-organizations in this list")
    teams: int = Field(description="Active teams of the organization")
    people: int = Field(description="Active people who belong to the organization")


# --- Teams -----------------------------------------------------------------------------------------------------------


class TeamIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    organization_id: uuid.UUID = Field(description="The organization the team belongs to")
    external_id: ExternalId | None = None


class TeamPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    organization_id: uuid.UUID | None = None
    external_id: ExternalId | None = None
    active: bool | None = Field(default=None, description="`false` deactivates it, `true` makes it active again")
    row_version: RowVersion = None


class Team(BaseModel):
    id: uuid.UUID
    name: str
    organization_id: uuid.UUID
    external_id: str | None
    active: bool
    row_version: int
    created_at: datetime
    updated_at: datetime


class TeamMember(BaseModel):
    id: uuid.UUID
    person: PartyRef
    role: TeamRole
    row_version: int


class TeamDetail(Team):
    organization: PartyRef
    members: list[TeamMember] = Field(description="Leads first, then by name")


class TeamSummary(BaseModel):
    id: uuid.UUID
    name: str
    active: bool
    organization: PartyRef
    members: int = Field(description="Number of members")


class TeamPage(BaseModel):
    items: list[TeamSummary]
    total: int = Field(description="Number of teams that match, all pages together")
    limit: int
    offset: int


class MembershipIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    person_id: uuid.UUID
    role: TeamRole = "member"


class MembershipPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: TeamRole
    row_version: RowVersion = None


class Membership(BaseModel):
    id: uuid.UUID
    team_id: uuid.UUID
    person_id: uuid.UUID
    role: TeamRole
    row_version: int
    created_at: datetime
    updated_at: datetime


# --- People ----------------------------------------------------------------------------------------------------------


class PersonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name = Field(description="Display name. Personal data")
    email: Email | None = None
    username: Username | None = None
    keycloak_subject: Subject | None = None
    external_id: ExternalId | None = None
    organization_id: uuid.UUID | None = Field(default=None, description="The organization the person belongs to")
    manager_id: uuid.UUID | None = Field(default=None, description="The person's manager")


class PersonPatch(BaseModel):
    """Changes to a person: only the fields sent change; a field sent as null is cleared."""

    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    email: Email | None = None
    username: Username | None = None
    keycloak_subject: Subject | None = None
    external_id: ExternalId | None = None
    organization_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None
    active: bool | None = Field(default=None, description="`false` deactivates the person, `true` makes them active")
    row_version: RowVersion = None


class Person(BaseModel):
    id: uuid.UUID
    name: str
    email: str | None
    username: str | None
    keycloak_subject: str | None
    external_id: str | None
    organization_id: uuid.UUID | None
    manager_id: uuid.UUID | None
    active: bool
    row_version: int
    created_at: datetime
    updated_at: datetime


class PersonTeam(BaseModel):
    team: PartyRef
    organization: PartyRef = Field(description="The organization of the team")
    role: TeamRole


class PersonDetail(Person):
    organization: PartyRef | None
    manager: PartyRef | None
    teams: list[PersonTeam] = Field(description="The teams the person is in, by name")
    reports: list[PartyRef] = Field(description="The active people this person manages, by name")


class PersonSummary(BaseModel):
    id: uuid.UUID
    name: str
    email: str | None
    active: bool
    organization: PartyRef | None


class PersonPage(BaseModel):
    items: list[PersonSummary]
    total: int = Field(description="Number of people that match, all pages together")
    limit: int
    offset: int


# --- History ---------------------------------------------------------------------------------------------------------


class PartyVersion(BaseModel):
    entity: Literal["party", "team_member"] = Field(description="`party`, or `team_member` for a membership")
    entity_id: uuid.UUID
    version: int
    op: Literal["I", "U", "D"] = Field(description="`I` insert, `U` update, `D` delete (a removed member)")
    at: datetime
    diff: dict[str, JsonValue] = Field(description='`{"field": [old, new]}`')
    refs: dict[str, str] = Field(description="Names of the parties whose ids appear in `diff`, by id")
    change_set: ChangeSet


# --- Helpers ---------------------------------------------------------------------------------------------------------


def _or_404(row: object | None, what: str) -> object:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")
    return row


def _changed(row: object | None, what: str) -> object:
    if isinstance(row, dict) and row.get("conflict") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, f"the {what} was changed by someone else: read it again")
    return _or_404(row, what)


def _as_list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise TypeError("expected a JSON array")
    return value


def _patch(body: BaseModel, required: set[str], renames: dict[str, str] | None = None) -> dict[str, object]:
    """The fields sent, as the database names them. A field in `required` cannot be cleared."""
    sent = body.model_dump(mode="json", include=body.model_fields_set - {"row_version"})
    for name in sorted(required):
        if name in sent and sent[name] is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{name} cannot be empty")
    return {(renames or {}).get(k, k): v for k, v in sent.items()}


def _new(kind: str, name: str, **fields: object) -> dict[str, object]:
    columns = ("parent_id", "manager_id", "email", "username", "keycloak_subject", "external_id")
    return {"kind": kind, "name": name, **dict.fromkeys(columns), **fields}


async def _update(
    request: Request, kind: str, party_id: uuid.UUID, patch: dict[str, object], row_version: int | None, change: Change
) -> object:
    async with session(request, change) as s:
        row = await s.fetch(
            f"update {kind}",
            store.UPDATE_PARTY,
            {"id": party_id, "kind": kind, "patch": json_param(patch), "row_version": row_version},
        )
    return _changed(row, kind)


async def _deactivate(request: Request, kind: str, party_id: uuid.UUID, change: Change) -> Response:
    async with session(request, change) as s:
        _or_404(await s.fetch(f"deactivate {kind}", store.DEACTIVATE_PARTY, {"id": party_id, "kind": kind}), kind)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _read(request: Request, name: str, sql: str, params: dict[str, object]) -> object | None:
    async with session(request) as s:
        return await s.fetch(name, sql, params)


# --- Organizations ---------------------------------------------------------------------------------------------------


@router.get("/organizations/tree", operation_id="organization_tree")
async def organization_tree(request: Request, include_inactive: IncludeInactive = False) -> list[OrganizationNode]:
    """Every organization, depth first, sub-organizations by name under their parent."""
    row = await _read(request, "organization tree", store.ORGANIZATION_TREE, {"all": include_inactive})
    return [OrganizationNode.model_validate(v) for v in _as_list(row)]


@router.post("/organizations", operation_id="create_organization", status_code=201, responses=_WRITE)
async def create_organization(
    body: OrganizationIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Organization:
    """Create an organization, as a root or under a parent organization."""
    params = _new("organization", body.name, parent_id=body.parent_id, external_id=body.external_id)
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("insert organization", store.CREATE_PARTY, params)
    return Organization.model_validate(row)


@router.get("/organizations/{organization_id}", operation_id="get_organization", responses={404: _ERRORS[404]})
async def get_organization(organization_id: uuid.UUID, request: Request) -> OrganizationDetail:
    """An organization, active or not, with its ancestors, sub-organizations and teams."""
    row = await _read(request, "select organization", store.GET_ORGANIZATION, {"id": organization_id})
    return OrganizationDetail.model_validate(_or_404(row, "organization"))


@router.patch("/organizations/{organization_id}", operation_id="update_organization", responses=_CHANGE)
async def update_organization(
    organization_id: uuid.UUID,
    body: OrganizationPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Organization:
    """Rename, move (a cycle is refused), deactivate or activate an organization.

    Send the `row_version` you read so that a change made in the meantime is not overwritten: then 409.
    """
    patch = _patch(body, {"name", "active"})
    change = change_of(request, x_actor, x_reason, x_ticket, x_origin)
    row = await _update(request, "organization", organization_id, patch, body.row_version, change)
    return Organization.model_validate(row)


@router.delete(
    "/organizations/{organization_id}",
    operation_id="deactivate_organization",
    status_code=204,
    responses={403: _ERRORS[403], 404: _ERRORS[404], 422: _ERRORS[422]},
)
async def deactivate_organization(
    organization_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Deactivate an organization (it and its history stay).

    Refused while it has active parties under it, owns configuration items, or is their default owner.
    """
    change = change_of(request, x_actor, x_reason, x_ticket, x_origin)
    return await _deactivate(request, "organization", organization_id, change)


# --- Teams -----------------------------------------------------------------------------------------------------------


@router.get("/teams", operation_id="list_teams")
async def list_teams(
    request: Request,
    q: Annotated[str | None, Query(description="Case-insensitive part of the name", max_length=200)] = None,
    organization: Annotated[uuid.UUID | None, Query(description="Only the teams of this organization")] = None,
    include_inactive: IncludeInactive = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TeamPage:
    """A page of teams, sorted by name, with the total count."""
    params: dict[str, object] = {
        "q": q or None,
        "organization": organization,
        "all": include_inactive,
        "limit": limit,
        "offset": offset,
    }
    return TeamPage.model_validate(await _read(request, "list teams", store.LIST_TEAMS, params))


@router.post("/teams", operation_id="create_team", status_code=201, responses=_WRITE)
async def create_team(
    body: TeamIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Team:
    """Create a team in an organization."""
    params = _new("team", body.name, parent_id=body.organization_id, external_id=body.external_id)
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("insert team", store.CREATE_PARTY, params)
    return Team.model_validate(row)


@router.get("/teams/{team_id}", operation_id="get_team", responses={404: _ERRORS[404]})
async def get_team(team_id: uuid.UUID, request: Request) -> TeamDetail:
    """A team, active or not, with its organization and members."""
    row = await _read(request, "select team", store.GET_TEAM, {"id": team_id})
    return TeamDetail.model_validate(_or_404(row, "team"))


@router.patch("/teams/{team_id}", operation_id="update_team", responses=_CHANGE)
async def update_team(
    team_id: uuid.UUID,
    body: TeamPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Team:
    """Rename a team, move it to another organization, deactivate or activate it. 409 on a stale `row_version`."""
    patch = _patch(body, {"name", "active", "organization_id"}, {"organization_id": "parent_id"})
    change = change_of(request, x_actor, x_reason, x_ticket, x_origin)
    return Team.model_validate(await _update(request, "team", team_id, patch, body.row_version, change))


@router.delete(
    "/teams/{team_id}",
    operation_id="deactivate_team",
    status_code=204,
    responses={403: _ERRORS[403], 404: _ERRORS[404]},
)
async def deactivate_team(
    team_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Deactivate a team (it, its members and its history stay)."""
    return await _deactivate(request, "team", team_id, change_of(request, x_actor, x_reason, x_ticket, x_origin))


@router.post("/teams/{team_id}/members", operation_id="add_team_member", status_code=201, responses=_CHANGE)
async def add_team_member(
    team_id: uuid.UUID,
    body: MembershipIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Membership:
    """Add an active person to an active team, as a member or a lead. 404 when there is no such team, 409 when the
    person is in the team already, 422 for an unknown or inactive person or an inactive team."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "insert team member",
            store.ADD_MEMBER,
            {"team_id": team_id, "person_id": body.person_id, "role": body.role},
        )
    return Membership.model_validate(_or_404(row, "team"))


@router.patch("/teams/{team_id}/members/{person_id}", operation_id="update_team_member", responses=_CHANGE)
async def update_team_member(
    team_id: uuid.UUID,
    person_id: uuid.UUID,
    body: MembershipPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Membership:
    """Change the role of a person in a team. 409 on a stale `row_version`."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "update team member",
            store.UPDATE_MEMBER,
            {"team_id": team_id, "person_id": person_id, "role": body.role, "row_version": body.row_version},
        )
    return Membership.model_validate(_changed(row, "membership"))


@router.delete(
    "/teams/{team_id}/members/{person_id}",
    operation_id="remove_team_member",
    status_code=204,
    responses={403: _ERRORS[403], 404: _ERRORS[404]},
)
async def remove_team_member(
    team_id: uuid.UUID,
    person_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Remove a person from a team. The history of the membership stays."""
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("delete team member", store.REMOVE_MEMBER, {"team_id": team_id, "person_id": person_id})
    _or_404(row, "membership")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- People ----------------------------------------------------------------------------------------------------------


@router.get("/people", operation_id="list_people")
async def list_people(
    request: Request,
    q: Annotated[str | None, Query(description="Case-insensitive part of the name", max_length=200)] = None,
    organization: Annotated[uuid.UUID | None, Query(description="Only the people of this organization")] = None,
    include_inactive: IncludeInactive = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PersonPage:
    """Search people by part of their name: a page sorted by name, with the total count."""
    params: dict[str, object] = {
        "q": q or None,
        "organization": organization,
        "all": include_inactive,
        "limit": limit,
        "offset": offset,
    }
    return PersonPage.model_validate(await _read(request, "list people", store.LIST_PEOPLE, params))


@router.post("/people", operation_id="create_person", status_code=201, responses=_WRITE)
async def create_person(
    body: PersonIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Person:
    """Create a person. Keep only what Cairn needs: they are personal data."""
    params = _new(
        "person",
        body.name,
        parent_id=body.organization_id,
        manager_id=body.manager_id,
        email=body.email,
        username=body.username,
        keycloak_subject=body.keycloak_subject,
        external_id=body.external_id,
    )
    async with session(request, change_of(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("insert person", store.CREATE_PARTY, params)
    return Person.model_validate(row)


@router.get("/people/{person_id}", operation_id="get_person", responses={404: _ERRORS[404]})
async def get_person(person_id: uuid.UUID, request: Request) -> PersonDetail:
    """A person, active or not, with their organization, manager, teams and the people they manage."""
    row = await _read(request, "select person", store.GET_PERSON, {"id": person_id})
    return PersonDetail.model_validate(_or_404(row, "person"))


@router.patch("/people/{person_id}", operation_id="update_person", responses=_CHANGE)
async def update_person(
    person_id: uuid.UUID,
    body: PersonPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Person:
    """Change a person (a cycle of managers is refused), deactivate or activate them. 409 on a stale `row_version`."""
    patch = _patch(body, {"name", "active"}, {"organization_id": "parent_id"})
    change = change_of(request, x_actor, x_reason, x_ticket, x_origin)
    return Person.model_validate(await _update(request, "person", person_id, patch, body.row_version, change))


@router.delete(
    "/people/{person_id}",
    operation_id="deactivate_person",
    status_code=204,
    responses={403: _ERRORS[403], 404: _ERRORS[404]},
)
async def deactivate_person(
    person_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Deactivate a person (they and their history stay)."""
    return await _deactivate(request, "person", person_id, change_of(request, x_actor, x_reason, x_ticket, x_origin))


# --- History ---------------------------------------------------------------------------------------------------------


@router.get("/parties/{party_id}/history", operation_id="party_history", responses={404: _ERRORS[404]})
async def party_history(party_id: uuid.UUID, request: Request) -> list[PartyVersion]:
    """Versions of an organization, team or person and of its memberships, oldest first, with who, when and why."""
    row = await _read(request, "party history", store.HISTORY, {"id": party_id})
    return [PartyVersion.model_validate(v) for v in _as_list(_or_404(row, "party"))]
