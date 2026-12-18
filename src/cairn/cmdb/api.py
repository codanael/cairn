"""Public interface of the CMDB module: the HTTP router for CIs, relationships, impact and history.

Other modules import only this file. Validation of attributes and of class pairs is done by the database
(see migrations 0002 and 0003); this file checks the shape of the request and returns rows.
"""

import re
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack
from dataclasses import replace
from datetime import UTC, date, datetime, time
from typing import Annotated, Literal
from urllib.parse import unquote

from fastapi import APIRouter, Header, HTTPException, Path, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, field_validator, model_validator

from cairn.auth.api import LOGGED_READ_POST, READ_ONLY_POST, identity, keep_in_api_log
from cairn.cmdb import csv_rows, export, store
from cairn.cmdb import query as query_format

router = APIRouter(tags=["cmdb"])

DUPLICATE_COUNT = store.DUPLICATE_COUNT
"""The number of pairs of `GET /reports/duplicates` with its defaults, as a scalar subquery (a constant fragment that
needs the parameter `class`, null): the "To do" counts of Home (`GET /home/todo`) give the number of the page."""

_ERRORS: dict[int | str, dict[str, object]] = {
    403: {
        "description": "Your roles do not allow this action on this class (see `GET /me/rights`), or you have no "
        "write access to the organization of the item (see `GET /me/organizations`)"
    },
    404: {"description": "No such item, or an item of an organization you may not read (ADR 0017)"},
    409: {"description": "The CI changed since `row_version`: read it again"},
    422: {"description": "Unknown attribute, wrong type, class pair no rule allows, or invalid request"},
}


_DUPLICATE = (
    "An identifier or a value a uniqueness rule covers is already used by another item (ADR 0024); the message names "
    "that item only when you may read it"
)

Criticality = Literal["critical", "high", "medium", "low"]
"""Business criticality of a CI (ADR 0018), from the highest to the lowest."""

EolStatus = Literal["ended", "ending_soon", "supported", "unknown"]
"""Where an end of support date stands (ADR 0021): `ended` once passed, `ending_soon` within 180 days (or the window of
the report), `supported` after, `unknown` without a date."""

ModelKind = Literal["hardware", "os", "software", "appliance"]
"""The kind of a product model (ADR 0021). It never changes."""


class ProductModelRef(BaseModel):
    """A product model as an item shows it."""

    id: uuid.UUID
    manufacturer: str
    name: str
    version: str = Field(description="Empty when the model has no version")
    kind: ModelKind
    end_of_support: date | None
    end_of_extended_support: date | None
    eol_status: EolStatus


IdentifierKindCode = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$", min_length=1, max_length=50)]


class IdentifierIn(BaseModel):
    """An identifier of a CI (ADR 0024): its kind (`GET /identifier-kinds`) and its value as written."""

    model_config = ConfigDict(extra="forbid")
    kind: IdentifierKindCode
    value: str = Field(min_length=1, max_length=500)
    source: str | None = Field(default=None, max_length=100, description="Where the value comes from (free text)")


class Identifier(BaseModel):
    id: uuid.UUID
    kind: str
    kind_label: str
    value: str = Field(description="As written")
    normalized: str = Field(description="As it compares: the kind says how (case, separators of a MAC address...)")
    source: str | None
    row_version: int
    created_at: datetime
    updated_at: datetime


class CIIn(BaseModel):
    """A CI to create. `attrs` must be defined by the class (or an ancestor) and well typed."""

    model_config = ConfigDict(extra="forbid")
    class_: str = Field(alias="class", description="Code of a concrete class, e.g. `server`")
    name: str = Field(min_length=1)
    lifecycle: str | None = Field(default=None, description="Lifecycle state code; the database default is `planned`")
    attrs: dict[str, JsonValue] = Field(default_factory=dict)
    organization_id: uuid.UUID | None = Field(
        default=None,
        description="The active organization that owns the CI (ADR 0017). Without it: the caller's only write grant "
        "when the write scope is checked (422 when they have several: choose one), else the default organization",
    )
    criticality: Criticality | None = Field(default=None, description="Business criticality (ADR 0018)")
    product_model_id: uuid.UUID | None = Field(
        default=None, description="Its product model, of a kind its class takes (`GET /classes/{code}/model-kinds`)"
    )
    os_model_id: uuid.UUID | None = Field(
        default=None, description="The product model of its operating system, of a kind its class takes"
    )
    identifiers: list[IdentifierIn] | None = Field(
        default=None, max_length=100, description="Its identifiers (ADR 0024), checked against the uniqueness rules"
    )


class CIPatch(BaseModel):
    """Changes to a CI. `attrs` is a merge patch: a key set to null is removed."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1)
    lifecycle: str | None = None
    attrs: dict[str, JsonValue] | None = None
    organization_id: uuid.UUID | None = Field(
        default=None, description="Move the CI to this active organization (ADR 0017)"
    )
    criticality: Criticality | None = Field(
        default=None, description="Business criticality (ADR 0018). Sent as null, it removes the criticality"
    )
    product_model_id: uuid.UUID | None = Field(
        default=None, description="Its product model (ADR 0021). Sent as null, it removes the product model"
    )
    os_model_id: uuid.UUID | None = Field(
        default=None, description="The model of its operating system. Sent as null, it removes it"
    )
    identifiers: list[IdentifierIn] | None = Field(
        default=None,
        max_length=100,
        description="All the identifiers of the CI (ADR 0024): those it has and the list does not give are removed. "
        "Left out, they do not change. An entry without `source` keeps the source of the identifier. A change of "
        "identifiers (here or with `/cis/{ci_id}/identifiers`) gives the CI a new `row_version`",
    )
    row_version: int | None = Field(
        default=None, ge=1, le=2_147_483_647, description="Change the CI only if it is still at this version; else 409"
    )


class CIRef(BaseModel):
    id: uuid.UUID
    name: str
    class_: str = Field(alias="class")

    model_config = ConfigDict(populate_by_name=True)


class CI(BaseModel):
    id: uuid.UUID
    class_: str = Field(alias="class")
    name: str
    lifecycle: str
    attrs: dict[str, JsonValue]
    row_version: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    organization_id: uuid.UUID | None = Field(
        default=None, description="The organization that owns the CI (ADR 0017); always set in answers"
    )
    organization_name: str | None = Field(default=None, description="The name of that organization")
    criticality: Criticality | None = Field(default=None, description="Business criticality (ADR 0018); null: not set")
    location_path: list[CIRef] = Field(
        default_factory=list,
        description="The places the CI is in, from the outermost (a site) to the one it is located in directly "
        "(ADR 0019); empty when it is in no place. It stops below a place of an organization you may not read",
    )
    product_model: ProductModelRef | None = Field(default=None, description="Its product model (ADR 0021)")
    os_model: ProductModelRef | None = Field(default=None, description="The model of its operating system")
    end_of_support: date | None = Field(
        default=None, description="The earliest end of support of its product model and operating system"
    )
    eol_status: EolStatus = Field(default="unknown", description="Where `end_of_support` stands")
    identifiers: list[Identifier] = Field(default_factory=list, description="Its identifiers (ADR 0024)")

    model_config = ConfigDict(populate_by_name=True)


class RelationshipIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rel_type: str = Field(description="Code of a relationship type, e.g. `depends_on`")
    source_id: uuid.UUID
    target_id: uuid.UUID
    attrs: dict[str, JsonValue] = Field(
        default_factory=dict,
        description="Attributes the relationship type defines (ADR 0025, `GET /metamodel`), each of its type",
    )

    @model_validator(mode="after")
    def two_ends(self) -> RelationshipIn:
        """A CI is never linked to itself (a group in itself, ADR 0026); the database refuses it too."""
        if self.source_id == self.target_id:
            raise ValueError("a relationship links two different CIs")
        return self


class RelationshipPatch(BaseModel):
    """Changes to the attributes of a relationship (ADR 0025). Its type and its two ends never change."""

    model_config = ConfigDict(extra="forbid")
    attrs: dict[str, JsonValue] = Field(description="A merge patch: a key set to null is removed")
    row_version: int | None = Field(
        default=None,
        ge=1,
        le=2_147_483_647,
        description="Change the relationship only if it is still at this version; else 409",
    )


class Relationship(BaseModel):
    id: uuid.UUID
    rel_type: str
    source_id: uuid.UUID
    target_id: uuid.UUID
    attrs: dict[str, JsonValue]
    row_version: int
    created_at: datetime
    deleted_at: datetime | None


class ItemOwner(BaseModel):
    """A person or a team with the role `owner` on an item (party.ci_contact_info, as the caller)."""

    id: uuid.UUID
    kind: Literal["person", "team"]
    name: str


class ImpactedCI(BaseModel):
    id: uuid.UUID
    name: str
    class_: str = Field(alias="class")
    depth: int = Field(description="Number of relationships between the failing CI and this one (shortest route)")
    criticality: Criticality | None = Field(default=None, description="Business criticality (ADR 0018); null: not set")
    owners: list[ItemOwner] = Field(
        default_factory=list,
        description="The owners of the CI you may read, by name: for the mail before a maintenance (UX plan U13)",
    )
    severity: Literal["down", "degraded"] = Field(
        description="`down`: no working provider is left; `degraded`: a redundant provider still works"
    )
    path: list[uuid.UUID | None] = Field(
        description="CI ids from the failing CI to this one, both included; null for a CI of an organization you may "
        "not read"
    )
    via: list[str] = Field(description="Relationship types crossed along the path")
    outcome: Literal["stops", "keeps_working", "unknown"] | None = Field(
        default=None,
        description="For applications, instances and business services: from the stored HA data only. "
        "`unknown` when that data is missing, never safe. Null for other classes",
    )
    reason: str | None = Field(default=None, description="Why, in words")

    model_config = ConfigDict(populate_by_name=True)


class Impact(BaseModel):
    ci_id: uuid.UUID
    max_depth: int
    impacted: list[ImpactedCI] = Field(description="The impacted CIs you may read")
    hidden: int = Field(
        default=0,
        exclude_if=lambda v: v == 0,
        description="Impacted CIs of organizations you may not read: counted, not listed (ADR 0017). Only present "
        "when there are some",
    )
    counts: dict[str, int] = Field(
        default_factory=dict,
        exclude_if=lambda v: not v,
        description="With `summary`: the number of impacted CIs you may read, by class code (`impacted` is empty then)",
    )


class DependencyCI(BaseModel):
    id: uuid.UUID
    name: str
    class_: str = Field(alias="class")
    depth: int = Field(description="Number of relationships between this CI and the one it serves (shortest route)")
    criticality: Criticality | None = Field(default=None, description="Business criticality (ADR 0018); null: not set")
    owners: list[ItemOwner] = Field(
        default_factory=list,
        description="The owners of the CI you may read, by name: for the mail before a maintenance (UX plan U13)",
    )
    path: list[uuid.UUID | None] = Field(
        description="CI ids from the CI asked about to this one, both included; null for a CI of an organization you "
        "may not read"
    )
    via: list[str] = Field(description="Relationship types crossed along the path")

    model_config = ConfigDict(populate_by_name=True)


class Dependencies(BaseModel):
    ci_id: uuid.UUID
    max_depth: int
    dependencies: list[DependencyCI] = Field(
        description="The CIs you may read whose failure impacts this CI, nearest first"
    )
    hidden: int = Field(
        default=0,
        exclude_if=lambda v: v == 0,
        description="Dependencies of organizations you may not read: counted, not listed (ADR 0017). Only present "
        "when there are some",
    )


GraphDirection = Literal["impact", "dependencies", "both"]


class GraphNode(BaseModel):
    key: str = Field(
        description="The key of the node in this answer: the CI id, or `hidden-N` for a CI of an organization you may "
        "not read. N follows the depth and the readable CI behind it, not the CI: a `hidden-N` key is only valid "
        "within this answer"
    )
    id: uuid.UUID | None = Field(description="The CI id; null for a hidden CI")
    name: str | None = Field(description="Null for a hidden CI")
    class_: str | None = Field(alias="class", description="Null for a hidden CI")
    hidden: bool = Field(description="A CI of an organization you may not read (ADR 0017)")
    impact_depth: int | None = Field(
        description="Depth in the impact of the CI asked about (0 for that CI); null when its failure does not reach it"
    )
    dependency_depth: int | None = Field(
        description="Depth in the dependencies of the CI asked about (0 for that CI); null when that CI does not "
        "depend on it"
    )

    model_config = ConfigDict(populate_by_name=True)


class GraphEdge(BaseModel):
    from_: str = Field(alias="from", description="Key of the node whose failure impacts the other one")
    to: str = Field(description="Key of the node that depends on `from`")
    rel_type: str = Field(description="Code of the relationship type")
    attrs: dict[str, JsonValue] | None = Field(
        default=None,
        exclude_if=lambda v: v is None,
        description="The attributes of the relationship (ADR 0025), between two items you may read. Only present "
        "when it has some",
    )

    model_config = ConfigDict(populate_by_name=True)


class Graph(BaseModel):
    """The impact and the dependencies of a CI as nodes and edges, to draw."""

    ci_id: uuid.UUID
    direction: GraphDirection
    max_depth: int
    max_nodes: int
    total: int = Field(description="Number of CIs reached by the walk (the CI asked about not counted), kept or not")
    hidden: int = Field(
        description="How many of them belong to organizations you may not read (ADR 0017). Such a CI is a node only "
        "when it lies on the path of a readable node; the others are only counted here"
    )
    truncated: bool = Field(
        description="True when a readable CI, or a hidden CI on its path, was left out to keep at most `max_nodes` "
        "nodes"
    )
    nodes: list[GraphNode] = Field(description="The CI asked about first, then the nearest CIs")
    edges: list[GraphEdge] = Field(description="Impact flows from `from` to `to`")


class CISummary(BaseModel):
    """A CI as one row of a list."""

    id: uuid.UUID
    class_: str = Field(alias="class")
    name: str
    lifecycle: str
    created_at: datetime
    updated_at: datetime
    organization_id: uuid.UUID | None = Field(
        default=None, description="The organization that owns the CI (ADR 0017); always set in answers"
    )
    organization_name: str | None = Field(default=None, description="The name of that organization")
    criticality: Criticality | None = Field(default=None, description="Business criticality (ADR 0018); null: not set")
    end_of_support: date | None = Field(
        default=None, description="The earliest end of support of its product model and operating system (ADR 0021)"
    )
    eol_status: EolStatus = Field(default="unknown", description="Where `end_of_support` stands")

    model_config = ConfigDict(populate_by_name=True)


class CIPage(BaseModel):
    items: list[CISummary]
    total: int = Field(description="Number of CIs that match, all pages together")
    limit: int
    offset: int


class CICriticality(BaseModel):
    """The business criticality of a CI, and the one that counts for it (ADR 0018)."""

    ci_id: uuid.UUID
    criticality: Criticality | None = Field(description="The CI's own criticality; null when not set")
    effective_criticality: Criticality | None = Field(
        description="The highest criticality among the CI and the CIs its failure impacts (only those you may read); "
        "null when none has one"
    )
    source: CIRef | None = Field(
        description="The impacted CI that gives the effective criticality; null when it is the CI's own"
    )
    hidden_impacted: int = Field(
        description="Impacted CIs of organizations you may not read: not counted in the effective criticality, which "
        "may then be too low (ADR 0017, ADR 0018). 0 when you read them all"
    )


class LocationNode(BaseModel):
    """One place of the location tree (ADR 0019)."""

    id: uuid.UUID
    name: str
    class_: str = Field(
        alias="class", description="`site`, `building`, `floor`, `room`, `datacenter` or another class under `location`"
    )
    lifecycle: str
    parent_id: uuid.UUID | None = Field(
        description="The place it is located in; null for a root, or when that place is of an organization you may "
        "not read"
    )
    depth: int = Field(description="0 for a root, 1 for the places in it, and so on")
    children: int = Field(description="Places located directly in this one, in this list")
    items: int = Field(description="Other configuration items located directly in this place, that you may read")

    model_config = ConfigDict(populate_by_name=True)


class CIRelationship(BaseModel):
    id: uuid.UUID
    rel_type: str = Field(description="Code of the relationship type, e.g. `runs_on`")
    direction: Literal["outgoing", "incoming"] = Field(
        description="`outgoing`: this CI is the source; `incoming`: this CI is the target"
    )
    label: str = Field(description="The relationship read from this CI, e.g. `runs on` or `hosts`")
    ci: CIRef = Field(description="The CI at the other end")
    attrs: dict[str, JsonValue] = Field(
        default_factory=dict, description="The attributes of the relationship (ADR 0025)"
    )
    row_version: int = Field(default=1, description="Send it back to change the attributes")


class SubnetAddress(BaseModel):
    id: uuid.UUID
    name: str
    lifecycle: str
    address: str | None = Field(description="The address, e.g. `10.1.2.15`")
    dns_name: str | None = None
    allocation: str | None = Field(default=None, description="The label of the allocation, e.g. `Static`")
    assigned_to: CIRef | None = Field(default=None, description="The item the address is assigned to")


class SubnetAddresses(BaseModel):
    ci_id: uuid.UUID
    network: str | None = Field(description="The network of the subnet; null when the CI is not a subnet")
    size: int | None = Field(description="The number of addresses of an IPv4 network; null for IPv6")
    used: int = Field(description="The number of addresses recorded (that you may read)")
    addresses: list[SubnetAddress]


class ComponentIdentifier(BaseModel):
    kind: str = Field(description="Code of the identifier kind, e.g. `git_url`")
    kind_label: str
    value: str = Field(description="As written")


class ComponentInstance(BaseModel):
    id: uuid.UUID
    name: str
    class_: str = Field(alias="class", description="`application_instance` or `openshift_workload` (or below)")
    lifecycle: str
    environment: str | None = Field(default=None, description="The environment of an application instance")
    organization_id: uuid.UUID | None = None
    organization_name: str | None = None

    model_config = ConfigDict(populate_by_name=True)


class AppComponent(BaseModel):
    id: uuid.UUID
    name: str
    class_: str = Field(alias="class")
    lifecycle: str
    organization_id: uuid.UUID | None = None
    organization_name: str | None = None
    kind: str | None = Field(default=None, description="The label of the kind, e.g. `Back end`")
    language: str | None = Field(default=None, description="The label of the language, e.g. `Java`")
    build_tool: str | None = Field(default=None, description="The label of the build tool, e.g. `Maven`")
    repository_path: str | None = Field(
        default=None, description="The folder of the component, when its repository builds several"
    )
    identifiers: list[ComponentIdentifier] = Field(
        description="Its identifiers: the keys of the delivery tools, such as `git_url` or `maven_coordinates`"
    )
    instances: list[ComponentInstance] = Field(
        description="The live items that are an instance of it (`instance_of`), that you may read"
    )

    model_config = ConfigDict(populate_by_name=True)


class AppComponents(BaseModel):
    ci_id: uuid.UUID
    components: list[AppComponent] = Field(description="The components the item contains, by name")
    other_instances: list[ComponentInstance] = Field(
        description="The instances the item contains that are an instance of none of its components"
    )


class ApiLink(BaseModel):
    relationship_id: uuid.UUID = Field(description="The `provides` or `consumes` relationship")
    id: uuid.UUID = Field(description="The item at the other end: a component, or an API")
    name: str
    class_: str = Field(alias="class")
    lifecycle: str
    organization_id: uuid.UUID | None = None
    organization_name: str | None = None
    version_major: int | None = Field(default=None, description="The major version, when the other end is an API")
    criticality: str | None = Field(
        default=None,
        description="`consumes` only: `blocking`, `degraded` or `optional` (ADR 0051); null means blocking",
    )
    criticality_label: str | None = None
    protocol: str | None = Field(default=None, description="`consumes` only: the label of the protocol")
    auth: str | None = Field(default=None, description="`consumes` only: the label of the authentication")
    since_version: str | None = Field(default=None, description="`consumes` only: the consumer version that began")
    notes: str | None = None
    via_id: uuid.UUID | None = Field(
        default=None,
        description="An application: the component it contains that has this link; null for a link of the item itself",
    )
    via_name: str | None = None

    model_config = ConfigDict(populate_by_name=True)


class ApiHost(BaseModel):
    id: uuid.UUID
    name: str
    class_: str = Field(alias="class")

    model_config = ConfigDict(populate_by_name=True)


class ApiRunsAt(BaseModel):
    """A live instance of a provider of an API: an item that is an `instance_of` the provider (a component), or an
    application instance it `contains` (an application)."""

    id: uuid.UUID
    name: str
    class_: str = Field(alias="class")
    lifecycle: str
    environment: str | None = Field(default=None, description="The attribute `environment` of the instance")
    organization_id: uuid.UUID | None = None
    organization_name: str | None = None
    provider_id: uuid.UUID = Field(description="The provider it is an instance of")
    provider_name: str
    runs_on: list[ApiHost] = Field(description="What the instance runs on (servers, VMs, clusters), by name")

    model_config = ConfigDict(populate_by_name=True)


class ApiVersion(BaseModel):
    id: uuid.UUID
    name: str
    lifecycle: str
    version_major: int | None = None
    organization_id: uuid.UUID | None = None
    organization_name: str | None = None


class ApiLinks(BaseModel):
    """The APIs of a component, or the providers, consumers and other versions of an API (ADR 0051)."""

    ci_id: uuid.UUID
    provides: list[ApiLink] = Field(
        description="A component: the APIs it provides, by name. An application: the same, then the APIs that its "
        "components provide, each with the component (`via_id`)"
    )
    consumes: list[ApiLink] = Field(
        description="A component: the APIs it consumes, by name. An application: the same, then the APIs that its "
        "components consume, each with the component (`via_id`)"
    )
    providers: list[ApiLink] = Field(description="An API: the components (or applications) that provide it, by name")
    consumers: list[ApiLink] = Field(description="An API: the components (or applications) that consume it, by name")
    versions: list[ApiVersion] = Field(
        description="An API: the other APIs with one of its `api_id` identifiers, by major version, then name"
    )
    runs_at: list[ApiRunsAt] = Field(
        description="An API: where it runs, the live instances of its providers, by provider, environment and name"
    )


class ApiMapNode(BaseModel):
    id: uuid.UUID
    name: str
    class_: str = Field(alias="class")
    layer: int = Field(
        description="The column of the drawing: 0 for the item asked about; a provider is one column left of its API, "
        "a consumer one column right"
    )
    depth: int = Field(description="Steps from the item asked about")

    model_config = ConfigDict(populate_by_name=True)


class ApiMapEdge(BaseModel):
    from_: uuid.UUID = Field(alias="from", description="The provider, the API called, or the application")
    to: uuid.UUID = Field(description="The API provided, the consumer, or the component")
    rel_type: str = Field(description="`provides`, `consumes` or `contains`")
    attrs: dict[str, JsonValue] | None = Field(
        default=None,
        exclude_if=lambda v: v is None,
        description="The attributes of the relationship (ADR 0025), such as the criticality of a consumer. Only "
        "present when it has some",
    )

    model_config = ConfigDict(populate_by_name=True)


class ApiMap(BaseModel):
    """The `provides` and `consumes` links around an item, as a graph to draw (ADR 0051)."""

    ci_id: uuid.UUID
    max_depth: int
    max_nodes: int
    total: int = Field(description="Items reached by the walk (the item asked about not counted), kept or not")
    truncated: bool = Field(description="True when some items were left out to keep at most `max_nodes` nodes")
    nodes: list[ApiMapNode] = Field(description="The item asked about first, then the nearest items")
    edges: list[ApiMapEdge]


class CIClass(BaseModel):
    code: str
    label: str
    parent: str | None = Field(description="Code of the parent class; null for the root")
    is_abstract: bool = Field(description="Abstract classes group others and have no CIs of their own")
    deprecated: bool = Field(
        default=False,
        description="The class, or a class above it, is deprecated (ADR 0020): no new CIs; its CIs stay and may change",
    )


DataType = Literal[
    "string",
    "text",
    "markdown",
    "int",
    "decimal",
    "bool",
    "date",
    "timestamp",
    "enum",
    "ip",
    "cidr",
    "mac",
    "ci_ref",
    "json",
    "url",
    "email",
    "phone",
    "duration",
    "lookup",
]
"""The type of an attribute. `url`: http or https only; `email`; `phone`: international format, `+` then 7 to 15
digits, spaces, dots, dashes and brackets allowed; `duration`: ISO 8601 (`PT4H`, `P2D`); `markdown`: text shown as
Markdown, without HTML, at most 20,000 characters; `lookup`: the code of a value of a list (ADR 0021)."""


class LookupChoice(BaseModel):
    code: str = Field(description="What is stored")
    label: str
    active: bool = Field(description="An inactive value is not offered any more; the items that have it keep it")


class AttributeDefinition(BaseModel):
    code: str
    label: str
    data_type: DataType
    enum_values: list[str] | None = Field(description="The allowed values of an `enum`; null for other types")
    ref_class: str | None = Field(description="For a `ci_ref`: the class the CI must be of; null means any")
    is_required: bool
    help_text: str | None = Field(default=None, description="What to enter, shown under the field; null when none")
    lookup_list: str | None = Field(
        default=None,
        exclude_if=lambda v: v is None,
        description="For a `lookup`: the code of its list. Only present for a lookup",
    )
    lookup_values: list[LookupChoice] | None = Field(
        default=None,
        exclude_if=lambda v: v is None,
        description="For a `lookup`: the values of its list, in their order. Only present for a lookup",
    )


class LifecycleState(BaseModel):
    code: str
    label: str
    is_operational: bool = Field(description="Operational CIs carry and receive impact")
    is_obsolete: bool = Field(
        default=False,
        description="CIs in this state (Retired, Disposed) are left out of lists, search and reports unless asked for "
        "(ADR 0027); they stay live",
    )


class RelationshipRule(BaseModel):
    rel_type: str = Field(description="Code of the relationship type, e.g. `runs_on`")
    direction: Literal["outgoing", "incoming"] = Field(
        description="`outgoing`: a CI of this class is the source; `incoming`: it is the target"
    )
    label: str = Field(description="The relationship read from this class, e.g. `runs on` or `hosts`")
    other_class: str = Field(description="Code of the class at the other end; its subclasses are allowed too")
    other_class_label: str
    max_targets: int | None = Field(description="For `outgoing`: most targets per source; null means no limit")
    attributes: list[AttributeDefinition] = Field(
        default_factory=list, description="The attributes a relationship of this type may have (ADR 0025), by code"
    )


class SinglePointOfFailure(BaseModel):
    ci: CIRef = Field(
        description="The application or business service, or an instance with no live host or cluster recorded"
    )
    single_point_of_failure: CIRef | None = Field(
        description="The host, node or datacenter that stops it alone; null when no placement is recorded"
    )
    single_point_of_failure_hidden: bool = Field(
        default=False,
        exclude_if=lambda v: not v,
        description="True when the single point of failure is a CI of an organization you may not read (ADR 0017): "
        "then `single_point_of_failure` is null. Only present when true",
    )
    outcome: Literal["stops", "unknown"] = Field(description="`unknown`: HA data is missing, so it may stop")
    reason: str
    path: list[CIRef] = Field(
        description="From the item down to the single point of failure, without the CIs you may not read"
    )
    hidden_in_path: int = Field(
        default=0,
        exclude_if=lambda v: v == 0,
        description="CIs of the path of organizations you may not read, not listed in `path`. Only present when "
        "there are some",
    )


class ChangeSet(BaseModel):
    id: int
    actor: str = Field(
        description="Who: the preferred username of the token, or the declared `X-Actor` when sign-in is off"
    )
    actor_subject: str | None = Field(
        default=None, description="Keycloak subject of the actor; null when sign-in was off"
    )
    origin: Literal["ui", "api", "csv", "sync", "job"] | None = Field(
        default=None, description="Where the change comes from; null for changes made before origins were recorded"
    )
    reason: str | None
    ticket_ref: str | None
    request_id: uuid.UUID | None


class Version(BaseModel):
    kind: str = Field(description="`ci` or `relationship`")
    entity_id: uuid.UUID
    version: int
    op: str = Field(description="`I` insert, `U` update, `D` delete")
    at: datetime
    rel_type: str | None
    diff: dict[str, JsonValue] = Field(description='`{"field": [old, new]}`; attributes are `attrs.<key>`')
    refs: dict[str, str] = Field(
        default_factory=dict,
        description="Names of the organizations (`org_id`) and of the product models (`product_model_id`, "
        "`os_model_id`) whose ids are in the diff, by id",
    )
    change_set: ChangeSet


def _text(value: str | None) -> str | None:
    """A change header as text: headers hold only Latin-1, so clients may percent-encode UTF-8 (`Lukasz` as is,
    `%C5%81ukasz` for `Łukasz`)."""
    return None if value is None else unquote(value, errors="strict") if "%" in value else value


def _change(
    request: Request, actor: str | None, reason: str | None, ticket: str | None, origin: str | None
) -> store.Change:
    """The change set of a write. Signed in, the actor is the token's user; with sign-in off, the declared one."""
    try:
        actor, reason, ticket = _text(actor), _text(reason), _text(ticket)
    except UnicodeDecodeError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "change headers must be UTF-8") from exc
    who = identity(request)
    if who.signed_in:
        actor = who.actor
    return store.Change(
        actor=actor or "anonymous",
        reason=reason,
        ticket=ticket,
        origin=origin or "api",
        actor_subject=who.subject,
        roles=_roles(request),
    )


def _roles(request: Request) -> tuple[str, ...] | None:
    """The caller's roles, for the rights checks of the database; None with sign-in off (everything allowed)."""
    who = identity(request)
    return None if who.mode == "open" else tuple(sorted(who.roles))


_ENCODED = "; may be percent-encoded UTF-8"
Actor = Annotated[
    str | None,
    Header(alias="X-Actor", description="Who makes the change, when sign-in is off (ignored when on)" + _ENCODED),
]
Origin = Annotated[
    Literal["ui", "api"] | None,
    Header(alias="X-Cairn-Origin", description="`ui` when the web UI makes the change; default `api`"),
]
Reason = Annotated[str | None, Header(alias="X-Change-Reason", description="Why: stored in the change set" + _ENCODED)]
Ticket = Annotated[str | None, Header(alias="X-Change-Ticket", description="Change or incident reference" + _ENCODED)]


def _or_404(row: object | None, what: str) -> object:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")
    return row


def _or_422(row: object | None, what: str) -> object:
    if row is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"unknown {what}")
    return row


def _identifiers(items: list[IdentifierIn] | None) -> object:
    """A list of identifiers as a query parameter; None leaves them as they are."""
    return None if items is None else store.json_array_param([i.model_dump(exclude_unset=True) for i in items])


@router.post(
    "/cis",
    operation_id="create_ci",
    status_code=201,
    responses={403: _ERRORS[403], 409: {"description": _DUPLICATE}, 422: _ERRORS[422]},
)
async def create_ci(
    body: CIIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> CI:
    """Create a CI of any concrete class."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "insert ci",
            store.CREATE_CI,
            {
                "name": body.name,
                "lifecycle": body.lifecycle,
                "attrs": store.json_param(body.attrs),
                "class": body.class_,
                "organization": body.organization_id,
                "criticality": body.criticality,
                "product_model": body.product_model_id,
                "os_model": body.os_model_id,
                "identifiers": _identifiers(body.identifiers),
            },
        )
    return CI.model_validate(_or_422(row, "class"))


# The organization scope of the top bar (UX plan step U18), on the lists that have the filter `organization`.
SCOPE_MAX = 200
OrganizationScope = Annotated[
    list[uuid.UUID] | None,
    Query(
        description="The organization scope of the top bar: only the items of these organizations and of the "
        "organizations under them, and always those of the shared organizations (`shared_read`). With "
        "`organization` too, both hold. The organizations you may read only",
        max_length=SCOPE_MAX,
    ),
]


@router.get("/cis", operation_id="list_cis", responses={422: _ERRORS[422]})
async def list_cis(
    request: Request,
    q: Annotated[str | None, Query(description="Case-insensitive part of the name", max_length=200)] = None,
    everywhere: Annotated[
        bool,
        Query(
            description="With `q`: find each word of `q` (at most 5, split at spaces) in the name, the attribute "
            "values and the identifiers of the CI, as the `text` of `POST /search/cis`; 422 with more words"
        ),
    ] = False,
    class_: Annotated[
        str | None, Query(alias="class", description="Class code; its subclasses are included", max_length=100)
    ] = None,
    organization: Annotated[
        uuid.UUID | None, Query(description="Only the CIs this organization owns (ADR 0017)")
    ] = None,
    include_sub_organizations: Annotated[
        bool, Query(description="With `organization`: also the CIs of its sub-organizations, at any depth")
    ] = False,
    scope: OrganizationScope = None,
    criticality: Annotated[
        list[Criticality] | None, Query(description="Only the CIs with one of these business criticalities")
    ] = None,
    product_model: Annotated[
        uuid.UUID | None, Query(description="Only the CIs whose product model or operating system is this model")
    ] = None,
    eol_status: Annotated[
        list[EolStatus] | None, Query(description="Only the CIs whose end of support has one of these statuses")
    ] = None,
    include_obsolete: Annotated[
        bool,
        Query(description="Also the CIs in an obsolete lifecycle state (Retired, Disposed), left out by default"),
    ] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CIPage:
    """A page of CIs that are not deleted, sorted by name, with the total count. CIs in an obsolete lifecycle state
    (Retired, Disposed) are left out unless `include_obsolete` (ADR 0027); they still open by their id."""
    params: dict[str, object] = {"q": q or None, "class": class_ or None, "limit": limit, "offset": offset}
    words = query_format.text_words(q) if everywhere else []
    if len(words) > query_format.MAX_TEXT_WORDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"q has {query_format.MAX_TEXT_WORDS} words at most")
    if everywhere:
        params["q"] = None
        params |= {f"w{n}": word for n, word in enumerate(words, 1)}
    if criticality:
        params["criticality"] = criticality
    if product_model is not None:
        params["product_model"] = product_model
    if eol_status:
        params["eol"] = eol_status
    if organization is not None:
        params |= {"organization": organization, "subtree": include_sub_organizations}
    if scope is not None:
        params["scope"] = scope
    sql = store.list_cis_sql(
        organization=organization is not None,
        scope=scope is not None,
        criticality=bool(criticality),
        model=product_model is not None,
        eol=bool(eol_status),
        include_obsolete=include_obsolete,
        words=len(words),
    )
    async with store.session(request) as s:
        row = await s.fetch("list cis" if organization is None else "list cis of organization", sql, params)
    if isinstance(row, dict) and row.get("unknown") == "organization":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown organization")
    return CIPage.model_validate(_or_422(row, "class"))


@router.get("/cis/{ci_id}", operation_id="get_ci", responses={404: _ERRORS[404]})
async def get_ci(ci_id: uuid.UUID, request: Request) -> CI:
    """A CI, deleted or not."""
    async with store.session(request) as s:
        row = await s.fetch("select ci", store.GET_CI, {"id": ci_id})
    return CI.model_validate(_or_404(row, "CI"))


@router.patch(
    "/cis/{ci_id}",
    operation_id="update_ci",
    responses={
        403: _ERRORS[403],
        404: _ERRORS[404],
        409: {"description": "The CI changed since `row_version`: read it again. Or: " + _DUPLICATE},
        422: _ERRORS[422],
    },
)
async def update_ci(
    ci_id: uuid.UUID,
    body: CIPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> CI:
    """Change the name, lifecycle, attributes, owner organization, business criticality, product models or
    identifiers of a CI.

    Send the `row_version` you read so that a change made in the meantime is not overwritten: then 409.
    """
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "update ci",
            store.UPDATE_CI,
            {
                "id": ci_id,
                "name": body.name,
                "lifecycle": body.lifecycle,
                "attrs": None if body.attrs is None else store.json_param(body.attrs),
                "organization": body.organization_id,
                "criticality_set": "criticality" in body.model_fields_set,
                "criticality": body.criticality,
                "product_model_set": "product_model_id" in body.model_fields_set,
                "product_model": body.product_model_id,
                "os_model_set": "os_model_id" in body.model_fields_set,
                "os_model": body.os_model_id,
                "identifiers": _identifiers(body.identifiers),
                "row_version": body.row_version,
            },
        )
    if isinstance(row, dict) and row.get("conflict") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the CI was changed by someone else: read it again")
    return CI.model_validate(_or_404(row, "CI"))


@router.delete(
    "/cis/{ci_id}", operation_id="delete_ci", status_code=204, responses={403: _ERRORS[403], 404: _ERRORS[404]}
)
async def delete_ci(
    ci_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Soft delete: the CI and its history stay."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _or_404(await s.fetch("delete ci", store.DELETE_CI, {"id": ci_id}), "CI")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


RelTypeCode = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$", min_length=1, max_length=100)]


class CICopyIn(BaseModel):
    """How to copy an item: the name of the copy and what to take with it."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=500, description="The name of the copy")
    organization_id: uuid.UUID | None = Field(
        default=None, description="The active organization that owns the copy; left out: the one of the item"
    )
    contacts: bool = Field(
        default=False, description="Also copy the contacts (not those whose person, team or role is inactive)"
    )
    relationship_types: list[RelTypeCode] = Field(
        default_factory=list,
        max_length=100,
        description="Also copy the relationships of these types in which the item is the source (both directions "
        "for a symmetric type); the copy takes the place of the item in each. Empty: none",
    )
    attrs: dict[str, JsonValue] = Field(
        default_factory=dict,
        description="Attribute values for the copy: they replace or add to the copied ones, for example the new value "
        "of a required attribute that a uniqueness rule covers; null leaves an attribute out",
    )


class CICopy(BaseModel):
    """The new item, and what was copied with it."""

    id: uuid.UUID = Field(description="The id of the copy")
    name: str
    organization_id: uuid.UUID
    relationships: int = Field(description="The number of relationships copied")
    contacts: int = Field(description="The number of contacts copied")
    left_out_attributes: list[str] = Field(
        description="The attributes not copied because a uniqueness rule covers them (ADR 0024) and no value was given"
    )


@router.post(
    "/cis/{ci_id}/copy",
    operation_id="copy_ci",
    status_code=201,
    responses={403: _ERRORS[403], 404: _ERRORS[404], 409: {"description": _DUPLICATE}, 422: _ERRORS[422]},
)
async def copy_ci(
    ci_id: uuid.UUID,
    body: CICopyIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> CICopy:
    """Make a new item from an item: same class, attributes, criticality and product models, lifecycle `planned`,
    and, on request, its contacts and the relationships of the chosen types. Not copied: identifiers, attributes a
    uniqueness rule covers (unless `attrs` gives them a new value), claims of the sources, software lists, exposures,
    linked records and history. The rights are checked as for a normal create; one refusal cancels the whole copy.
    Without `X-Change-Reason`, the reason is "Copy of item <ci_id>". A deleted item is 422."""
    change = _change(request, x_actor, x_reason, x_ticket, x_origin)
    if not change.reason:
        change = replace(change, reason=f"Copy of item {ci_id}")
    async with store.session(request, change) as s:
        row = await s.fetch(
            "copy ci",
            store.COPY_CI,
            {
                "id": ci_id,
                "name": body.name,
                "organization": body.organization_id,
                "rel_types": list(dict.fromkeys(body.relationship_types)),
                "contacts": body.contacts,
                "attrs": store.json_param(body.attrs),
            },
        )
    return CICopy.model_validate(_or_404(row, "CI"))


@router.post(
    "/relationships",
    operation_id="create_relationship",
    status_code=201,
    responses={403: _ERRORS[403], 422: _ERRORS[422]},
)
async def create_relationship(
    body: RelationshipIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Relationship:
    """Link two CIs; a rule must allow the type between their classes."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "insert relationship",
            store.CREATE_REL,
            {
                "rel_type": body.rel_type,
                "source": body.source_id,
                "target": body.target_id,
                "attrs": store.json_param(body.attrs),
            },
        )
    return Relationship.model_validate(_or_422(row, "relationship type"))


@router.get("/relationships/{rel_id}", operation_id="get_relationship", responses={404: _ERRORS[404]})
async def get_relationship(rel_id: uuid.UUID, request: Request) -> Relationship:
    """A relationship, deleted or not."""
    async with store.session(request) as s:
        row = await s.fetch("select relationship", store.GET_REL, {"id": rel_id})
    return Relationship.model_validate(_or_404(row, "relationship"))


@router.patch(
    "/relationships/{rel_id}",
    operation_id="update_relationship",
    responses={
        403: _ERRORS[403],
        404: _ERRORS[404],
        409: {"description": "The relationship changed since `row_version`: read it again"},
        422: _ERRORS[422],
    },
)
async def update_relationship(
    rel_id: uuid.UUID,
    body: RelationshipPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Relationship:
    """Change the attributes of a live relationship (ADR 0025). The same rights as adding or removing it: the `link`
    right on the class of either end, and write access to the organization of one end with read access to the other.

    Send the `row_version` you read so that a change made in the meantime is not overwritten: then 409.
    """
    params = {"id": rel_id, "attrs": store.json_param(body.attrs), "row_version": body.row_version}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update relationship", store.UPDATE_REL, params)
    if isinstance(row, dict) and row.get("conflict") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the relationship was changed by someone else: read it again")
    return Relationship.model_validate(_or_404(row, "relationship"))


@router.delete(
    "/relationships/{rel_id}",
    operation_id="delete_relationship",
    status_code=204,
    responses={403: _ERRORS[403], 404: _ERRORS[404]},
)
async def delete_relationship(
    rel_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Soft delete: the relationship and its history stay."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _or_404(await s.fetch("delete relationship", store.DELETE_REL, {"id": rel_id}), "relationship")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/cis/{ci_id}/impact", operation_id="impact", responses={404: _ERRORS[404]})
async def impact(
    ci_id: uuid.UUID,
    request: Request,
    max_depth: Annotated[int, Query(ge=1, le=50)] = 10,
    also_failing: Annotated[
        list[uuid.UUID] | None,
        Query(description="Other CIs failing at the same time, e.g. the second node of an HA pair", max_length=100),
    ] = None,
    summary: Annotated[
        bool, Query(description="Only the counts by class (`counts`), no list: what the item page shows")
    ] = False,
) -> Impact:
    """Every CI impacted if this one (and `also_failing`) fails, once each, with depth, path and severity.

    A CI is `down` when it has no working provider left and `degraded` when a redundant provider still works.
    """
    ids = list(dict.fromkeys([ci_id, *(also_failing or [])]))
    async with store.session(request) as s:
        sql = store.IMPACT_COUNTS if summary else store.IMPACT
        row = await s.fetch("impact", sql, {"id": ids, "max_depth": max_depth})
    return Impact.model_validate(_or_404(row, "CI"))


@router.get("/cis/{ci_id}/dependencies", operation_id="dependencies", responses={404: _ERRORS[404]})
async def dependencies(
    ci_id: uuid.UUID,
    request: Request,
    max_depth: Annotated[int, Query(ge=1, le=50)] = 10,
) -> Dependencies:
    """Every CI this one depends on, transitively, once each, with depth and path: the CIs whose failure impacts it.

    The reverse of `impact`: a relationship is followed against the direction impact flows for its type. A CI is
    listed once, at its shortest depth, so cycles end.
    """
    async with store.session(request) as s:
        row = await s.fetch("dependencies", store.DEPENDENCIES, {"id": ci_id, "max_depth": max_depth})
    return Dependencies.model_validate(_or_404(row, "CI"))


@router.get("/cis/{ci_id}/graph", operation_id="ci_graph", responses={404: _ERRORS[404]})
async def ci_graph(
    ci_id: uuid.UUID,
    request: Request,
    direction: GraphDirection = "both",
    depth: Annotated[int, Query(ge=1, le=20, description="How far to walk on each side")] = 3,
    max_nodes: Annotated[int, Query(ge=2, le=500, description="The most nodes to return, this CI included")] = 200,
) -> Graph:
    """The impact and the dependencies of a CI as a graph to draw: nodes (nearest first) and edges.

    Bounded: at most `max_nodes` nodes; `truncated` says some were left out. A CI of an organization you may not
    read is a node without id or name when it lies on the path of a readable node, otherwise only counted (`hidden`).
    """
    params = {"id": ci_id, "direction": direction, "max_depth": depth, "max_nodes": max_nodes}
    async with store.session(request) as s:
        row = await s.fetch("ci graph", store.GRAPH, params)
    return Graph.model_validate(_or_404(row, "CI"))


@router.get("/reports/single-points-of-failure", operation_id="single_points_of_failure")
async def single_points_of_failure(request: Request) -> list[SinglePointOfFailure]:
    """Applications and business services that stop if one host, cluster node or datacenter fails.

    Instances with no live host or cluster recorded are listed too, as `unknown`.
    Computed from stored data in SQL. Items whose HA data is missing are listed as `unknown`, never as safe.
    """
    async with store.session(request) as s:
        row = await s.fetch("single points of failure", store.SPOF)
    return [SinglePointOfFailure.model_validate(v) for v in _as_list(row)]


@router.get("/cis/{ci_id}/criticality", operation_id="ci_criticality", responses={404: _ERRORS[404]})
async def ci_criticality(ci_id: uuid.UUID, request: Request) -> CICriticality:
    """The business criticality of a CI and its effective criticality: the highest among the CI and every CI its
    failure impacts (ADR 0018). A server that runs a critical service is critical. Only the CIs you may read count;
    `hidden_impacted` says how many impacted CIs are not counted."""
    async with store.session(request) as s:
        row = await s.fetch("ci criticality", store.CI_CRITICALITY, {"id": ci_id})
    return CICriticality.model_validate(_or_404(row, "CI"))


@router.get("/cis/{ci_id}/relationships", operation_id="ci_relationships", responses={404: _ERRORS[404]})
async def ci_relationships(ci_id: uuid.UUID, request: Request) -> list[CIRelationship]:
    """The relationships of a CI in both directions, not deleted, each with the CI at the other end."""
    async with store.session(request) as s:
        row = await s.fetch("ci relationships", store.CI_RELATIONSHIPS, {"id": ci_id})
    return [CIRelationship.model_validate(v) for v in _as_list(_or_404(row, "CI"))]


@router.get("/cis/{ci_id}/addresses", operation_id="subnet_addresses", responses={404: _ERRORS[404]})
async def subnet_addresses(ci_id: uuid.UUID, request: Request) -> SubnetAddresses:
    """The IP addresses recorded in a subnet, by address, each with the item it is assigned to (ADR 0026). Addresses
    and items of organizations you may not read are left out and not counted. Empty for a CI that is not a subnet."""
    async with store.session(request) as s:
        row = await s.fetch("subnet addresses", store.SUBNET_ADDRESSES, {"id": ci_id})
    return SubnetAddresses.model_validate(_or_404(row, "CI"))


@router.get("/cis/{ci_id}/components", operation_id="app_components", responses={404: _ERRORS[404]})
async def app_components(ci_id: uuid.UUID, request: Request) -> AppComponents:
    """The components of an application (ADR 0049): the items of class `component` it contains, by name, each with
    its kind, language, build tool, identifiers and the instances that are an instance of it; and the instances of the
    application that are an instance of none of them. Items of organizations you may not read are left out. Empty
    lists for an item that is not an application."""
    async with store.session(request) as s:
        row = await s.fetch("app components", store.APP_COMPONENTS, {"id": ci_id})
    return AppComponents.model_validate(_or_404(row, "CI"))


@router.get("/cis/{ci_id}/apis", operation_id="ci_apis", responses={404: _ERRORS[404]})
async def ci_apis(ci_id: uuid.UUID, request: Request) -> ApiLinks:
    """The API links of an item (ADR 0051). A component: the APIs it provides and consumes. An application: the APIs
    its components provide and consume, each with the component. An API: the components that provide it and consume it
    (with the criticality, protocol and authentication of each consumer), its other major versions (same `api_id`),
    and where it runs (the instances of its providers, each with what it runs on). Items of organizations you may not
    read are left out. Empty lists for other items."""
    async with store.session(request) as s:
        row = await s.fetch("ci apis", store.API_LINKS, {"id": ci_id})
    return ApiLinks.model_validate(_or_404(row, "CI"))


@router.get("/cis/{ci_id}/api-map", operation_id="api_map", responses={404: _ERRORS[404]})
async def api_map(
    ci_id: uuid.UUID,
    request: Request,
    depth: Annotated[int, Query(ge=1, le=10, description="How many steps to walk")] = 4,
    max_nodes: Annotated[int, Query(ge=2, le=500, description="The most nodes to return, this item included")] = 150,
) -> ApiMap:
    """The API map around an application, a component or an API: the `provides` and `consumes` links, walked from
    this item, as a graph to draw (ADR 0051). From an application, the walk starts at the components it contains.

    Bounded: at most `max_nodes` nodes, the nearest first; `truncated` says some were left out. Only the items and
    links you may read are walked and shown.
    """
    params = {"id": ci_id, "max_depth": depth, "max_nodes": max_nodes}
    async with store.session(request) as s:
        row = await s.fetch("api map", store.API_MAP, params)
    return ApiMap.model_validate(_or_404(row, "CI"))


@router.get("/locations/tree", operation_id="location_tree")
async def location_tree(request: Request) -> list[LocationNode]:
    """Every place (site, building, floor, room, datacenter), depth first, places by name under the place they are
    located in. Places of organizations you may not read are left out."""
    async with store.session(request) as s:
        row = await s.fetch("location tree", store.LOCATION_TREE)
    return [LocationNode.model_validate(v) for v in _as_list(row)]


@router.get("/classes", operation_id="list_classes")
async def list_classes(request: Request) -> list[CIClass]:
    """The classes of the metamodel, parents before children."""
    async with store.session(request) as s:
        row = await s.fetch("list classes", store.LIST_CLASSES)
    return [CIClass.model_validate(v) for v in _as_list(row)]


@router.get("/classes/{code}/attributes", operation_id="class_attributes", responses={404: _ERRORS[404]})
async def class_attributes(code: str, request: Request) -> list[AttributeDefinition]:
    """The attributes a CI of this class may have, inherited ones included, root class first."""
    async with store.session(request) as s:
        row = await s.fetch("class attributes", store.CLASS_ATTRIBUTES, {"class": code})
    return [AttributeDefinition.model_validate(v) for v in _as_list(_or_404(row, "class"))]


@router.get(
    "/classes/{code}/relationship-rules", operation_id="class_relationship_rules", responses={404: _ERRORS[404]}
)
async def class_relationship_rules(code: str, request: Request) -> list[RelationshipRule]:
    """The relationships a CI of this class may have, in both directions, read from its side."""
    async with store.session(request) as s:
        row = await s.fetch("class relationship rules", store.CLASS_RELATIONSHIP_RULES, {"class": code})
    return [RelationshipRule.model_validate(v) for v in _as_list(_or_404(row, "class"))]


@router.get("/lifecycle-states", operation_id="list_lifecycle_states")
async def list_lifecycle_states(request: Request) -> list[LifecycleState]:
    """The lifecycle states a CI can be in, in their natural order."""
    async with store.session(request) as s:
        row = await s.fetch("list lifecycle states", store.LIFECYCLE_STATES)
    return [LifecycleState.model_validate(v) for v in _as_list(row)]


@router.get("/cis/{ci_id}/history", operation_id="history", responses={404: _ERRORS[404]})
async def history(ci_id: uuid.UUID, request: Request) -> list[Version]:
    """Versions of the CI and of its relationships, oldest first, each with its diff and change set."""
    async with store.session(request) as s:
        row = await s.fetch("history", store.HISTORY, {"id": ci_id})
    return [Version.model_validate(v) for v in _as_list(_or_404(row, "CI"))]


class CIThen(BaseModel):
    """An item as it was at a past time (ADR 0057): its fields then, with the names of today."""

    id: uuid.UUID
    class_: str = Field(alias="class")
    name: str
    lifecycle: str
    attrs: dict[str, JsonValue]
    row_version: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = Field(description="Set when the item was deleted at that time")
    organization_id: uuid.UUID | None = Field(description="The organization that owned the item then")
    organization_name: str | None = Field(description="Its name today")
    criticality: Criticality | None
    product_model: ProductModelRef | None = Field(description="Its product model then, as the model is today")
    os_model: ProductModelRef | None

    model_config = ConfigDict(populate_by_name=True)


class CIState(BaseModel):
    """An item at a time, read from its history (ADR 0057). Not as of a date: contacts, software, vulnerabilities,
    impact, the location path and `last_seen_at`."""

    at: datetime = Field(description="The time asked for")
    version: int = Field(description="The version of the item valid at that time")
    valid_from: datetime = Field(description="When this version was written")
    valid_to: datetime | None = Field(description="When the next version replaced it; null: it is the current one")
    change_set: ChangeSet = Field(description="Who wrote this version, and why")
    ci: CIThen
    relationships: list[CIRelationship] = Field(
        description="Its relationships at that time, with the other item as it was then (its name then). Empty "
        "when the item was deleted then. Only relationships whose other item you may read at that time"
    )
    identifiers: list[Identifier] = Field(description="Its identifiers at that time")


_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
# A `+` of an offset sent in a URL without encoding arrives as a space: `...T08:00:00 02:00`.
_SPACE_OFFSET = re.compile(r" (\d{2}(?::?\d{2})?)$")
StateTime = Annotated[
    str | None,
    Query(
        max_length=40,
        description="The time, in ISO 8601: `2026-06-01T08:00:00+02:00` or `2026-06-01T06:00:00Z`. A time without "
        "an offset is UTC. A date alone (`2026-06-01`) means the end of that day in UTC (23:59:59.999999). Left "
        "out: now. A time in the future gives the item as it is now",
    ),
]


def state_time(at: str | None) -> datetime | None:
    """The time of `at` (see StateTime), with its time zone; None for now. 422 when it is not ISO 8601."""
    if at is None:
        return None
    text = at.strip()
    if _DAY.fullmatch(text):
        try:
            return datetime.combine(date.fromisoformat(text), time.max, tzinfo=UTC)
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "at: no such day") from exc
    try:
        value = datetime.fromisoformat(_SPACE_OFFSET.sub(r"+\1", text))
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "at: give a date (2026-06-01) or a date and time in ISO 8601 (2026-06-01T08:00:00+02:00)",
        ) from exc
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


@router.get(
    "/cis/{ci_id}/state",
    operation_id="ci_state",
    responses={
        404: {"description": "The item did not exist at that time, or it belonged then to an organization you may "
              "not read (ADR 0017)"},
        422: {"description": "`at` is not a date or a date and time in ISO 8601"},
    },
)  # fmt: skip
async def ci_state(ci_id: uuid.UUID, request: Request, at: StateTime = None) -> CIState:
    """The item as it was at a time (ADR 0057): its fields, attributes, relationships and identifiers then, read
    from its history. You see the item only in the periods when it belonged to an organization you may read."""
    when = state_time(at)
    async with store.session(request) as s:
        row = await s.fetch("ci state at", store.CI_STATE_AT, {"id": ci_id, "at": when})
    if row is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "the item did not exist at that time, or you may not read it at that time"
        )
    # The time asked for, as it was given: the database writes it in its own time zone, which can move a time near
    # the ends of the calendar (year 1, year 9999) out of what a datetime can hold.
    if when is not None and isinstance(row, dict):
        row = {**row, "at": when}
    return CIState.model_validate(row)


class ImportRow(BaseModel):
    line: int = Field(description="Line of the file, counted from 1 with the header")
    action: Literal["create", "update", "unchanged", "error"]
    id: uuid.UUID | None = Field(description="The CI or relationship, once it exists")
    item: str = Field(description="The row in words, e.g. `server web01` or `app01 runs on web01`")
    messages: list[str] = Field(description="What is wrong with the row; empty when nothing is")


class ImportResult(BaseModel):
    applied: bool = Field(description="True when the rows were written; never when a row has an error")
    total: int
    created: int
    updated: int
    unchanged: int
    errors: int
    rows: list[ImportRow] = Field(description="One per row of the file, in line order")


_CSV_BODY: dict[str, object] = {
    "requestBody": {
        "required": True,
        "content": {"text/csv": {"schema": {"type": "string"}}},
        "description": f"The CSV file, UTF-8, comma, semicolon or tab separated, at most {csv_rows.MAX_ROWS} rows",
    }
}
_IMPORT_ERRORS: dict[int | str, dict[str, object]] = {
    200: {"model": ImportResult, "description": "What each row does, or would do without `apply`"},
    413: {"description": f"The file is larger than {csv_rows.MAX_BYTES // (1024 * 1024)} MiB"},
    422: {
        "description": "The file cannot be read, or (with `apply`) a row has an error and nothing was written",
        "content": {
            "application/json": {
                "schema": {
                    "anyOf": [
                        {"$ref": "#/components/schemas/ImportResult"},
                        {"type": "object", "properties": {"detail": {"type": "string"}}},
                    ]
                }
            }
        },
    },
}
Apply = Annotated[bool, Query(description="Write the rows. Without it, only check them and say what would happen")]


async def _csv_table(request: Request) -> csv_rows.Table:
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > csv_rows.MAX_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "the file is too large")
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > csv_rows.MAX_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "the file is too large")
    try:
        return csv_rows.read(csv_rows.decode(bytes(raw)))
    except csv_rows.CsvError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


async def _run_import(
    request: Request, name: str, sql: str, params: dict[str, object], apply: bool, change: store.Change
) -> Response | ImportResult:
    reason = change.reason or "CSV import"
    caller = replace(change, reason=reason) if apply else None
    async with store.session(request, caller, roles=change.roles, subject=change.actor_subject) as s:
        row = await s.fetch(name, sql, {**params, "apply": apply})
    result = ImportResult.model_validate(row)
    if apply and not result.applied:
        return JSONResponse(result.model_dump(mode="json"), status_code=status.HTTP_422_UNPROCESSABLE_CONTENT)
    return result


@router.post(
    "/imports/cis", operation_id="import_cis", openapi_extra=_CSV_BODY, responses=_IMPORT_ERRORS, response_model=None
)
async def import_cis(
    request: Request, apply: Apply = False, x_actor: Actor = None, x_reason: Reason = None, x_ticket: Ticket = None
) -> Response | ImportResult:
    """Create or update CIs from a CSV file: columns `class`, `name`, optional `lifecycle`, `organization`,
    `criticality` (critical, high, medium or low), `product_model` and `os`, then attribute codes.

    `product_model` and `os` name the product model of the item and of its operating system (ADR 0021):
    `manufacturer/model`, or `manufacturer/model/version` for a model with a version.

    `identifier:<kind>` (for example `identifier:serial_number`, see `GET /identifier-kinds`) adds that identifier to
    the item (ADR 0024); an identifier the item has already changes nothing. A value another item holds under a
    uniqueness rule is an error of the row when you may read that item; otherwise the import is refused (409).

    `organization` is the name of an active organization, or its path from the root (`Group/Retail`) when several
    have that name. An empty cell keeps the owner of an existing CI and gives a new one the default organization.

    In a file separated by `;` or tab, decimal numbers may use a comma (`12,5`).

    A row updates the live CI of its class with its name (case ignored), or creates one. An empty cell changes
    nothing. Without `apply`, nothing is written. With it, everything is written in one transaction, or nothing
    when any row has an error.
    """
    change = _change(request, x_actor, x_reason, x_ticket, "csv")  # a CSV import is always `csv`, from any client
    table = await _csv_table(request)
    try:
        rows = csv_rows.ci_rows(table)
    except csv_rows.CsvError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    params: dict[str, object] = {"rows": store.json_array_param(rows), "decimal_comma": table.decimal_comma}
    return await _run_import(request, "import cis", store.IMPORT_CIS, params, apply, change)


@router.post(
    "/imports/relationships",
    operation_id="import_relationships",
    openapi_extra=_CSV_BODY,
    responses=_IMPORT_ERRORS,
    response_model=None,
)
async def import_relationships(
    request: Request, apply: Apply = False, x_actor: Actor = None, x_reason: Reason = None, x_ticket: Ticket = None
) -> Response | ImportResult:
    """Create relationships from a CSV file: columns `source_class`, `source_name`, `rel_type`, `target_class`,
    `target_name`, then attribute codes of the relationship types (ADR 0025). A class may be one that groups others,
    such as `host`.

    A relationship that is already live gets the attribute values of its row (an empty cell changes nothing): it is
    updated when one changes, else unchanged. Without `apply`, nothing is written. With it, everything is written in
    one transaction, or nothing when any row has an error.
    """
    change = _change(request, x_actor, x_reason, x_ticket, "csv")  # a CSV import is always `csv`, from any client
    table = await _csv_table(request)
    try:
        rows = csv_rows.relationship_rows(table)
    except csv_rows.CsvError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    params: dict[str, object] = {"rows": store.json_array_param(rows), "decimal_comma": table.decimal_comma}
    return await _run_import(request, "import relationships", store.IMPORT_RELATIONSHIPS, params, apply, change)


# --- Rights per role, class and action (migration 0011, ADR 0013) ---------------------------------------------------

RightAction = Literal["create", "update", "delete", "link", "import"]


class RightActionInfo(BaseModel):
    code: RightAction
    label: str


class RoleInfo(BaseModel):
    code: str
    label: str
    can_write: bool = Field(description="False for roles that only read: they have no rights to change anything")


class RightClass(BaseModel):
    code: str
    label: str
    parent: str | None
    depth: int = Field(description="0 for the root class, 1 for its children, and so on")
    is_abstract: bool


class Right(BaseModel):
    """One stored right. It covers the class and its subclasses, unless a subclass has its own right."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    role: str
    class_: str = Field(alias="class", description="Code of the class, e.g. `application` or `ci` for every class")
    action: RightAction
    allowed: bool


class EffectiveRights(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    role: str
    class_: str = Field(alias="class")
    actions: list[RightAction] = Field(description="What the role may do on items of this class, inheritance applied")


class RightsMatrix(BaseModel):
    version: int = Field(description="Version of the stored rights: send it back with `PUT /rights`")
    actions: list[RightActionInfo]
    roles: list[RoleInfo]
    classes: list[RightClass] = Field(description="Every class, parents before children")
    rules: list[Right] = Field(description="The stored rights")
    effective: list[EffectiveRights] = Field(description="For every role and class, the actions allowed")


class RightsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: list[Right] = Field(max_length=5000, description="Every stored right: the ones left out are removed")
    version: int = Field(
        ge=0,
        le=9_223_372_036_854_775_807,
        description="The `version` of the rights you read; if someone changed them since, nothing is written: 409",
    )


class RightChange(BaseModel):
    at: datetime
    role: str
    class_: str = Field(alias="class")
    action: RightAction
    old_allowed: bool | None = Field(description="Null when the class had no right of its own before")
    new_allowed: bool | None = Field(description="Null when the right was removed: the class inherits again")
    actor: str
    actor_subject: str | None
    reason: str | None

    model_config = ConfigDict(populate_by_name=True)


class ClassRights(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    class_: str = Field(alias="class")
    actions: list[RightAction] = Field(description="What the caller may do on items of this class")


@router.get("/rights", operation_id="get_rights")
async def get_rights(request: Request) -> RightsMatrix:
    """The rights of every role on every class: stored rights and their effect. Any role may read them."""
    async with store.session(request) as s:
        row = await s.fetch("rights", store.RIGHTS)
    return RightsMatrix.model_validate(row)


@router.put(
    "/rights",
    operation_id="set_rights",
    responses={
        403: {"description": "Only an administrator can change the rights"},
        409: {"description": "The rights changed since `version`: read them again"},
        422: _ERRORS[422],
    },
)
async def set_rights(
    body: RightsIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> RightsMatrix:
    """Replace the stored rights (administrators only). Each change is kept with who made it and when.

    Send the `version` you read with `GET /rights`: if the rights changed in the meantime, nothing is written (409).
    """
    rules = [r.model_dump(by_alias=True) for r in body.rules]
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "set rights", store.SET_RIGHTS, {"rules": store.json_array_param(rules), "version": body.version}
        )
    return RightsMatrix.model_validate(row)


@router.get("/rights/history", operation_id="rights_history")
async def rights_history(request: Request, limit: Annotated[int, Query(ge=1, le=1000)] = 100) -> list[RightChange]:
    """The latest changes of rights, newest first, with who made them."""
    async with store.session(request) as s:
        row = await s.fetch("rights history", store.RIGHTS_HISTORY, {"limit": limit})
    return [RightChange.model_validate(v) for v in _as_list(row)]


@router.get("/me/rights", operation_id="my_rights")
async def my_rights(request: Request) -> list[ClassRights]:
    """What the caller may do on each class, parents first. With sign-in off, everything."""
    roles = _roles(request)
    async with store.session(request) as s:
        row = await s.fetch("my rights", store.RIGHTS_OF, {"roles": None if roles is None else list(roles)})
    return [ClassRights.model_validate(v) for v in _as_list(row)]


# --- Access by organization: grants, overseers and the write scope (migration 0015, ADR 0017) -------------------------

GrantLevel = Literal["read", "write", "overseer"]
_GRANT_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Only an administrator changes access by organization"},
    404: {"description": "No such grant"},
    409: {"description": "The grantee has a grant on this organization already, or the grant changed: read it again"},
    422: {"description": "Unknown or inactive person, team or organization, or invalid request"},
}


class GrantIn(BaseModel):
    """A grant: a level on an organization and its whole subtree, for a person or a team, or a machine client."""

    model_config = ConfigDict(extra="forbid")
    party_id: uuid.UUID | None = Field(default=None, description="An active person or team; or give `subject`")
    subject: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        pattern=r"\S",
        description="A machine client (service account): the Keycloak subject (`sub`) of its tokens",
    )
    organization_id: uuid.UUID = Field(description="An active organization; the grant covers its sub-organizations")
    level: GrantLevel = Field(
        description="`read`; `write`; `overseer`: the same access as `write`, shown as an overseer in the web UI"
    )


class GrantPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level: GrantLevel
    row_version: int | None = Field(
        default=None, ge=1, le=2_147_483_647, description="Change it only if it is still at this version; else 409"
    )


class Grantee(BaseModel):
    kind: Literal["person", "team", "machine"]
    id: uuid.UUID | None = Field(description="The person or team; null for a machine client")
    name: str = Field(description="The name of the person or team, or the subject of a machine client")
    active: bool


class OrganizationRef(BaseModel):
    id: uuid.UUID
    name: str
    active: bool


class Grant(BaseModel):
    id: uuid.UUID
    grantee: Grantee
    subject: str | None = Field(description="For a machine client: its Keycloak subject")
    organization: OrganizationRef
    level: GrantLevel
    row_version: int
    created_at: datetime
    updated_at: datetime


class AccessChange(BaseModel):
    at: datetime
    kind: Literal["grant", "switch", "read_switch"] = Field(
        description="`grant`: a grant changed; `switch`: the check of writes was turned; `read_switch`: reading by "
        "organization was turned"
    )
    grantee: Grantee | None = Field(description="For `grant`")
    organization: OrganizationRef | None = Field(description="For `grant`")
    old_level: GrantLevel | None = Field(description="For `grant`: null for a new grant")
    new_level: GrantLevel | None = Field(description="For `grant`: null for a removed grant")
    checked: bool | None = Field(description="For `switch` and `read_switch`: the new state")
    actor: str
    actor_subject: str | None
    reason: str | None


class WriteScope(BaseModel):
    checked: bool = Field(
        description="True: each signed-in writer changes only the items of the organizations their grants cover "
        "(administrators: all). False: every writer may write in every organization"
    )


class WriteScopeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checked: bool


class ReadScope(BaseModel):
    checked: bool = Field(
        description="True: each signed-in caller sees only the items of the organizations their grants cover and of "
        "the shared organizations (administrators: all). Needs the check of writes. False: everyone sees everything"
    )


class ReadScopeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checked: bool


class MyOrganization(BaseModel):
    id: uuid.UUID
    name: str
    level: GrantLevel = Field(description="The highest level that covers it; `read` for a shared organization")
    granted: bool = Field(description="True when a grant is on this organization itself, not only on a parent")
    shared_read: bool = Field(description="Shared infrastructure that every organization may read")


class MyOrganizations(BaseModel):
    checked: bool = Field(description="Whether the write scope is checked")
    all: bool = Field(description="True when the caller may write in every organization")
    default_organization_id: uuid.UUID | None = Field(
        description="The owner of a new item created without one: the caller's only write grant; null when the "
        "caller writes everywhere (the default organization) or must choose"
    )
    organizations: list[MyOrganization] = Field(description="Active organizations the caller may read or write")


def _admin_only(request: Request) -> None:
    """Refuse a non-administrator before any lookup, so they cannot learn whether a grant exists (ADR 0017)."""
    who = identity(request)
    if who.mode != "open" and "admin" not in who.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only an administrator can change access by organization")


def _grant(row: object | None) -> Grant:
    if isinstance(row, dict) and row.get("conflict") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the grant was changed by someone else: read it again")
    return Grant.model_validate(_or_404(row, "grant"))


@router.get("/grants", operation_id="list_grants")
async def list_grants(
    request: Request,
    party_id: Annotated[uuid.UUID | None, Query(description="Only the grants of this person or team")] = None,
    organization_id: Annotated[uuid.UUID | None, Query(description="Only the grants on this organization")] = None,
) -> list[Grant]:
    """Who may read or write the items of which organization. Any role may read them."""
    async with store.session(request) as s:
        row = await s.fetch("list grants", store.LIST_GRANTS, {"party": party_id, "organization": organization_id})
    return [Grant.model_validate(v) for v in _as_list(row)]


@router.post(
    "/grants",
    operation_id="create_grant",
    status_code=201,
    responses={k: v for k, v in _GRANT_ERRORS.items() if k != 404},
)
async def create_grant(
    body: GrantIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Grant:
    """Give a person, a team or a machine client a level on an organization and its subtree (administrators only)."""
    if (body.party_id is None) == (body.subject is None):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "give either party_id or subject")
    params = {
        "party": body.party_id,
        "subject": body.subject,
        "organization": body.organization_id,
        "level": body.level,
    }
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("insert grant", store.CREATE_GRANT, params)
    return _grant(row)


@router.patch("/grants/{grant_id}", operation_id="update_grant", responses=_GRANT_ERRORS)
async def update_grant(
    grant_id: uuid.UUID,
    body: GrantPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Grant:
    """Change the level of a grant (administrators only). 409 on a stale `row_version`."""
    _admin_only(request)
    params = {"id": grant_id, "level": body.level, "row_version": body.row_version}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update grant", store.UPDATE_GRANT, params)
    return _grant(row)


@router.delete(
    "/grants/{grant_id}",
    operation_id="delete_grant",
    status_code=204,
    responses={403: _GRANT_ERRORS[403], 404: _GRANT_ERRORS[404]},
)
async def delete_grant(
    grant_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Remove a grant (administrators only). Its history stays."""
    _admin_only(request)
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _or_404(await s.fetch("delete grant", store.DELETE_GRANT, {"id": grant_id}), "grant")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/grants/history", operation_id="grant_history")
async def grant_history(request: Request, limit: Annotated[int, Query(ge=1, le=1000)] = 100) -> list[AccessChange]:
    """The latest changes of grants and of the check, newest first, with who made them."""
    async with store.session(request) as s:
        row = await s.fetch("grant history", store.GRANT_HISTORY, {"limit": limit})
    return [AccessChange.model_validate(v) for v in _as_list(row)]


@router.get("/write-scope", operation_id="get_write_scope")
async def get_write_scope(request: Request) -> WriteScope:
    """Whether writes are checked against the grants."""
    async with store.session(request) as s:
        row = await s.fetch("write scope", store.WRITE_SCOPE)
    return WriteScope.model_validate(row)


@router.put(
    "/write-scope",
    operation_id="set_write_scope",
    responses={403: _GRANT_ERRORS[403], 422: {"description": "Reading by organization is on: turn it off first"}},
)
async def set_write_scope(
    body: WriteScopeIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> WriteScope:
    """Turn the check of writes against the grants on or off (administrators only). Give the grants first: once on,
    a writer without a grant changes nothing."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("set write scope", store.SET_WRITE_SCOPE, {"checked": body.checked})
    return WriteScope.model_validate(row)


@router.get("/read-scope", operation_id="get_read_scope")
async def get_read_scope(request: Request) -> ReadScope:
    """Whether reads are limited to the organizations of the caller (ADR 0017, step 3)."""
    async with store.session(request) as s:
        row = await s.fetch("read scope", store.READ_SCOPE)
    return ReadScope.model_validate(row)


@router.put(
    "/read-scope",
    operation_id="set_read_scope",
    responses={403: _GRANT_ERRORS[403], 422: {"description": "The check of writes is off: turn it on first"}},
)
async def set_read_scope(
    body: ReadScopeIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> ReadScope:
    """Turn reading by organization on or off (administrators only). Once on, each signed-in caller sees only the
    items of the organizations their grants cover, and of the shared organizations. It needs the check of writes
    (`PUT /write-scope`), which cannot be turned off while it is on."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("set read scope", store.SET_READ_SCOPE, {"checked": body.checked})
    return ReadScope.model_validate(row)


@router.get("/me/organizations", operation_id="my_organizations")
async def my_organizations(request: Request) -> MyOrganizations:
    """The organizations the caller may read or write, with the level, and the owner a new item gets without a
    choice. With sign-in off, every organization."""
    roles = _roles(request)
    params = {"roles": None if roles is None else list(roles), "subject": identity(request).subject}
    async with store.session(request) as s:
        row = await s.fetch("my organizations", store.MY_ORGANIZATIONS, params)
    return MyOrganizations.model_validate(row)


# --- Changing the metamodel (migration 0019, ADR 0020) ----------------------------------------------------------------

ImpactFlow = Literal["none", "to_source", "to_target", "both"]
_CODE = r"^[a-z][a-z0-9_]*$"
_META_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Only an administrator changes the data model"},
    404: {"description": "No such class, attribute, relationship type or rule"},
    409: {"description": "An item with this code exists already"},
    422: {"description": "Invalid request, or a change the stored items do not allow (the message says why)"},
}
_META_CREATE_ERRORS = {k: v for k, v in _META_ERRORS.items() if k != 404}
_META_DELETE_ERRORS = {k: v for k, v in _META_ERRORS.items() if k != 409}


class MetaAttribute(BaseModel):
    code: str
    label: str
    data_type: DataType
    enum_values: list[str] | None = Field(description="The allowed values of an `enum`; null for other types")
    ref_class: str | None = Field(description="For a `ci_ref`: the class the CI must be of; null means any")
    is_required: bool
    help_text: str | None = Field(description="What to enter, shown under the field; null when none")
    lookup_list: str | None = Field(
        default=None,
        exclude_if=lambda v: v is None,
        description="For a `lookup`: the code of its list (ADR 0021). Only present for a lookup",
    )


class MetaClass(BaseModel):
    code: str
    label: str
    parent: str | None = Field(description="Code of the parent class; null for the root")
    description: str | None
    is_abstract: bool = Field(description="Abstract classes group others and have no CIs of their own")
    deprecated: bool = Field(
        description="Set on this class: no new CIs in it and its subclasses; its CIs stay and may change"
    )
    depth: int = Field(description="0 for the root class, 1 for its children, and so on")
    items: int = Field(description="Live CIs of this class itself (not of its subclasses) that you may read")
    attributes: list[MetaAttribute] = Field(description="The attributes defined on this class, not the inherited ones")


class MetaRelType(BaseModel):
    code: str
    forward_label: str = Field(description="Read from the source, e.g. `runs on`")
    reverse_label: str = Field(description="Read from the target, e.g. `hosts`")
    impact_flows: ImpactFlow = Field(
        description="`to_source`: if the target fails, the source is impacted (A depends on B); `to_target`: the "
        "other way; `both`; `none`"
    )
    provider_mode: Literal["all_required", "any_of"] = Field(
        description="`all_required`: one failed provider takes the CI down; `any_of`: providers are alternatives"
    )
    is_symmetric: bool = Field(description="A to B means the same as B to A")
    is_containment: bool
    relationships: int = Field(description="Live relationships of this type that you may read")
    attributes: list[MetaAttribute] = Field(
        default_factory=list,
        exclude_if=lambda v: not v,
        description="The attributes a relationship of this type may have (ADR 0025), by code; `ref_class` is always "
        "null. Only present when it has some",
    )


class MetaRelRule(BaseModel):
    rel_type: str
    source_class: str = Field(description="Its subclasses are allowed too")
    target_class: str = Field(description="Its subclasses are allowed too")
    max_targets: int | None = Field(description="Most targets per source CI; null means no limit")
    impact_flows: ImpactFlow | None = Field(description="Null: the direction of the relationship type")


class Metamodel(BaseModel):
    version: int = Field(description="Grows with every change of the metamodel: read the metamodel again when it moves")
    classes: list[MetaClass] = Field(description="Every class, parents before children")
    rel_types: list[MetaRelType]
    rel_rules: list[MetaRelRule] = Field(description="Which relationship types may link which classes")


class MetamodelChange(BaseModel):
    id: int = Field(description="The version of the metamodel after this change")
    at: datetime
    kind: Literal["class", "attribute", "rel_type", "rel_rule", "rel_attribute", "lifecycle_transition"] = Field(
        description="`rel_attribute`: an attribute of a relationship type (ADR 0025); `lifecycle_transition`: an "
        "allowed change of lifecycle (ADR 0027)"
    )
    item: str = Field(
        description="What changed, e.g. `server`, `server.fqdn`, `runs_on: application to host`, `data_flow.port`, "
        "`host: active to retired`"
    )
    op: Literal["I", "U", "D"] = Field(description="`I` added, `U` changed, `D` deleted")
    diff: dict[str, JsonValue] = Field(description='`{"field": [old, new]}`, with codes, not ids')
    change_set: ChangeSet | None = Field(
        description="Who, why and from where; null for a change made in the database directly (a migration)"
    )


Code = Annotated[str, Field(pattern=_CODE, min_length=1, max_length=50)]
Label = Annotated[str, Field(min_length=1, max_length=200)]
Text = Annotated[str, Field(max_length=2000)]


class ClassIn(BaseModel):
    """A new class. Its code and its parent are final."""

    model_config = ConfigDict(extra="forbid")
    code: Code
    label: Label
    parent: str = Field(description="Code of the parent class, e.g. `ci` or `host`")
    description: Text | None = None
    is_abstract: bool = Field(default=False, description="Abstract classes group others and have no CIs of their own")


class ClassPatch(BaseModel):
    """Changes to a class: only the fields sent change."""

    model_config = ConfigDict(extra="forbid")
    label: Label | None = None
    description: Text | None = None
    is_abstract: bool | None = Field(default=None, description="A class with live CIs cannot become abstract")
    deprecated: bool | None = Field(default=None, description="No new CIs in this class and its subclasses")


class AttributeIn(BaseModel):
    """A new attribute of a class. Its code is final."""

    model_config = ConfigDict(extra="forbid")
    code: Code = Field(
        description="Not `class`, `name`, `lifecycle`, `organization`, `criticality`, `product_model` or `os`"
    )
    label: Label
    data_type: DataType
    enum_values: list[Annotated[str, Field(max_length=200)]] | None = Field(
        default=None, max_length=500, description="For an `enum` only: the allowed values"
    )
    ref_class: str | None = Field(default=None, description="For a `ci_ref` only: the class the CI must be of")
    lookup_list: str | None = Field(default=None, description="For a `lookup` only: the code of its list")
    is_required: bool = False
    help_text: Text | None = None
    fill_value: JsonValue | None = Field(
        default=None,
        description="With `is_required`: the value given first to the live CIs of the class that have none",
    )


class AttributePatch(BaseModel):
    """Changes to an attribute: only the fields sent change. A new type must fit every live value."""

    model_config = ConfigDict(extra="forbid")
    label: Label | None = None
    data_type: DataType | None = None
    enum_values: list[Annotated[str, Field(max_length=200)]] | None = Field(default=None, max_length=500)
    ref_class: str | None = None
    lookup_list: str | None = Field(default=None, description="For a `lookup`: the code of its list")
    is_required: bool | None = Field(
        default=None, description="Required only when every live CI of the class has a value, or with `fill_value`"
    )
    help_text: Text | None = None
    fill_value: JsonValue | None = Field(
        default=None,
        description="When the attribute becomes required: the value given first to the live CIs that have none",
    )


class RelTypeIn(BaseModel):
    """A new relationship type. Its code is final."""

    model_config = ConfigDict(extra="forbid")
    code: Code
    forward_label: Label
    reverse_label: Label
    impact_flows: ImpactFlow = "to_source"
    provider_mode: Literal["all_required", "any_of"] = "all_required"
    is_symmetric: bool = False
    is_containment: bool = False


class RelTypePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    forward_label: Label | None = None
    reverse_label: Label | None = None
    impact_flows: ImpactFlow | None = None
    provider_mode: Literal["all_required", "any_of"] | None = None
    is_symmetric: bool | None = Field(default=None, description="Only for a type without live relationships")
    is_containment: bool | None = None


RelDataType = Literal[
    "string",
    "text",
    "markdown",
    "int",
    "decimal",
    "bool",
    "date",
    "timestamp",
    "enum",
    "ip",
    "cidr",
    "mac",
    "json",
    "url",
    "email",
    "phone",
    "duration",
    "lookup",
]
"""The type of an attribute of a relationship (ADR 0025): every type of an attribute of a class but `ci_ref`."""


class RelAttributeIn(BaseModel):
    """A new attribute of a relationship type (ADR 0025). Its code is final."""

    model_config = ConfigDict(extra="forbid")
    code: Code = Field(
        description="Not `source_class`, `source_name`, `rel_type`, `target_class` or `target_name` (CSV columns)"
    )
    label: Label
    data_type: RelDataType
    enum_values: list[Annotated[str, Field(max_length=200)]] | None = Field(
        default=None, max_length=500, description="For an `enum` only: the allowed values"
    )
    lookup_list: str | None = Field(default=None, description="For a `lookup` only: the code of its list")
    is_required: bool = Field(
        default=False, description="Only when every live relationship of the type has a value already"
    )
    help_text: Text | None = None


class RelAttributePatch(BaseModel):
    """Changes to an attribute of a relationship type: only the fields sent change. A new type must fit every live
    value."""

    model_config = ConfigDict(extra="forbid")
    label: Label | None = None
    data_type: RelDataType | None = None
    enum_values: list[Annotated[str, Field(max_length=200)]] | None = Field(default=None, max_length=500)
    lookup_list: str | None = Field(default=None, description="For a `lookup`: the code of its list")
    is_required: bool | None = Field(
        default=None, description="Required only when every live relationship of the type has a value"
    )
    help_text: Text | None = None


class RelRuleIn(BaseModel):
    """Allow a relationship type between two classes and their subclasses."""

    model_config = ConfigDict(extra="forbid")
    rel_type: str
    source_class: str
    target_class: str
    max_targets: int | None = Field(default=None, ge=1, le=2_147_483_647, description="Null: no limit")
    impact_flows: ImpactFlow | None = Field(default=None, description="Null: the direction of the relationship type")


class RelRulePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_targets: int | None = Field(
        default=None, ge=1, le=2_147_483_647, description="Null: no limit. Lower only when no CI has more"
    )
    impact_flows: ImpactFlow | None = Field(default=None, description="Null: the direction of the relationship type")


def _changes(body: BaseModel) -> object:
    """The fields the client sent, as a JSON parameter: a field left out does not change."""
    return store.json_param(body.model_dump(mode="json", exclude_unset=True))


@router.get("/metamodel", operation_id="get_metamodel")
async def get_metamodel(request: Request) -> Metamodel:
    """The whole metamodel: classes with their own attributes, relationship types and rules, and its version. Any role
    may read it."""
    async with store.session(request) as s:
        row = await s.fetch("metamodel", store.METAMODEL)
    return Metamodel.model_validate(row)


@router.get("/metamodel/history", operation_id="metamodel_history")
async def metamodel_history(
    request: Request, limit: Annotated[int, Query(ge=1, le=1000)] = 100
) -> list[MetamodelChange]:
    """The latest changes of the metamodel, newest first, with who made them."""
    async with store.session(request) as s:
        row = await s.fetch("metamodel history", store.METAMODEL_HISTORY, {"limit": limit})
    return [MetamodelChange.model_validate(v) for v in _as_list(row)]


@router.post("/metamodel/classes", operation_id="create_class", status_code=201, responses=_META_CREATE_ERRORS)
async def create_class(
    body: ClassIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> MetaClass:
    """Add a class under another one (administrators only). It inherits the attributes, relationship rules and rights
    of the classes above it."""
    params = body.model_dump()
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create class", store.CREATE_CLASS, params)
    return MetaClass.model_validate(row)


@router.patch("/metamodel/classes/{code}", operation_id="update_class", responses=_META_ERRORS)
async def update_class(
    code: str,
    body: ClassPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> MetaClass:
    """Change the label, the description, or the abstract or deprecated flag of a class (administrators only)."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update class", store.UPDATE_CLASS, {"code": code, "changes": _changes(body)})
    return MetaClass.model_validate(_or_404(row, "class"))


@router.delete("/metamodel/classes/{code}", operation_id="delete_class", status_code=204, responses=_META_DELETE_ERRORS)
async def delete_class(
    code: str,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Delete a class that was never used (administrators only): no subclass, no CI (deleted ones count), no right set
    on it. A class with CIs is deprecated instead."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _or_404(await s.fetch("delete class", store.DELETE_CLASS, {"code": code}), "class")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/metamodel/classes/{code}/attributes",
    operation_id="create_attribute",
    status_code=201,
    responses=_META_ERRORS,
)
async def create_attribute(
    code: str,
    body: AttributeIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> MetaAttribute:
    """Add an attribute to a class and its subclasses (administrators only)."""
    params = {"class": code, "attr": store.json_param(body.model_dump(mode="json"))}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create attribute", store.CREATE_ATTRIBUTE, params)
    return MetaAttribute.model_validate(_or_404(row, "class"))


@router.patch(
    "/metamodel/classes/{code}/attributes/{attribute}", operation_id="update_attribute", responses=_META_ERRORS
)
async def update_attribute(
    code: str,
    attribute: str,
    body: AttributePatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> MetaAttribute:
    """Change an attribute defined on this class (administrators only). A new type must fit every live value; the
    attribute becomes required only when every live CI has a value, or with `fill_value`."""
    params = {"class": code, "code": attribute, "changes": _changes(body)}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update attribute", store.UPDATE_ATTRIBUTE, params)
    return MetaAttribute.model_validate(_or_404(row, "attribute"))


@router.post("/metamodel/rel-types", operation_id="create_rel_type", status_code=201, responses=_META_CREATE_ERRORS)
async def create_rel_type(
    body: RelTypeIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> MetaRelType:
    """Add a relationship type (administrators only). Add rules to say which classes it may link."""
    params = {"rel_type": store.json_param(body.model_dump(mode="json"))}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create relationship type", store.CREATE_REL_TYPE, params)
    return MetaRelType.model_validate(row)


@router.patch("/metamodel/rel-types/{rel_type}", operation_id="update_rel_type", responses=_META_ERRORS)
async def update_rel_type(
    rel_type: str,
    body: RelTypePatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> MetaRelType:
    """Change the labels, the direction of impact, the provider mode, the symmetry or the containment of a relationship
    type (administrators only). The symmetry and the containment of a type that comes with Cairn do not change."""
    params = {"code": rel_type, "changes": _changes(body)}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update relationship type", store.UPDATE_REL_TYPE, params)
    return MetaRelType.model_validate(_or_404(row, "relationship type"))


@router.post(
    "/metamodel/rel-types/{rel_type}/attributes",
    operation_id="create_rel_attribute",
    status_code=201,
    responses=_META_ERRORS,
)
async def create_rel_attribute(
    rel_type: str,
    body: RelAttributeIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> MetaAttribute:
    """Add an attribute to the relationships of a type (administrators only, ADR 0025)."""
    params = {"rel_type": rel_type, "attr": store.json_param(body.model_dump(mode="json"))}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create relationship attribute", store.CREATE_REL_ATTRIBUTE, params)
    return MetaAttribute.model_validate(_or_404(row, "relationship type"))


@router.patch(
    "/metamodel/rel-types/{rel_type}/attributes/{attribute}",
    operation_id="update_rel_attribute",
    responses=_META_ERRORS,
)
async def update_rel_attribute(
    rel_type: str,
    attribute: str,
    body: RelAttributePatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> MetaAttribute:
    """Change an attribute of a relationship type (administrators only). A new type must fit every live value; the
    attribute becomes required only when every live relationship of the type has a value."""
    params = {"rel_type": rel_type, "code": attribute, "changes": _changes(body)}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update relationship attribute", store.UPDATE_REL_ATTRIBUTE, params)
    return MetaAttribute.model_validate(_or_404(row, "relationship attribute"))


@router.post("/metamodel/rel-rules", operation_id="create_rel_rule", status_code=201, responses=_META_CREATE_ERRORS)
async def create_rel_rule(
    body: RelRuleIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> MetaRelRule:
    """Allow a relationship type between two classes and their subclasses (administrators only)."""
    params = {"rule": store.json_param(body.model_dump(mode="json"))}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create relationship rule", store.CREATE_REL_RULE, params)
    return MetaRelRule.model_validate(row)


_RULE_PATH = "/metamodel/rel-rules/{rel_type}/{source_class}/{target_class}"


@router.patch(_RULE_PATH, operation_id="update_rel_rule", responses=_META_ERRORS)
async def update_rel_rule(
    rel_type: str,
    source_class: str,
    target_class: str,
    body: RelRulePatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> MetaRelRule:
    """Change the maximum number of targets or the direction of impact of a rule (administrators only). A located_in
    rule that comes with Cairn keeps its maximum: it may only be lowered."""
    params = {"rel_type": rel_type, "source": source_class, "target": target_class, "changes": _changes(body)}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update relationship rule", store.UPDATE_REL_RULE, params)
    return MetaRelRule.model_validate(_or_404(row, "relationship rule"))


@router.delete(_RULE_PATH, operation_id="delete_rel_rule", status_code=204, responses=_META_DELETE_ERRORS)
async def delete_rel_rule(
    rel_type: str,
    source_class: str,
    target_class: str,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Delete a rule added through the API that no live relationship needs (administrators only). The rules that come
    with Cairn stay."""
    params = {"rel_type": rel_type, "source": source_class, "target": target_class}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _or_404(await s.fetch("delete relationship rule", store.DELETE_REL_RULE, params), "relationship rule")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Lookup lists, product models and end of life (migration 0020, ADR 0021) -----------------------------------------

_LIST_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Only an administrator changes lists"},
    404: {"description": "No such list or value"},
    409: {"description": "A list or a value with this code exists already"},
    422: {"description": "Invalid request, or a change the data does not allow (the message says why)"},
}
_CATALOG_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Only an administrator or an importer changes manufacturers and product models"},
    404: {"description": "No such manufacturer or product model"},
    409: {"description": "One with this name exists already, or it changed since `row_version`: read it again"},
    422: {"description": "Invalid request, or a change the data does not allow (the message says why)"},
}
_RULE_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Only an administrator changes the rules"},
    404: {"description": "No such rule"},
    409: {"description": "The rule exists already"},
    422: {"description": "Unknown class, or items need the rule (the message says why)"},
}
ValueCode = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_.-]*$", min_length=1, max_length=50)]
ModelField = Literal["product_model", "os_model"]


def _create(errors: dict[int | str, dict[str, object]]) -> dict[int | str, dict[str, object]]:
    return {k: v for k, v in errors.items() if k != 404}


class LookupValue(BaseModel):
    code: str = Field(description="What items store; it never changes")
    label: str
    active: bool = Field(description="An inactive value is not offered any more; the items that have it keep it")
    sort_order: int = Field(description="Values are shown by this number, then by label")


class LookupAttribute(BaseModel):
    class_: str = Field(alias="class")
    code: str
    label: str

    model_config = ConfigDict(populate_by_name=True)


class LookupRelAttribute(BaseModel):
    rel_type: str
    code: str
    label: str


class LookupList(BaseModel):
    code: str = Field(description="It never changes")
    label: str
    description: str | None
    values: list[LookupValue]
    attributes: list[LookupAttribute] = Field(description="The attributes that take their values from this list")
    rel_attributes: list[LookupRelAttribute] = Field(
        default_factory=list,
        description="The attributes of relationship types (ADR 0025) that take their values from this list",
    )


class LookupListIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Code
    label: Label
    description: Text | None = None


class LookupListPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Label | None = None
    description: Text | None = None


class LookupValueOut(LookupValue):
    list: str = Field(description="The code of its list")


class LookupValueIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: ValueCode
    label: Label
    active: bool = True
    sort_order: int = Field(default=100, ge=-1_000_000, le=1_000_000)


class LookupValuePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Label | None = None
    active: bool | None = None
    sort_order: int | None = Field(default=None, ge=-1_000_000, le=1_000_000)


class Manufacturer(BaseModel):
    id: uuid.UUID
    name: str
    notes: str | None
    row_version: int
    models: int = Field(description="Its product models")


class ManufacturerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Label
    notes: Text | None = None


class ManufacturerPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Label | None = None
    notes: Text | None = None
    row_version: int | None = Field(
        default=None, ge=1, le=2_147_483_647, description="Change it only if it is still at this version; else 409"
    )


class ManufacturerRef(BaseModel):
    id: uuid.UUID
    name: str


class ProductModel(BaseModel):
    id: uuid.UUID
    manufacturer: ManufacturerRef
    name: str
    version: str = Field(description="Empty when the model has no version")
    kind: ModelKind
    end_of_sale: date | None
    end_of_support: date | None = Field(description="End of standard support (end of life)")
    end_of_extended_support: date | None
    notes: str | None
    eol_status: EolStatus = Field(description="Where `end_of_support` stands")
    items: int = Field(description="Live CIs you may read whose product model or operating system it is")
    row_version: int
    created_at: datetime
    updated_at: datetime


class ProductModelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    manufacturer_id: uuid.UUID
    name: Label
    version: Annotated[str, Field(max_length=100)] = ""
    kind: ModelKind = Field(description="It never changes")
    end_of_sale: date | None = None
    end_of_support: date | None = None
    end_of_extended_support: date | None = None
    notes: Text | None = None


class ProductModelPatch(BaseModel):
    """Changes to a product model: only the fields sent change; null clears a date or the notes. The kind never
    changes."""

    model_config = ConfigDict(extra="forbid")
    manufacturer_id: uuid.UUID | None = None
    name: Label | None = None
    version: Annotated[str, Field(max_length=100)] | None = None
    end_of_sale: date | None = None
    end_of_support: date | None = None
    end_of_extended_support: date | None = None
    notes: Text | None = None
    row_version: int | None = Field(
        default=None, ge=1, le=2_147_483_647, description="Change it only if it is still at this version; else 409"
    )

    @field_validator("manufacturer_id", mode="before")
    @classmethod
    def _manufacturer_not_null(cls, value: object) -> object:
        """Left out, the manufacturer does not change; null is refused (422): a model always has one."""
        if value is None:
            raise ValueError("a product model always has a manufacturer: send its id, or leave the field out")
        return value


class ModelRule(BaseModel):
    class_: str = Field(alias="class", description="Its subclasses follow the rule too")
    class_label: str
    field: ModelField = Field(description="`product_model`: what the item is; `os_model`: the system it runs")
    kind: ModelKind

    model_config = ConfigDict(populate_by_name=True)


class ModelRuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    class_: str = Field(alias="class")
    field: ModelField
    kind: ModelKind


class ModelKinds(BaseModel):
    product_model: list[ModelKind] = Field(description="The kinds its product model may have; empty: none")
    os_model: list[ModelKind] = Field(description="The kinds its operating system model may have; empty: none")


class CatalogChange(BaseModel):
    id: int
    at: datetime
    kind: Literal["lookup_list", "lookup_value", "manufacturer", "product_model", "model_rule"]
    item_id: str = Field(description="The id, or the code, of what changed")
    item: str = Field(description="What changed, in words")
    op: Literal["I", "U", "D"] = Field(description="`I` added, `U` changed, `D` deleted")
    diff: dict[str, JsonValue] = Field(description='`{"field": [old, new]}`')
    change_set: ChangeSet | None = Field(description="Who and why; null for a change made by a migration")


class EndOfSupportItem(BaseModel):
    ci: CIRef
    lifecycle: str
    criticality: Criticality | None
    organization_id: uuid.UUID | None
    organization_name: str | None
    end_of_support: date = Field(description="The earliest end of support of its product model and operating system")
    eol_status: EolStatus = Field(
        description="As on the item page: `ended`, `ending_soon` (within 180 days) or `supported`; `within_days` "
        "only chooses the items listed"
    )
    product_model: ProductModelRef | None
    os_model: ProductModelRef | None


class EndOfSupportReport(BaseModel):
    within_days: int
    total: int = Field(description="CIs that match, all pages together")
    limit: int
    offset: int
    items: list[EndOfSupportItem]


def _patch(body: BaseModel) -> tuple[object, int | None]:
    """The fields sent, as a JSON parameter, without `row_version`; and `row_version`."""
    sent = body.model_dump(mode="json", exclude_unset=True)
    version = sent.pop("row_version", None)
    return store.json_param(sent), version if isinstance(version, int) else None


def _no_conflict(row: object | None, what: str) -> object:
    if isinstance(row, dict) and row.get("conflict") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, f"the {what} was changed by someone else: read it again")
    return _or_404(row, what)


@router.get("/lookup-lists", operation_id="list_lookup_lists")
async def list_lookup_lists(request: Request) -> list[LookupList]:
    """Every list with its values (inactive ones too) and the attributes that use it. Any role may read them."""
    async with store.session(request) as s:
        row = await s.fetch("lookup lists", store.LOOKUP_LISTS)
    return [LookupList.model_validate(v) for v in _as_list(row)]


@router.post("/lookup-lists", operation_id="create_lookup_list", status_code=201, responses=_create(_LIST_ERRORS))
async def create_lookup_list(
    body: LookupListIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> LookupList:
    """Add a list (administrators only). Its code is final."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create lookup list", store.CREATE_LOOKUP_LIST, body.model_dump())
    return LookupList.model_validate(row)


@router.patch("/lookup-lists/{code}", operation_id="update_lookup_list", responses=_LIST_ERRORS)
async def update_lookup_list(
    code: str,
    body: LookupListPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> LookupList:
    """Change the label or the description of a list (administrators only)."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update lookup list", store.UPDATE_LOOKUP_LIST, {"code": code, "changes": _changes(body)})
    return LookupList.model_validate(_or_404(row, "list"))


@router.delete("/lookup-lists/{code}", operation_id="delete_lookup_list", status_code=204, responses=_LIST_ERRORS)
async def delete_lookup_list(
    code: str,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Delete a list that no attribute uses, with its values (administrators only)."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _or_404(await s.fetch("delete lookup list", store.DELETE_LOOKUP_LIST, {"code": code}), "list")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/lookup-lists/{code}/values", operation_id="create_lookup_value", status_code=201, responses=_LIST_ERRORS)
async def create_lookup_value(
    code: str,
    body: LookupValueIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> LookupValueOut:
    """Add a value to a list (administrators only). Its code is final; a value is never deleted, it becomes
    inactive."""
    params = {
        "code": code,
        "value": body.code,
        "label": body.label,
        "active": body.active,
        "sort_order": body.sort_order,
    }
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create lookup value", store.CREATE_LOOKUP_VALUE, params)
    return LookupValueOut.model_validate(_or_404(row, "list"))


@router.patch("/lookup-lists/{code}/values/{value}", operation_id="update_lookup_value", responses=_LIST_ERRORS)
async def update_lookup_value(
    code: str,
    value: str,
    body: LookupValuePatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> LookupValueOut:
    """Change the label, the order or the active flag of a value (administrators only)."""
    params = {"code": code, "value": value, "changes": _changes(body)}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update lookup value", store.UPDATE_LOOKUP_VALUE, params)
    return LookupValueOut.model_validate(_or_404(row, "value"))


@router.get("/manufacturers", operation_id="list_manufacturers")
async def list_manufacturers(request: Request) -> list[Manufacturer]:
    """Every manufacturer, by name, with its number of product models."""
    async with store.session(request) as s:
        row = await s.fetch("manufacturers", store.LIST_MANUFACTURERS)
    return [Manufacturer.model_validate(v) for v in _as_list(row)]


@router.post("/manufacturers", operation_id="create_manufacturer", status_code=201, responses=_create(_CATALOG_ERRORS))
async def create_manufacturer(
    body: ManufacturerIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Manufacturer:
    """Add a manufacturer (administrators and importers). Two manufacturers never have the same name (case
    ignored)."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create manufacturer", store.CREATE_MANUFACTURER, body.model_dump())
    return Manufacturer.model_validate(row)


@router.patch("/manufacturers/{manufacturer_id}", operation_id="update_manufacturer", responses=_CATALOG_ERRORS)
async def update_manufacturer(
    manufacturer_id: uuid.UUID,
    body: ManufacturerPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Manufacturer:
    """Change the name or the notes of a manufacturer (administrators and importers)."""
    changes, version = _patch(body)
    params = {"id": manufacturer_id, "changes": changes, "row_version": version}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update manufacturer", store.UPDATE_MANUFACTURER, params)
    return Manufacturer.model_validate(_no_conflict(row, "manufacturer"))


@router.delete(
    "/manufacturers/{manufacturer_id}", operation_id="delete_manufacturer", status_code=204, responses=_CATALOG_ERRORS
)
async def delete_manufacturer(
    manufacturer_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Delete a manufacturer without product models (administrators and importers)."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _or_404(
            await s.fetch("delete manufacturer", store.DELETE_MANUFACTURER, {"id": manufacturer_id}), "manufacturer"
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/product-models", operation_id="list_product_models")
async def list_product_models(
    request: Request,
    q: Annotated[
        str | None,
        Query(description="Case-insensitive part of the manufacturer, the name or the version", max_length=200),
    ] = None,
    kind: Annotated[ModelKind | None, Query(description="Only the models of this kind")] = None,
    manufacturer: Annotated[uuid.UUID | None, Query(description="Only the models of this manufacturer")] = None,
    id_: Annotated[list[uuid.UUID] | None, Query(alias="id", description="Only these models", max_length=200)] = None,
    eol_status: Annotated[
        list[EolStatus] | None, Query(description="Only the models with one of these statuses")
    ] = None,
) -> list[ProductModel]:
    """Every product model, by manufacturer, name and version, with its end-of-life dates and the number of CIs that
    use it. Any role may read them."""
    params: dict[str, object] = {
        "q": q or None,
        "kind": kind,
        "manufacturer": manufacturer,
        "ids": id_ or None,
        "eol": eol_status or None,
    }
    async with store.session(request) as s:
        row = await s.fetch("product models", store.LIST_PRODUCT_MODELS, params)
    return [ProductModel.model_validate(v) for v in _as_list(row)]


@router.post(
    "/product-models", operation_id="create_product_model", status_code=201, responses=_create(_CATALOG_ERRORS)
)
async def create_product_model(
    body: ProductModelIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> ProductModel:
    """Add a product model (administrators and importers). A manufacturer has one model of a name and version (case
    ignored). Its kind is final."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create product model", store.CREATE_PRODUCT_MODEL, body.model_dump())
    return ProductModel.model_validate(_or_422(row, "manufacturer"))


@router.patch("/product-models/{model_id}", operation_id="update_product_model", responses=_CATALOG_ERRORS)
async def update_product_model(
    model_id: uuid.UUID,
    body: ProductModelPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> ProductModel:
    """Change a product model (administrators and importers): its manufacturer, name, version, dates or notes."""
    changes, version = _patch(body)
    params = {"id": model_id, "changes": changes, "row_version": version}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update product model", store.UPDATE_PRODUCT_MODEL, params)
    return ProductModel.model_validate(_no_conflict(row, "product model"))


@router.delete(
    "/product-models/{model_id}", operation_id="delete_product_model", status_code=204, responses=_CATALOG_ERRORS
)
async def delete_product_model(
    model_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Delete a product model that no CI uses, deleted CIs too (administrators and importers)."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _or_404(await s.fetch("delete product model", store.DELETE_PRODUCT_MODEL, {"id": model_id}), "product model")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/product-model-rules", operation_id="list_model_rules")
async def list_model_rules(request: Request) -> list[ModelRule]:
    """Which kinds of product model the CIs of each class (and of its subclasses) may point to, per field."""
    async with store.session(request) as s:
        row = await s.fetch("model rules", store.LIST_MODEL_RULES)
    return [ModelRule.model_validate(v) for v in _as_list(row)]


@router.post("/product-model-rules", operation_id="create_model_rule", status_code=201, responses=_create(_RULE_ERRORS))
async def create_model_rule(
    body: ModelRuleIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> ModelRule:
    """Let the CIs of a class and its subclasses point to models of a kind, in a field (administrators only)."""
    params = {"class": body.class_, "field": body.field, "kind": body.kind}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create model rule", store.CREATE_MODEL_RULE, params)
    return ModelRule.model_validate(_or_422(row, "class"))


@router.delete(
    "/product-model-rules/{class_code}/{field}/{kind}",
    operation_id="delete_model_rule",
    status_code=204,
    responses=_RULE_ERRORS,
)
async def delete_model_rule(
    class_code: str,
    field: ModelField,
    kind: ModelKind,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Remove a rule that no live CI needs (administrators only)."""
    params = {"class": class_code, "field": field, "kind": kind}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _or_404(await s.fetch("delete model rule", store.DELETE_MODEL_RULE, params), "rule")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/classes/{code}/model-kinds", operation_id="class_model_kinds", responses={404: _ERRORS[404]})
async def class_model_kinds(code: str, request: Request) -> ModelKinds:
    """The kinds of product model a CI of this class may point to, in each field (rules of the classes above it
    included)."""
    async with store.session(request) as s:
        row = await s.fetch("class model kinds", store.CLASS_MODEL_KINDS, {"class": code})
    return ModelKinds.model_validate(_or_404(row, "class"))


@router.get("/catalog/history", operation_id="catalog_history")
async def catalog_history(request: Request, limit: Annotated[int, Query(ge=1, le=1000)] = 100) -> list[CatalogChange]:
    """The latest changes of lists, values, manufacturers, product models and rules, newest first."""
    async with store.session(request) as s:
        row = await s.fetch("catalog history", store.CATALOG_HISTORY, {"limit": limit})
    return [CatalogChange.model_validate(v) for v in _as_list(row)]


@router.get("/reports/end-of-support", operation_id="end_of_support")
async def end_of_support(
    request: Request,
    within_days: Annotated[
        int, Query(ge=0, le=3650, description="Also the CIs whose end of support comes within this many days")
    ] = 180,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> EndOfSupportReport:
    """The live CIs you may read whose end of support (the earliest of their product model and operating system) has
    passed or comes within `within_days` days, earliest first. Retired and disposed CIs are left out."""
    params = {"within_days": within_days, "limit": limit, "offset": offset}
    async with store.session(request) as s:
        row = await s.fetch("end of support report", store.END_OF_SUPPORT, params)
    return EndOfSupportReport.model_validate(row)


# --- Identifiers, uniqueness rules and duplicates (ADR 0024) ---------------------------------------------------------

UniquenessScope = Literal["global", "organization"]
"""Where values must differ: over all organizations, or within each organization."""

_IDENTIFIER_ERRORS: dict[int | str, dict[str, object]] = {
    403: _ERRORS[403],
    404: _ERRORS[404],
    409: {"description": _DUPLICATE + ", or the item has this identifier already"},
    422: {"description": "Unknown kind, a value not valid for its kind, or a deleted item"},
}
_UNIQUE_RULE_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Only administrators change uniqueness rules"},
    404: {"description": "No such rule"},
    409: {"description": "The rule exists already"},
    422: {"description": "Unknown class, kind or attribute, or live items share a value (the message names up to 3)"},
}


class IdentifierKind(BaseModel):
    code: str
    label: str
    normalize: Literal["upper", "lower", "fqdn", "mac", "exact", "git_url"] = Field(
        description="How values compare: `upper` and `lower` ignore case, `fqdn` also a trailing dot, `mac` the "
        "separators (written `aa:bb:cc:dd:ee:ff`), `exact` only spaces around, `git_url` the scheme, the user, "
        "the port, `.git` and the case of the host of a Git address"
    )
    description: str | None


class UniquenessRule(BaseModel):
    id: int
    class_: str = Field(alias="class", description="The rule covers the items of this class and of its subclasses")
    class_label: str
    identifier_kind: str | None = Field(description="The kind of identifier whose values must differ")
    attribute: str | None = Field(description="Or the attribute whose values must differ; `name` is the name")
    field_label: str = Field(description="What must differ, in words: `serial number`, `name`, `attribute FQDN`")
    scope: UniquenessScope
    created_at: datetime

    model_config = ConfigDict(populate_by_name=True)


class UniquenessRuleIn(BaseModel):
    """A new rule: one identifier kind or one attribute. A rule never changes: delete it and add another."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    class_: str = Field(alias="class", min_length=1, max_length=100, description="Code of a class")
    identifier_kind: IdentifierKindCode | None = None
    attribute: IdentifierKindCode | None = Field(
        default=None, description="An attribute the class has (its own or inherited), or `name`"
    )
    scope: UniquenessScope = "global"


class UniquenessRuleChange(BaseModel):
    id: int
    at: datetime
    rule_id: int
    op: Literal["I", "D"] = Field(description="`I` added, `D` deleted")
    rule: dict[str, JsonValue] = Field(description="The rule: class, identifier_kind, attribute, scope (codes)")
    change_set: ChangeSet | None = Field(description="Who and why; null for a change made in the database directly")


class DuplicateItem(BaseModel):
    id: uuid.UUID
    name: str
    class_: str = Field(alias="class")
    class_label: str
    lifecycle: str
    organization_id: uuid.UUID | None
    organization_name: str | None

    model_config = ConfigDict(populate_by_name=True)


class DuplicateReason(BaseModel):
    reason: Literal["identifier", "same_name", "similar_name"] = Field(
        description="`identifier`: they share an identifier; `same_name`: same class and the same name once case, "
        "spaces and punctuation are left out; `similar_name`: same class, same digits, names alike (typos)"
    )
    kind: str | None = Field(default=None, description="For `identifier`: its kind")
    value: str | None = Field(default=None, description="For `identifier`: the normalized value they share")
    similarity: float | None = Field(default=None, description="For `similar_name`: from 0.8 to 1")


class DuplicatePair(BaseModel):
    a: DuplicateItem = Field(description="The older item (for a shared identifier: the first that had it)")
    b: DuplicateItem
    reasons: list[DuplicateReason]


class DuplicatesReport(BaseModel):
    total: int = Field(description="Pairs found, all pages together")
    limit: int
    offset: int
    pairs: list[DuplicatePair] = Field(description="Pairs with a shared identifier first, then by name")


@router.get("/identifier-kinds", operation_id="list_identifier_kinds")
async def list_identifier_kinds(request: Request) -> list[IdentifierKind]:
    """The kinds of identifier, in their order. Any role may read them."""
    async with store.session(request) as s:
        row = await s.fetch("identifier kinds", store.IDENTIFIER_KINDS)
    return [IdentifierKind.model_validate(v) for v in _as_list(row)]


@router.get("/cis/{ci_id}/identifiers", operation_id="ci_identifiers", responses={404: _ERRORS[404]})
async def ci_identifiers(ci_id: uuid.UUID, request: Request) -> list[Identifier]:
    """The identifiers of a CI, by kind then value."""
    async with store.session(request) as s:
        row = await s.fetch("ci identifiers", store.CI_IDENTIFIERS, {"ci": ci_id})
    return [Identifier.model_validate(v) for v in _as_list(_or_404(row, "CI"))]


@router.post("/cis/{ci_id}/identifiers", operation_id="add_identifier", status_code=201, responses=_IDENTIFIER_ERRORS)
async def add_identifier(
    ci_id: uuid.UUID,
    body: IdentifierIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Identifier:
    """Add an identifier to a CI. Changing the identifiers of a CI is changing the CI: it needs the right `update` on
    its class and write access to its organization. The uniqueness rules of its class apply (409)."""
    params = {"ci": ci_id, "kind": body.kind, "value": body.value, "source": body.source}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("add identifier", store.ADD_IDENTIFIER, params)
    return Identifier.model_validate(_or_404(row, "CI"))


@router.delete(
    "/cis/{ci_id}/identifiers/{identifier_id}",
    operation_id="remove_identifier",
    status_code=204,
    responses={k: v for k, v in _IDENTIFIER_ERRORS.items() if k != 409},
)
async def remove_identifier(
    ci_id: uuid.UUID,
    identifier_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Remove an identifier of a CI. Its history stays."""
    params = {"ci": ci_id, "id": identifier_id}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _or_404(await s.fetch("remove identifier", store.REMOVE_IDENTIFIER, params), "identifier")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/uniqueness-rules", operation_id="list_uniqueness_rules")
async def list_uniqueness_rules(request: Request) -> list[UniquenessRule]:
    """Every uniqueness rule, by class. Any role may read them."""
    async with store.session(request) as s:
        row = await s.fetch("uniqueness rules", store.UNIQUENESS_RULES)
    return [UniquenessRule.model_validate(v) for v in _as_list(row)]


@router.post(
    "/uniqueness-rules",
    operation_id="create_uniqueness_rule",
    status_code=201,
    responses={k: v for k, v in _UNIQUE_RULE_ERRORS.items() if k != 404},
)
async def create_uniqueness_rule(
    body: UniquenessRuleIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> UniquenessRule:
    """Add a rule (administrators only): the live items of a class and of its subclasses must have different values
    of an identifier kind, or of an attribute, over all organizations or within each. Refused while live items share
    a value: see `GET /reports/duplicates`."""
    params = {
        "class": body.class_,
        "identifier_kind": body.identifier_kind,
        "attribute": body.attribute,
        "scope": body.scope,
    }
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create uniqueness rule", store.CREATE_UNIQUENESS_RULE, params)
    return UniquenessRule.model_validate(_or_422(row, "class"))


@router.delete(
    "/uniqueness-rules/{rule_id}",
    operation_id="delete_uniqueness_rule",
    status_code=204,
    responses={k: v for k, v in _UNIQUE_RULE_ERRORS.items() if k in (403, 404)},
)
async def delete_uniqueness_rule(
    rule_id: int,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Delete a rule (administrators only)."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _or_404(await s.fetch("delete uniqueness rule", store.DELETE_UNIQUENESS_RULE, {"id": rule_id}), "rule")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/uniqueness-rules/history", operation_id="uniqueness_rule_history")
async def uniqueness_rule_history(
    request: Request, limit: Annotated[int, Query(ge=1, le=1000)] = 100
) -> list[UniquenessRuleChange]:
    """The latest rules added and deleted, newest first."""
    async with store.session(request) as s:
        row = await s.fetch("uniqueness rule history", store.UNIQUENESS_RULE_HISTORY, {"limit": limit})
    return [UniquenessRuleChange.model_validate(v) for v in _as_list(row)]


@router.get("/reports/duplicates", operation_id="duplicates", responses={422: _ERRORS[422]})
async def duplicates(
    request: Request,
    class_: Annotated[
        str | None, Query(alias="class", description="Class code; its subclasses are included", max_length=100)
    ] = None,
    include_obsolete: Annotated[
        bool,
        Query(description="Also the CIs in an obsolete lifecycle state (Retired, Disposed), left out by default"),
    ] = False,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DuplicatesReport:
    """Pairs of live CIs you may read that may be the same thing: they share an identifier, or they are of the same
    class with the same or a very similar name. A candidate, never a merge: check each pair. CIs in an obsolete
    lifecycle state are left out unless `include_obsolete` (ADR 0027)."""
    params = {"class": class_ or None, "limit": limit, "offset": offset}
    sql = store.duplicates_sql(include_obsolete=include_obsolete)
    async with store.session(request) as s:
        row = await s.fetch("duplicates report", sql, params)
    return DuplicatesReport.model_validate(_or_422(row, "class"))


# --- Lifecycle transitions and deleted items (ADR 0027) --------------------------------------------------------------

_TRANSITION_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "Only an administrator changes the lifecycle transitions"},
    404: {"description": "No such class"},
    422: {"description": "Unknown lifecycle state, or a transition from a state to itself"},
}
_RESTORE_ERRORS: dict[int | str, dict[str, object]] = {
    403: {
        "description": "Your roles do not allow deleting (so restoring) items of this class, or you have no write "
        "access to the organization of the item"
    },
    404: _ERRORS[404],
    409: {"description": "The item is not deleted, or " + _DUPLICATE[0].lower() + _DUPLICATE[1:]},
    422: {"description": "The organization of the item is inactive, or its attributes no longer fit its class"},
}


class LifecycleTransition(BaseModel):
    from_: str = Field(alias="from", description="Code of the lifecycle state the item is in")
    to: str = Field(description="Code of the lifecycle state it may go to")

    model_config = ConfigDict(populate_by_name=True)


class LifecycleTransitions(BaseModel):
    """The allowed changes of lifecycle of a class and of its subclasses that have no rules of their own."""

    class_: str = Field(alias="class", description="Code of the class that holds these rules")
    class_label: str
    transitions: list[LifecycleTransition]

    model_config = ConfigDict(populate_by_name=True)


class LifecycleTransitionsIn(BaseModel):
    """The whole list of the transitions of a class; an empty list removes its rules (it follows the class above)."""

    model_config = ConfigDict(extra="forbid")
    transitions: list[LifecycleTransition] = Field(max_length=500)


class ClassLifecycleTransitions(BaseModel):
    """The rules that hold for the items of a class."""

    class_: str = Field(alias="class")
    defined_on: str | None = Field(
        description="The class whose rules hold: this class or the nearest one above it with rules; null when none "
        "has rules, and every change of lifecycle is allowed"
    )
    transitions: list[LifecycleTransition] = Field(description="Empty when `defined_on` is null")

    model_config = ConfigDict(populate_by_name=True)


class DeletedCI(BaseModel):
    id: uuid.UUID
    class_: str = Field(alias="class")
    name: str
    lifecycle: str
    organization_id: uuid.UUID | None = Field(description="The organization that owns the CI")
    organization_name: str | None
    deleted_at: datetime
    deleted_by: str | None = Field(description="Who deleted it; null when you may not read that version")
    reason: str | None = Field(description="Why, as given with the deletion")

    model_config = ConfigDict(populate_by_name=True)


class DeletedCIPage(BaseModel):
    items: list[DeletedCI]
    total: int = Field(description="Number of deleted CIs that match, all pages together")
    limit: int
    offset: int


class RelationshipNotRestored(BaseModel):
    """A relationship deleted with the CI that stays deleted. It can be restored later, alone, with `POST
    /relationships/{id}/restore`, once the reason is gone."""

    id: uuid.UUID
    rel_type: str
    direction: Literal["outgoing", "incoming"] = Field(description="Read from the restored CI")
    ci: CIRef = Field(description="The CI at the other end")
    reason: str = Field(
        description="Why it stays deleted: a rule or your rights refuse it now, or the other end is deleted"
    )


class RestoreResult(BaseModel):
    id: uuid.UUID
    relationships_restored: int = Field(description="Relationships deleted with the CI that are live again")
    relationships_not_restored: list[RelationshipNotRestored] = Field(
        description="Relationships deleted with the CI that a rule or your rights refuse now, or whose other end is "
        "deleted: they stay deleted, and can be restored later with `POST /relationships/{id}/restore`. A "
        "relationship to an item you may not read is not listed: someone who reads both ends restores it"
    )


@router.get("/lifecycle-transitions", operation_id="list_lifecycle_transitions")
async def list_lifecycle_transitions(request: Request) -> list[LifecycleTransitions]:
    """Every class with lifecycle rules of its own, parents first. A class without rules follows the nearest class
    above it with rules; with none, every change of lifecycle is allowed. Any role may read them."""
    async with store.session(request) as s:
        row = await s.fetch("lifecycle transitions", store.LIFECYCLE_TRANSITIONS)
    return [LifecycleTransitions.model_validate(v) for v in _as_list(row)]


@router.put("/lifecycle-transitions/{code}", operation_id="set_lifecycle_transitions", responses=_TRANSITION_ERRORS)
async def set_lifecycle_transitions(
    code: str,
    body: LifecycleTransitionsIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> LifecycleTransitions:
    """Set the allowed changes of lifecycle of a class (administrators only). They hold for its subclasses too, unless
    a subclass has rules of its own. An empty list removes the rules of the class. Each change is in the history of
    the data model."""
    transitions = store.json_array_param([t.model_dump(by_alias=True) for t in body.transitions])
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch(
            "set lifecycle transitions", store.SET_LIFECYCLE_TRANSITIONS, {"class": code, "transitions": transitions}
        )
    return LifecycleTransitions.model_validate(_or_404(row, "class"))


@router.get(
    "/classes/{code}/lifecycle-transitions",
    operation_id="class_lifecycle_transitions",
    responses={404: _ERRORS[404]},
)
async def class_lifecycle_transitions(code: str, request: Request) -> ClassLifecycleTransitions:
    """The allowed changes of lifecycle of the items of a class: its own rules, or those of the nearest class above
    it with rules."""
    async with store.session(request) as s:
        row = await s.fetch("class lifecycle transitions", store.CLASS_LIFECYCLE_TRANSITIONS, {"class": code})
    return ClassLifecycleTransitions.model_validate(_or_404(row, "class"))


@router.get("/deleted-cis", operation_id="list_deleted_cis", responses={422: _ERRORS[422]})
async def list_deleted_cis(
    request: Request,
    q: Annotated[str | None, Query(description="Case-insensitive part of the name", max_length=200)] = None,
    class_: Annotated[
        str | None, Query(alias="class", description="Class code; its subclasses are included", max_length=100)
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DeletedCIPage:
    """A page of the deleted CIs you may read, the latest deleted first, with who deleted them and why."""
    params = {"q": q or None, "class": class_ or None, "limit": limit, "offset": offset}
    async with store.session(request) as s:
        row = await s.fetch("list deleted cis", store.DELETED_CIS, params)
    return DeletedCIPage.model_validate(_or_422(row, "class"))


@router.post("/cis/{ci_id}/restore", operation_id="restore_ci", responses=_RESTORE_ERRORS)
async def restore_ci(
    ci_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> RestoreResult:
    """Bring a deleted CI back, with the relationships deleted with it. Needs the right to delete items of its class.
    Its identifiers and values must still be free under the uniqueness rules (409 otherwise, and nothing changes).
    A relationship that a rule refuses now stays deleted and is listed with the reason."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("restore ci", store.RESTORE_CI, {"id": ci_id})
    found = _or_404(row, "CI")
    if isinstance(found, dict) and found.get("restored") is False:
        raise HTTPException(status.HTTP_409_CONFLICT, "the item is not deleted")
    return RestoreResult.model_validate(found)


@router.post(
    "/relationships/{rel_id}/restore",
    operation_id="restore_relationship",
    responses={
        403: _ERRORS[403],
        404: _ERRORS[404],
        409: {"description": "The relationship is not deleted, or the same relationship is live already"},
        422: {"description": "An end is deleted (restore it first), or a relationship rule refuses it now"},
    },
)
async def restore_relationship(
    rel_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Relationship:
    """Bring one deleted relationship back, for example one that the restore of its CI left deleted (ADR 0027). Both
    ends must be live. The same checks as adding it: the `link` right, write access to the organization of one end
    with read access to the other, and the relationship rules. A relationship to an item you may not read is
    unknown (404)."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        found = _or_404(await s.fetch("restore relationship", store.RESTORE_REL, {"id": rel_id}), "relationship")
        if isinstance(found, dict) and found.get("restored") is False:
            raise HTTPException(status.HTTP_409_CONFLICT, "the relationship is not deleted")
        row = await s.fetch("select relationship", store.GET_REL, {"id": rel_id})
    return Relationship.model_validate(_or_404(row, "relationship"))


# --- The filter engine (roadmap 6.1, ADR 0052) -----------------------------------------------------------------------

_SEARCH_ERRORS: dict[int | str, dict[str, object]] = {
    422: {
        "description": "The query is not valid: an unknown field, class or key, an operator the field does not take, "
        "a value of the wrong type, or a query over the limits (32 kB, 50 conditions, groups 5 levels deep, link "
        "tests 3 levels deep, 200 values in a list, 30 columns, 3 sort keys). The message names the place in the query"
    },
    503: {"description": "The search takes too long: add a class or a condition"},
}
_TOO_SLOW = "this search takes too long; add a class or a condition"


class SearchRequest(BaseModel):
    """A query and the page to return."""

    model_config = ConfigDict(extra="forbid")
    query: query_format.SearchQuery
    limit: int = Field(default=50, ge=1, le=query_format.MAX_LIMIT)
    offset: int = Field(
        default=0, ge=0, le=query_format.MAX_OFFSET, description="Up to 10,000: narrow the search or export past it"
    )


class QueryOnly(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: query_format.SearchQuery


class SearchItem(BaseModel):
    id: uuid.UUID
    cells: dict[str, JsonValue] = Field(
        description="The value of each column, by its name: the stored value of an attribute, `{id, name}` for the "
        "organization, the model as in an item for `product_model` and `os_model`, the list of values as written "
        "(or null) for `identifier:<kind>`"
    )


class SearchPage(BaseModel):
    total: int = Field(description="The number of items that match, among those you may read")
    limit: int
    offset: int
    columns: list[str] = Field(description="The columns of the cells, in order")
    items: list[SearchItem]


class QueryCheck(BaseModel):
    valid: bool
    errors: list[str] = Field(description="What is wrong, in words, starting with the place in the query")


class QuerySql(BaseModel):
    sql: str = Field(
        description="The statement the query runs: $1 is the query (jsonb), $2 the limit and $3 the offset (int)"
    )


class ValueChoice(BaseModel):
    code: str
    label: str


class FilterField(BaseModel):
    field: str = Field(description="The name to use in a query")
    label: str
    kind: str = Field(
        description="id, class, text, identifier, number, date, timestamp, duration, bool, list, criticality, "
        "network, ref, org or json"
    )
    data_type: str | None = Field(description="The data type of an attribute; null for an item field")
    operators: list[str]
    values: list[ValueChoice] | None = Field(description="The allowed values of a list; null for other kinds")
    sortable: bool


def _query_param(query: query_format.SearchQuery) -> object:
    """The query as the one JSON parameter of the engine; 422 for a text that PostgreSQL cannot hold."""
    document = query.document()
    if not query_format.texts_ok(document):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, query_format.TEXT_REFUSED)
    return store.json_param(document)


def _search_limit(request: Request) -> store.TimeLimit:
    return store.TimeLimit(request.app.state.settings.search_timeout_ms, _TOO_SLOW)


@router.post("/search/cis", operation_id="search_cis", responses=_SEARCH_ERRORS, openapi_extra=dict(READ_ONLY_POST))
async def search_cis(body: SearchRequest, request: Request) -> SearchPage:
    """A page of the live items that match a query, with the columns it names and the total, among the items you may
    read (ADR 0052). With `at` in the query, the items as they were at that time, read from history (ADR 0057): you
    see an item at that time only when it belonged then to an organization you may read. A read: every role may call
    it, and it is not in the log of API calls."""
    params = {"query": _query_param(body.query), "limit": body.limit, "offset": body.offset}
    async with store.session(request, time_limit=_search_limit(request)) as s:
        row = await s.fetch("search cis", store.SEARCH_CIS, params)
    return SearchPage.model_validate(row)


@router.post("/search/check", operation_id="check_query", responses=_SEARCH_ERRORS, openapi_extra=dict(READ_ONLY_POST))
async def check_query(body: QueryOnly, request: Request) -> QueryCheck:
    """Check a query against the data model without running it: the errors in words (for a screen that builds a
    query). Today the first error only."""
    params = {"query": _query_param(body.query)}
    async with store.session(request) as s:
        row = await s.fetch("check query", store.CHECK_QUERY, params)
    errors = [str(e) for e in _as_list(row)]
    return QueryCheck(valid=not errors, errors=errors)


@router.get(
    "/search/sql",
    operation_id="query_sql",
    responses={403: {"description": "Only an administrator reads the statement of a query"}, 422: _ERRORS[422]},
)
async def query_sql(
    request: Request,
    query: Annotated[str, Query(description="The query, as JSON", max_length=query_format.MAX_BYTES * 2)],
) -> QuerySql:
    """The statement a query runs, for plan checks (administrators only, docs/data-access.md rule 7)."""
    who = identity(request)
    if who.mode != "open" and "admin" not in who.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only an administrator reads the statement of a query")
    try:
        parsed = query_format.SearchQuery.model_validate_json(query)
    except ValidationError as exc:
        errors = [
            {"type": e["type"], "loc": ("query", "query", *e["loc"]), "msg": e["msg"]}
            for e in exc.errors(include_url=False, include_input=False, include_context=False)
        ]
        raise RequestValidationError(errors) from None
    params = {"query": _query_param(parsed)}
    async with store.session(request) as s:
        row = await s.fetch("query sql", store.QUERY_SQL, params)
    return QuerySql(sql=str(row))


@router.get("/classes/{code}/filter-fields", operation_id="filter_fields", responses={404: _ERRORS[404]})
async def filter_fields(code: str, request: Request) -> list[FilterField]:
    """The fields a query on this class may use, with their operators and values: the item fields, then the
    attributes of the class, its parents and its subclasses. An attribute code with two data types there is left
    out: choose a narrower class."""
    async with store.session(request) as s:
        row = await s.fetch("filter fields", store.FILTER_FIELDS, {"class": code})
    return [FilterField.model_validate(v) for v in _as_list(_or_404(row, "class"))]


def _as_list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise TypeError("expected a JSON array")
    return value


# --- Export to CSV and Excel (roadmap 6.2, ADR 0054) -----------------------------------------------------------------

EXPORT_MAX_ROWS = 100_000
EXPORTS_AT_ONCE = 2  # per API process; a third export is answered 429
EXPORT_SEND_SECONDS = 15 * 60  # the file must reach the reader within this time, else the download stops
_EXPORT_TOO_SLOW = "this export takes too long; add a class or a condition"
_EXPORT_RESPONSES: dict[int | str, dict[str, object]] = {
    200: {
        "description": "The file, written as the rows come (no Content-Length). CSV: UTF-8 with a byte order mark, "
        "lines end in CRLF. Excel: one sheet named Items",
        "content": {
            "text/csv": {"schema": {"type": "string"}},
            export.XLSX_TYPE: {"schema": {"type": "string", "format": "binary"}},
        },
    },
    422: {
        "description": f"The query is not valid (see `POST /search/cis`), or it finds more than "
        f"{EXPORT_MAX_ROWS:,} items: add a condition"
    },
    429: {"description": f"{EXPORTS_AT_ONCE} exports run already: try again in a moment"},
    503: {"description": "The export takes too long: add a class or a condition"},
}


def _export_slots(request: Request) -> export.ExportSlots:
    slots = getattr(request.app.state, "export_slots", None)
    if not isinstance(slots, export.ExportSlots):
        slots = export.ExportSlots(EXPORTS_AT_ONCE)
        request.app.state.export_slots = slots
    return slots


def _export_day(at: str | None) -> date:
    """The day in the name of an export file: the day of `at` in UTC for a past time, else today. A time in year 1
    ahead of UTC (`0001-01-01T00:00+01:00`) lies before the first day a date can hold: that first day."""
    now = datetime.now(UTC)
    then = query_format.at_time(at) if at is not None else now
    if then >= now:
        return now.date()
    try:
        return then.astimezone(UTC).date()
    except OverflowError:
        return date.min


@router.post(
    "/exports/cis",
    operation_id="export_cis",
    responses=_EXPORT_RESPONSES,
    response_class=StreamingResponse,
    openapi_extra=dict(LOGGED_READ_POST),
)
async def export_cis(
    body: QueryOnly,
    request: Request,
    file_format: Annotated[
        Literal["csv", "xlsx"], Query(alias="format", description="csv (default) or xlsx (Excel)")
    ] = "csv",
    separator: Annotated[
        Literal["comma", "semicolon"],
        Query(
            description="CSV only: comma (default) or semicolon (Excel in French); with semicolon, numbers use a "
            "decimal comma"
        ),
    ] = "comma",
    headers: Annotated[
        Literal["codes", "labels"],
        Query(
            description="codes (default): the column names of the CSV import, so a file can be imported again; "
            "labels: the labels people read"
        ),
    ] = "codes",
    raw: Annotated[
        bool,
        Query(
            description="CSV only: true leaves cells that start with =, +, - or @ as they are (for scripts); by "
            "default they get a leading ' so a spreadsheet does not run them as formulas"
        ),
    ] = False,
) -> StreamingResponse:
    """The items that match a query, with its columns and its sort order, as a CSV or an Excel file, among the items
    you may read (ADR 0054). The same statement as `POST /search/cis`, without paging; at most 100,000 items. Columns
    `organization` (a path from the first organization you see), `product_model` and `os_model`
    (`manufacturer/model[/version]`) and `identifier:<kind>` (values joined by `; `) are written as the CSV import
    reads them. Every role that reads may export; the log of API calls keeps who exported and when (not the content).
    At most 2 exports run at once in one API process. With `at` in the query, the items as they were at that time
    (ADR 0057); the file name then carries that date."""
    options = export_options(file_format, separator, headers, raw)
    params = {"query": _query_param(body.query), "max": EXPORT_MAX_ROWS}
    name = export.file_name(body.query.class_, file_format, _export_day(body.query.at))
    return await export_file(request, "export cis", store.SEARCH_ROWS, params, options, name)


def export_options(
    file_format: Literal["csv", "xlsx"],
    separator: Literal["comma", "semicolon"],
    headers: Literal["codes", "labels"],
    raw: bool,
) -> export.Options:
    """The options of an export file, from the query parameters of an export endpoint."""
    return export.Options(file_format, separator == "semicolon", headers == "labels", raw)


async def export_file(
    request: Request,
    operation: str,
    sql: str,
    params: Mapping[str, object],
    options: export.Options,
    name: str,
) -> StreamingResponse:
    """Stream the rows of one statement as a file (ADR 0054): `sql` gives the header of `cmdb.search_rows` first, then
    one JSON array of texts per item. A statement that gives no row at all is 404 (a saved search the caller may not
    open). At most EXPORTS_AT_ONCE exports run at once in this process; the time limit of an export applies. `name`
    is the file name, made only of safe characters by the caller."""
    keep_in_api_log(request)  # every export is in the log of API calls, a GET too: who exported what, and when
    limit = store.TimeLimit(request.app.state.settings.export_timeout_ms, _EXPORT_TOO_SLOW)
    slots = _export_slots(request)
    if not slots.take():
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"{EXPORTS_AT_ONCE} exports run already: try again in a moment",
            headers={"Retry-After": "10"},
        )
    # The transaction stays open while the file is written: it ends with the last row, or when the reader goes away.
    stack = AsyncExitStack()
    try:
        s = await stack.enter_async_context(store.session(request, time_limit=limit))
        rows = s.stream(operation, sql, params)
        stack.push_async_callback(rows.aclose)
        first = await anext(rows, None)  # the whole statement runs here: a bad query, too many items or too slow
        if not first:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
        columns = export.ExportHeader.model_validate(first[0]).columns
    except BaseException as exc:
        slots.give()
        await stack.__aexit__(type(exc), exc, exc.__traceback__)  # rolls back; a database error becomes its answer
        raise
    rest = first[1:]
    finished = False

    async def finish(exc: BaseException | None) -> None:
        """End the transaction (commit after the last row, else roll back) and give the slot back, once."""
        nonlocal finished
        if finished:
            return
        finished = True
        try:
            if exc is None:
                await stack.aclose()
            else:
                await stack.__aexit__(type(exc), exc, exc.__traceback__)
        finally:
            slots.give()

    async def blocks() -> AsyncIterator[list[object]]:
        if rest:
            yield rest
        async for block in rows:
            yield block

    async def body_chunks() -> AsyncIterator[bytes]:
        try:
            async for chunk in export.write(columns, blocks(), options):
                yield chunk
        except BaseException as exc:
            # The response has started: the error stops the file, so the reader sees a broken download.
            await finish(exc)
            raise
        await finish(None)

    return export.FileResponse(
        body_chunks(),
        lambda: finish(export.ReaderGone()),
        media_type=export.XLSX_TYPE if options.file_format == "xlsx" else export.CSV_TYPE,
        seconds=EXPORT_SEND_SECONDS,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# --- Delete preview and bulk delete (migration 0068, ADR 0060) -------------------------------------------------------

BULK_MAX = 2_000
"""The most items one bulk call changes."""


class DeleteClassCount(BaseModel):
    class_: str = Field(alias="class")
    label: str
    count: int

    model_config = ConfigDict(populate_by_name=True)


class DeleteRefusal(BaseModel):
    """An item of the set that you may not delete: the whole call would be refused."""

    id: uuid.UUID
    name: str
    class_: str = Field(alias="class")
    reason: str = Field(description="No right to delete items of its class, or no write access to its organization")

    model_config = ConfigDict(populate_by_name=True)


class DeleteRelationshipGroup(BaseModel):
    rel_type: str
    direction: Literal["outgoing", "incoming"] = Field(description="Seen from the item of the set")
    label: str = Field(description="The words of the relationship type in that direction (`runs on`, `hosts`)")
    count: int
    items: list[CIRef] = Field(description="The first 10 items at the other end, by name")


class DeleteRelationships(BaseModel):
    total: int = Field(description="The relationships you may read that are deleted with the items")
    within: int = Field(description="Of them, those between two items of the set")
    groups: list[DeleteRelationshipGroup] = Field(description="The others, by type and direction, the largest first")


class DeleteImpact(BaseModel):
    items: int = Field(description="Items you may read whose service depends on the items of the set")
    hidden: int = Field(description="Other items that depend on them, of organizations you may not read")
    highest_criticality: Criticality | None = Field(description="The highest business criticality of those you read")


class DeleteEffect(BaseModel):
    code: str = Field(description="contacts, identifiers, software_lists, open_vulnerabilities, record_links...")
    label: str
    count: int


class DeletePreview(BaseModel):
    """What deleting a set of items will do. Nothing is written."""

    count: int = Field(description="The items that would be deleted: live items you may read")
    token: str = Field(description="Names this set of items: send it back with `apply` to delete this very set")
    missing_count: int = Field(description="Ids asked that are not live items you may read (deleted, unknown)")
    missing: list[uuid.UUID] = Field(description="The first 50 of them")
    classes: list[DeleteClassCount]
    items: list[CIRef] = Field(description="The first 50 items, by name")
    refused_count: int = Field(description="Items you may not delete: while there is one, the delete is refused")
    refused: list[DeleteRefusal] = Field(description="The first 50 of them, by name, with the reason")
    relationships: DeleteRelationships
    impact: DeleteImpact
    effects: list[DeleteEffect] = Field(description="What else goes away with the items, a count per kind")
    read_isolated: bool = Field(
        description="True when you read only some organizations: relationships to items you may not read are "
        "deleted too, and not counted"
    )


class BulkDeleteRequest(BaseModel):
    """The items to delete: a list of ids, or every result of a query. With `apply`, the count (and the token) of the
    preview."""

    model_config = ConfigDict(extra="forbid")
    ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=BULK_MAX)
    query: query_format.SearchQuery | None = Field(
        default=None, description=f"Every live result of this query (without `at`), {BULK_MAX:,} at most"
    )
    expected_count: int | None = Field(
        default=None, ge=0, le=BULK_MAX, description="With `apply`: the `count` of the preview (required)"
    )
    expected_token: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{32}$", description="With `apply`: the `token` of the preview (optional)"
    )

    @model_validator(mode="after")
    def one_way(self) -> BulkDeleteRequest:
        if (self.ids is None) == (self.query is None):
            raise ValueError("name the items: `ids` or `query`, not both")
        return self


class BulkDeleted(BaseModel):
    deleted: int = Field(description="The items deleted, in one change set")
    change_set_id: int = Field(description="The change set: its reason is in the history of every item")


_BULK_ERRORS: dict[int | str, dict[str, object]] = {
    403: {
        "description": "With `apply`: you may not delete one of the items (the preview names them); nothing is deleted"
    },
    409: {"description": "With `apply`: the set changed since the preview (another count or token): preview again"},
    422: {
        "description": "Not one of `ids` or `query`, a query that is not valid or finds more than "
        f"{BULK_MAX:,} items, or (with `apply`) no reason or no `expected_count`"
    },
    503: {"description": "The preview takes too long: add a class or a condition"},
}


@router.get("/cis/{ci_id}/delete-preview", operation_id="delete_preview", responses={404: _ERRORS[404]})
async def delete_preview(ci_id: uuid.UUID, request: Request) -> DeletePreview:
    """What deleting this item will do: its relationships deleted with it, the items whose service depends on it,
    what else goes away with it (contacts, identifiers, software lists, open vulnerabilities, linked records), and
    whether you may delete it. Nothing is written. A deleted item can be restored from "Deleted items"."""
    async with store.session(request, time_limit=_search_limit(request)) as s:
        row = await s.fetch("delete preview", store.DELETE_PREVIEW, {"id": ci_id})
    return DeletePreview.model_validate(_or_404(row, "CI"))


@router.post("/bulk/cis/delete", operation_id="bulk_delete_cis", responses=_BULK_ERRORS)
async def bulk_delete_cis(
    body: BulkDeleteRequest,
    request: Request,
    apply: Annotated[bool, Query(description="Delete the items. Without it, only say what would happen")] = False,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> DeletePreview | BulkDeleted:
    """Delete many items at once (soft delete: each can be restored from "Deleted items").

    Without `apply`: the preview, as `GET /cis/{ci_id}/delete-preview` for the whole set, with the items you may not
    delete. Nothing is written. With `apply`: every item is deleted in one change set, with the reason
    (`X-Change-Reason`, required), or none: one item you may not delete refuses the whole call (403). Send the `count`
    of the preview as `expected_count` (and its `token` as `expected_token`): when the set changed in the meantime,
    nothing is deleted (409). Every call is kept in the log of API calls."""
    params: dict[str, object] = {
        "ids": None if body.ids is None else list(body.ids),
        "query": None if body.query is None else _query_param(body.query),
    }
    if not apply:
        async with store.session(request, time_limit=_search_limit(request)) as s:
            row = await s.fetch("bulk delete preview", store.BULK_DELETE_PREVIEW, params)
        return DeletePreview.model_validate(row)
    change = _change(request, x_actor, x_reason, x_ticket, x_origin)
    if not change.reason:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a bulk delete needs a reason (X-Change-Reason)")
    if body.expected_count is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "send the count of the preview (expected_count)")
    params |= {"expected_count": body.expected_count, "expected_token": body.expected_token}
    async with store.session(request, change) as s:
        row = await s.fetch("bulk delete", store.BULK_DELETE, params)
    if isinstance(row, dict) and row.get("conflict") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the items changed since the preview: preview again")
    return BulkDeleted.model_validate(row)


# --- Bulk modify (migration 0069, ADR 0060) --------------------------------------------------------------------------


class BulkChanges(BaseModel):
    """The fields to change on every item. A key given is a change; a key left out does not change."""

    model_config = ConfigDict(extra="forbid")
    lifecycle: str | None = Field(default=None, description="The new lifecycle state; the rules of the class apply")
    organization_id: uuid.UUID | None = Field(default=None, description="Move the items to this active organization")
    criticality: Criticality | None = Field(default=None, description="The business criticality; null removes it")
    product_model_id: uuid.UUID | None = Field(default=None, description="The product model; null removes it")
    os_model_id: uuid.UUID | None = Field(default=None, description="The operating system model; null removes it")
    attrs: dict[str, JsonValue] | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="A merge patch of attributes: a key set to null empties the attribute. An item whose class does "
        "not define an attribute set here is refused",
    )

    @model_validator(mode="after")
    def some_change(self) -> BulkChanges:
        if not self.model_fields_set:
            raise ValueError("choose at least one field to change")
        for name in ("lifecycle", "organization_id", "attrs"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"`{name}` cannot be null")
        return self

    def document(self) -> dict[str, object]:
        """Only the keys given, as the database takes them (ids as text)."""
        out: dict[str, object] = {}
        for name in self.model_fields_set:
            value = getattr(self, name)
            out[name] = str(value) if isinstance(value, uuid.UUID) else value
        return out


class BulkUpdateRequest(BulkDeleteRequest):
    """The items to change (a list of ids, or every result of a query) and the change. With `apply`, the count (and
    the token) of the preview."""

    changes: BulkChanges


class BulkFieldCount(BaseModel):
    field: str = Field(
        description="`lifecycle`, `organization`, `criticality`, `product_model`, `os_model`, or `attr:<code>`"
    )
    label: str
    count: int = Field(description="The items whose value of this field changes")


class BulkValueChange(BaseModel):
    field: str
    label: str
    from_: str | None = Field(alias="from", description="The value now, as people read it; null: empty")
    to: str | None = Field(description="The new value; null: empty")

    model_config = ConfigDict(populate_by_name=True)


class BulkItemChange(BaseModel):
    id: uuid.UUID
    name: str
    class_: str = Field(alias="class")
    changes: list[BulkValueChange]

    model_config = ConfigDict(populate_by_name=True)


class BulkRefusal(BaseModel):
    """An item of the set that you may not change so: the whole call would be refused."""

    id: uuid.UUID
    name: str
    class_: str = Field(alias="class")
    reason: str = Field(description="Every reason, separated by `; `")

    model_config = ConfigDict(populate_by_name=True)


class BulkLocks(BaseModel):
    items: int = Field(
        description="Items that get the lock: a change by hand wins over the sources, so the next sync no longer "
        "changes these fields (ADR 0030)"
    )
    sourced: int = Field(description="Of them, the items where a source gives one of these fields today")


class UpdatePreview(BaseModel):
    """What changing a set of items will do. Nothing is written."""

    count: int = Field(description="The items of the set: live items you may read")
    token: str = Field(description="Names this set of items: send it back with `apply` to change this very set")
    missing_count: int = Field(description="Ids asked that are not live items you may read (deleted, unknown)")
    missing: list[uuid.UUID] = Field(description="The first 50 of them")
    classes: list[DeleteClassCount]
    changed_count: int = Field(description="The items whose values change")
    unchanged_count: int = Field(description="The items that have these values already: they are not written")
    fields: list[BulkFieldCount] = Field(description="The fields that change, with the number of items")
    items: list[BulkItemChange] = Field(description="The first 50 items that change, by name, from what to what")
    refused_count: int = Field(description="Items you may not change so: while there is one, the change is refused")
    refused: list[BulkRefusal] = Field(description="The first 50 of them, by name, with the reasons")
    locks: BulkLocks


class BulkUpdated(BaseModel):
    updated: int = Field(description="The items changed, in one change set")
    unchanged: int = Field(description="The items that had these values already")
    change_set_id: int = Field(description="The change set: its reason is in the history of every item")


_BULK_UPDATE_ERRORS: dict[int | str, dict[str, object]] = {
    403: {
        "description": "With `apply`: you may not change one of the items (the preview names them); nothing is changed"
    },
    409: {
        "description": "With `apply`: the set changed since the preview (another count or token): preview again. Or: "
        + _DUPLICATE
    },
    422: {
        "description": "Not one of `ids` or `query`, a query that is not valid or finds more than "
        f"{BULK_MAX:,} items, a value no item can take, or (with `apply`) no reason, no `expected_count`, or an item "
        "that cannot take a value (the preview names them)"
    },
    503: {"description": "The preview takes too long: add a class or a condition"},
}


@router.post("/bulk/cis/update", operation_id="bulk_update_cis", responses=_BULK_UPDATE_ERRORS)
async def bulk_update_cis(
    body: BulkUpdateRequest,
    request: Request,
    apply: Annotated[bool, Query(description="Change the items. Without it, only say what would happen")] = False,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> UpdatePreview | BulkUpdated:
    """Change the lifecycle, organization, business criticality, product models or attributes of many items at once.

    Without `apply`: which items change, from what to what, which would be refused and why (no right, outside your
    write scope, a lifecycle change the rules do not allow, a field managed by a source...), and how many items get
    the lock against the sources (a change by hand wins over them, ADR 0030). Nothing is written. With `apply`: every
    item is changed in one change set, with the reason (`X-Change-Reason`, required), or none: one item you may not
    change refuses the whole call. Send the `count` of the preview as `expected_count` (and its `token` as
    `expected_token`): when the set changed in the meantime, nothing is changed (409). Every call is kept in the log
    of API calls."""
    changes = body.changes.document()
    if not query_format.texts_ok(changes):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a text holds a NUL or a broken Unicode character")
    params: dict[str, object] = {
        "ids": None if body.ids is None else list(body.ids),
        "query": None if body.query is None else _query_param(body.query),
        "changes": store.json_param(changes),
    }
    if not apply:
        async with store.session(request, time_limit=_search_limit(request)) as s:
            row = await s.fetch("bulk update preview", store.BULK_UPDATE_PREVIEW, params)
        return UpdatePreview.model_validate(row)
    change = _change(request, x_actor, x_reason, x_ticket, x_origin)
    if not change.reason:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a bulk change needs a reason (X-Change-Reason)")
    if body.expected_count is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "send the count of the preview (expected_count)")
    params |= {"expected_count": body.expected_count, "expected_token": body.expected_token}
    async with store.session(request, change) as s:
        row = await s.fetch("bulk update", store.BULK_UPDATE, params)
    if isinstance(row, dict) and row.get("conflict") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the items changed since the preview: preview again")
    return BulkUpdated.model_validate(row)


# --- Templates of items (migration 0071, ADR 0063) -------------------------------------------------------------------

TemplateCode = Annotated[
    str,
    Path(max_length=80, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", description="The code of the template, e.g. `linux-vm`"),
]
_TEMPLATE_TEXT = r"^[^\x00-\x1f\x7f]*$"


class TemplateValues(BaseModel):
    """The values a new item starts with. Each one is optional; required attributes may be missing (the form asks for
    them)."""

    model_config = ConfigDict(extra="forbid")
    lifecycle: str | None = Field(default=None, max_length=50, description="A lifecycle state code")
    criticality: Criticality | None = Field(default=None, description="Business criticality (ADR 0018)")
    product_model_id: uuid.UUID | None = Field(default=None, description="A product model of a kind the class takes")
    os_model_id: uuid.UUID | None = Field(default=None, description="The product model of the operating system")
    attrs: dict[str, JsonValue] = Field(
        default_factory=dict, max_length=500, description="Attributes the class defines, with their types"
    )

    def document(self) -> dict[str, object]:
        """The values as stored: without the ones not set, and without attributes set to null."""
        out: dict[str, object] = {k: str(v) for k, v in self.model_dump(exclude={"attrs"}, exclude_none=True).items()}
        attrs = {k: v for k, v in self.attrs.items() if v is not None}
        if attrs:
            out["attrs"] = attrs
        return out


def _template_texts(value: str | None) -> str | None:
    if value is not None and not query_format.texts_ok(value):
        raise ValueError("a text holds a NUL character or a broken Unicode character")
    return value


class TemplateIn(BaseModel):
    """A template to save: its name, the class, the organization it belongs to, and the values."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200, pattern=_TEMPLATE_TEXT)
    description: str | None = Field(default=None, max_length=2000)
    class_: str = Field(alias="class", min_length=1, max_length=50, description="Code of a concrete class")
    organization_id: uuid.UUID | None = Field(
        default=None,
        description="The organization it belongs to: its readers use it, its writers manage it. Null: for every "
        "organization (administrators only)",
    )
    values: TemplateValues = Field(default_factory=TemplateValues)

    _check_texts = field_validator("name", "description")(_template_texts)

    @model_validator(mode="after")
    def named(self) -> TemplateIn:
        if not self.name.strip():
            raise ValueError("the name is blank")
        return self


class TemplatePatch(BaseModel):
    """The fields to change; the others stay. `values` replaces the values as a whole. `organization_id` sent as null
    makes it a template for every organization. `row_version` refuses the change when the template changed since."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200, pattern=_TEMPLATE_TEXT)
    description: str | None = Field(default=None, max_length=2000)
    organization_id: uuid.UUID | None = None
    values: TemplateValues | None = None
    row_version: int | None = Field(default=None, ge=1)

    _check_texts = field_validator("name", "description")(_template_texts)

    @model_validator(mode="after")
    def consistent(self) -> TemplatePatch:
        for name in ("name", "values"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        if self.name is not None and not self.name.strip():
            raise ValueError("the name is blank")
        return self

    def changes(self) -> dict[str, object]:
        out: dict[str, object] = {}
        for name in ("name", "description", "organization_id"):
            if name in self.model_fields_set:
                value = getattr(self, name)
                out[name] = None if value is None else str(value).strip() if name == "name" else str(value)
        if self.values is not None:
            out["values"] = self.values.document()
        return out


class TemplateOrganization(BaseModel):
    id: uuid.UUID
    name: str | None = Field(description="Null when you may not read the organization")


class Template(BaseModel):
    """A template of items: the values a new item of its class starts with. Not an item."""

    code: str = Field(description="Its address: `/templates/{code}`. Never changes")
    name: str
    description: str | None
    class_: str = Field(alias="class", description="The class of the items made from it. Never changes")
    class_label: str
    organization: TemplateOrganization | None = Field(description="The organization it belongs to; null: for every one")
    values: TemplateValues
    product_model: ProductModelRef | None = Field(description="The product model of the values")
    os_model: ProductModelRef | None = Field(description="The operating system of the values")
    may_change: bool = Field(description="You may change and delete it")
    needs_fix: bool = Field(description="The values no longer fit the data model (an attribute or a model is gone)")
    problem: str | None = Field(description="What needs a fix, in words")
    row_version: int
    created_at: datetime
    updated_at: datetime
    updated_by: str

    model_config = ConfigDict(populate_by_name=True)


class TemplateList(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[Template]


_TEMPLATE_ERRORS: dict[int | str, dict[str, object]] = {
    403: {
        "description": "Only an administrator manages the templates for every organization; a template of an "
        "organization needs a role that may write, the right to create items of its class, and write access to it"
    },
    404: {"description": "No such template, or one of an organization you may not read"},
    422: {"description": "A name, a class, an organization or values that are not valid (the message says why)"},
}


def _template_found(row: object | None) -> object:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "template not found")
    return row


@router.get("/templates", operation_id="list_templates")
async def list_templates(
    request: Request,
    class_: Annotated[
        str | None, Query(alias="class", max_length=50, description="Only the templates of this class")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> TemplateList:
    """The templates you may use: those for every organization and those of the organizations you may read, by class
    and name. A template whose values no longer fit the data model is marked `needs_fix`."""
    params = {"class": class_, "limit": limit, "offset": offset}
    async with store.session(request) as s:
        row = await s.fetch("list templates", store.LIST_TEMPLATES, params)
    return TemplateList.model_validate(row)


@router.post(
    "/templates",
    operation_id="create_template",
    status_code=201,
    responses={k: v for k, v in _TEMPLATE_ERRORS.items() if k != 404},
)
async def create_template(
    body: TemplateIn,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Template:
    """Save a template. The server makes its code from the name (`linux-vm`, then `linux-vm-2`). The values must fit
    the data model of today; required attributes may be missing."""
    values = body.values.document()
    if not query_format.texts_ok(values):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a value holds a NUL character")
    params = {
        "name": body.name.strip(),
        "description": body.description,
        "class": body.class_,
        "organization": body.organization_id,
        "values": store.json_param(values),
    }
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("create template", store.CREATE_TEMPLATE, params)
    return Template.model_validate(row)


@router.get("/templates/{code}", operation_id="get_template", responses={404: _TEMPLATE_ERRORS[404]})
async def get_template(code: TemplateCode, request: Request) -> Template:
    """One template, to fill the form of a new item."""
    async with store.session(request) as s:
        row = await s.fetch("get template", store.GET_TEMPLATE, {"code": code})
    return Template.model_validate(_template_found(row))


@router.patch(
    "/templates/{code}",
    operation_id="update_template",
    responses={**_TEMPLATE_ERRORS, 409: {"description": "The template changed since `row_version`: read it again"}},
)
async def update_template(
    code: TemplateCode,
    body: TemplatePatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Template:
    """Change the name, the description, the organization or the values of a template. Its code and class stay."""
    changes = body.changes()
    if not query_format.texts_ok(changes):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a value holds a NUL character")
    params = {"code": code, "changes": store.json_param(changes), "row_version": body.row_version}
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        row = await s.fetch("update template", store.UPDATE_TEMPLATE, params)
    if isinstance(row, dict) and row.get("stale") is True:
        raise HTTPException(status.HTTP_409_CONFLICT, "the template changed since you read it: read it again")
    return Template.model_validate(_template_found(row))


@router.delete(
    "/templates/{code}",
    operation_id="delete_template",
    status_code=204,
    responses={k: v for k, v in _TEMPLATE_ERRORS.items() if k != 422},
)
async def delete_template(
    code: TemplateCode,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Response:
    """Delete a template. Its versions stay in the history; the items made from it do not change."""
    async with store.session(request, _change(request, x_actor, x_reason, x_ticket, x_origin)) as s:
        _template_found(await s.fetch("delete template", store.DELETE_TEMPLATE, {"code": code}))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- For other modules: the transaction and change set of a request (docs/data-access.md rule 11) --------------------

Change = store.Change
"""Who changes what and why: the change set of every version a request writes, in any module."""

session = store.session
"""A transaction on a pooled connection, opened with its change set; database errors become HTTP answers."""

json_param = store.json_param

json_array_param = store.json_array_param
"""A JSON array of objects as a query parameter (the widgets of a dashboard)."""

SearchQuery = query_format.SearchQuery
"""A query of the filter engine (ADR 0052): the shape checked here, the rest by the database."""

Condition = query_format.Condition
"""A condition of the filter engine (a field test, a group, a link test or a contact test): the `where` of a query."""

texts_ok = query_format.texts_ok
"""False when a text of a JSON value holds a NUL or a broken Unicode character (PostgreSQL cannot hold them)."""

TimeLimit = store.TimeLimit
"""A time limit for the statements of a session that writes nothing, and the answer (503) past it."""

EXPORT_RESPONSES = _EXPORT_RESPONSES
"""The answers of an export endpoint, for its OpenAPI description."""


def search_time_limit(request: Request) -> store.TimeLimit:
    """The time limit of a search (10 seconds by default): a session that runs the engine for a page uses it."""
    return _search_limit(request)


def change_of(
    request: Request, actor: str | None, reason: str | None, ticket: str | None, origin: str | None
) -> store.Change:
    """The change set of a write from its headers (`Actor`, `Reason`, `Ticket`, `Origin`), as for CIs: signed in,
    the actor is the token's user and the roles go to the database."""
    return _change(request, actor, reason, ticket, origin)


# --- For other modules: reading a CSV file (the mapped import of the recon module, ADR 0033) -------------------------

CsvError = csv_rows.CsvError
"""The file cannot be read as a whole: the message says why, in words."""

CsvTable = csv_rows.Table
"""The header (lower case, trimmed) and the non-blank rows of a CSV file, each with its line number."""

CSV_MAX_BYTES = csv_rows.MAX_BYTES
CSV_MAX_ROWS = csv_rows.MAX_ROWS


def read_csv(raw: bytes) -> csv_rows.Table:
    """Read an uploaded CSV file as the CSV import does: UTF-8, comma, semicolon or tab, at most CSV_MAX_ROWS rows.
    Raises CsvError."""
    return csv_rows.read(csv_rows.decode(raw))
