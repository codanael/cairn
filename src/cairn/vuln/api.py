"""Public interface of the vuln module: the software lists of items and the SBOM upload (step 2, ADR 0038), and the
vulnerability feeds (step 3, ADR 0039: `GET /feeds`, `GET /feeds/imports`, `PATCH /feeds/{code}`), and the
vulnerabilities of an item (step 4, ADR 0042: `GET /cis/{ci_id}/vulnerabilities`), and the CVE page (step 5, ADR
0043: `GET /vulnerabilities` ranked by business impact, `GET /vulnerabilities/detail`, `GET /vulnerabilities/exposed`;
the id of a vulnerability is a query parameter), and the decisions on a vulnerability and the exposure over time (step
7, ADR 0045: `POST /vulnerabilities/decisions`, `POST /vulnerabilities/decisions/revoke`,
`GET /vulnerabilities/decisions`, `GET /vulnerabilities/trend`), and the fixed versions and patches (step 9, ADR 0047:
`GET /cis/{ci_id}/fixes`, `GET /patches`, `GET /patches/items`), and the licences of SBOM components (step 10, ADR
0048: on the components of an item and on the packages, `GET /software?licence=`, `GET /software/licences`).

An SBOM (CycloneDX JSON, 1.4 to 1.7) uploaded on an item is a run of the source `sbom-upload`: the database keeps the
document as the payload of one record and loads its components as the software list of the item. Push and connector
sources send records of the types `sbom` and `packages` (docs/connectors.md); the engine loads them the same way. Reads
follow the read scope: a package is listed only when the caller sees it on an item, and every count is a count of
items the caller reads. Documents are data of the caller: they never go into logs, spans or error messages.
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, status
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from cairn.auth.api import identity
from cairn.cmdb.api import Actor, Criticality, OrganizationScope, Origin, Reason, Ticket, change_of, session
from cairn.vuln import sbom, store

__all__ = ["router"]

router = APIRouter(tags=["software"])

_UNPROCESSABLE = status.HTTP_422_UNPROCESSABLE_CONTENT  # the parameter `status` of a route hides the module
_NO_ITEM = "No such item, or one outside the organizations you may read"
_NO_PACKAGE = "No such package on the items you may read"
_UPLOAD_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "You may not update this item (class right `update` and write access to its organization)"},
    404: {"description": _NO_ITEM},
    413: {"description": f"The file is larger than {sbom.MAX_BYTES // (1024 * 1024)} MiB"},
    422: {
        "description": "The file is not a CycloneDX SBOM in JSON (1.4 to 1.7), it has too many components, or the item"
        " is deleted"
    },
}
_SBOM_BODY: dict[str, object] = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": {"type": "object", "additionalProperties": True}}},
        "description": (
            f"A CycloneDX SBOM, JSON, versions 1.4 to 1.7, at most {sbom.MAX_BYTES // (1024 * 1024)} MiB and"
            f" {sbom.MAX_COMPONENTS:,} components"
        ),
    }
}

Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]
Search = Annotated[str | None, Query(min_length=1, max_length=200, description="A part of the package URL or name")]
Purl = Annotated[
    str,
    Query(
        min_length=5,
        max_length=4000,
        description="A package URL, e.g. `pkg:maven/org.apache.logging.log4j/log4j-core`; its version, qualifiers"
        " and subpath do not name another package",
    ),
]


class SoftwareList(BaseModel):
    """What one source says is inside or on one subject (an SBOM, a package list)."""

    id: int
    kind: Literal["sbom", "packages"]
    source: str = Field(description="The code of the source, e.g. `sbom-upload`")
    source_label: str
    run_id: int = Field(description="The run that delivered it (`GET /sync-runs?run_id=`)")
    subject_ci_id: uuid.UUID | None = Field(description="The item the list is about, when it is about an item")
    subject_hash_kind: Literal["image_digest", "file_sha256"] | None = Field(
        description="When the list is about an artifact: the kind of its hash"
    )
    subject_hash: str | None
    subject_name: str | None = Field(description="The main component of the SBOM")
    subject_version: str | None
    format: Literal["CycloneDX"] | None
    spec_version: str | None
    serial: str | None = Field(description="The serial number of the SBOM")
    item_count: int = Field(description="Components (or package URLs) given")
    identified_count: int = Field(description="Of them, with a package URL that can be read")
    unidentified_count: int = Field(description="Of them, without one: listed, never matched")
    external_count: int = Field(
        default=0,
        description="Components of the file left out because they are external (CycloneDX 1.7): not part of the"
        " software, so not checked. Not in item_count",
    )
    received_at: datetime
    received_by: str


class UploadedList(SoftwareList):
    changed: bool = Field(description="False when the item already had this same file: nothing changed")


class SoftwareItem(BaseModel):
    list_id: int
    identified: bool = Field(description="The component has a package URL that can be read")
    purl: str | None = Field(description="The package URL without version (the identity of the package)")
    ecosystem: str | None
    namespace: str | None
    name: str | None
    version: str | None
    direct: bool | None = Field(
        description="The main component depends on it directly; null when the SBOM does not say"
    )
    scope: Literal["required", "optional", "excluded"] | None
    location: str | None = Field(description="Where it is, when the source says")
    licences: list[str] | None = Field(
        description="What the SBOM says of its licences: SPDX ids, SPDX expressions or licence names, as given; null"
        " when it says nothing"
    )


class CiSoftware(BaseModel):
    """The software of one item: the lists that reach it, and a page of their components."""

    ci_id: uuid.UUID
    lists: list[SoftwareList]
    total: int
    limit: int
    offset: int
    items: list[SoftwareItem]


class Package(BaseModel):
    purl: str = Field(description="The package URL without version: the identity of the package")
    ecosystem: str
    namespace: str
    name: str
    distro: str
    scheme: Literal["semver", "maven", "pep440", "rpm", "generic"] = Field(description="How its versions compare")


class PackageCount(Package):
    versions: int = Field(description="Versions on items you may read")
    items: int = Field(description="Items you may read that have it")
    licences: list[str] = Field(description="The licences the lists you may read name for it (at most 50)")


class PackagePage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[PackageCount]


class VersionCount(BaseModel):
    version: str
    to_check: bool = Field(description="The version cannot be read in the scheme of the package: it is never safe")
    items: int
    licences: list[str] = Field(description="The licences the lists you may read name for this version (at most 50)")


class PackageVersions(BaseModel):
    package: Package
    items: int = Field(description="Items you may read that have the package")
    no_version_items: int = Field(description="Of them, items where the source gives no version")
    licences: list[str] = Field(description="The licences the lists you may read name for the package (at most 50)")
    versions: list[VersionCount] = Field(description="In the order of the scheme; versions to check last")


class LicenceCount(BaseModel):
    licence: str = Field(description="An SPDX id, an SPDX expression or a licence name, as the SBOMs give it")
    packages: int = Field(description="Packages you see with a component of this licence")
    items: int = Field(description="Items you may read that have such a component")


class LicencePage(BaseModel):
    total: int
    items: list[LicenceCount] = Field(description="Most packages first, at most 500")


class InstallItem(BaseModel):
    id: uuid.UUID
    name: str
    class_code: str
    class_label: str
    organization_id: uuid.UUID
    organization_name: str | None
    criticality: Criticality | None


class Install(BaseModel):
    ci: InstallItem
    version: str | None
    to_check: bool = Field(description="The version cannot be compared with `below`: check it, it is not safe")
    list_id: int
    direct: bool | None
    source: str
    source_label: str


class InstallPage(BaseModel):
    package: Package
    below: str | None
    version: str | None = Field(description="Without `below`: the version of the package URL, if it gives one")
    total: int
    limit: int
    offset: int
    items: list[Install]


def _or_404(row: object | None, what: str) -> object:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, what)
    return row


async def _read_file(request: Request) -> dict[str, object]:
    """The body, read with a byte counter (413 as soon as it is over the limit, also for a chunked body), then checked
    as a CycloneDX SBOM (422 with a plain message)."""
    too_large = f"the file is larger than {sbom.MAX_BYTES // (1024 * 1024)} MiB"
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > sbom.MAX_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, too_large)
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > sbom.MAX_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, too_large)
    try:
        return sbom.read_sbom(bytes(raw))
    except sbom.SbomError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None


@router.post("/cis/{ci_id}/sbom", operation_id="upload_sbom", openapi_extra=_SBOM_BODY, responses=_UPLOAD_ERRORS)
async def upload_sbom(
    ci_id: uuid.UUID,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> UploadedList:
    """Upload an SBOM of the item (CycloneDX JSON, 1.4 to 1.7). It replaces the list this upload gave the item before;
    the same file again changes nothing. Components without a package URL are kept and counted as not identified. You
    need the right to update the item and write access to its organization."""
    change = change_of(request, x_actor, x_reason, x_ticket, x_origin)
    doc = await _read_file(request)
    async with session(request, change) as s:
        row = await s.fetch("upload sbom", store.UPLOAD_SBOM, {"ci": ci_id, "doc": Jsonb(doc)})
    return UploadedList.model_validate(_or_404(row, "configuration item not found"))


@router.get("/cis/{ci_id}/software", operation_id="ci_software", responses={404: {"description": _NO_ITEM}})
async def ci_software(
    ci_id: uuid.UUID, request: Request, q: Search = None, limit: Limit = 100, offset: Offset = 0
) -> CiSoftware:
    """The software of the item: the lists that reach it (its own SBOMs and package lists, and those of an image or a
    file it holds), and a page of their components, identified first."""
    async with session(request) as s:
        row = await s.fetch("item software", store.CI_SOFTWARE, {"ci": ci_id, "q": q, "limit": limit, "offset": offset})
    return CiSoftware.model_validate(_or_404(row, "configuration item not found"))


@router.get("/software", operation_id="list_software")
async def list_software(
    request: Request,
    q: Search = None,
    ecosystem: Annotated[
        str | None, Query(pattern=r"^[a-z][a-z0-9.+-]{0,49}$", description="One package type, e.g. `maven`")
    ] = None,
    licence: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=200,
            description="Only the packages with a component of this licence (an SPDX id such as `MIT` also finds"
            " it inside an expression; case does not count)",
        ),
    ] = None,
    limit: Limit = 100,
    offset: Offset = 0,
) -> PackagePage:
    """The packages on the items you may read, with how many versions and items have them, and their licences."""
    params = {"q": q, "ecosystem": ecosystem, "licence": licence, "limit": limit, "offset": offset}
    async with session(request) as s:
        row = await s.fetch("list software", store.PACKAGES, params)
    return PackagePage.model_validate(row)


@router.get("/software/licences", operation_id="software_licences")
async def software_licences(request: Request) -> LicencePage:
    """The licences that the SBOMs on the items you may read name, with how many packages and items have each."""
    async with session(request) as s:
        row = await s.fetch("software licences", store.LICENCES, {})
    return LicencePage.model_validate(row)


@router.get("/software/versions", operation_id="software_versions", responses={404: {"description": _NO_PACKAGE}})
async def software_versions(request: Request, purl: Purl) -> PackageVersions:
    """The versions of a package on the items you may read, in the order of its scheme, with the items of each."""
    async with session(request) as s:
        row = await s.fetch("software versions", store.VERSIONS, {"purl": purl})
    return PackageVersions.model_validate(_or_404(row, "package not found"))


@router.get(
    "/software/installs",
    operation_id="software_installs",
    responses={404: {"description": _NO_PACKAGE}, 422: {"description": "`below` cannot be read as a version"}},
)
async def software_installs(
    request: Request,
    purl: Purl,
    below: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=256,
            description="Only the versions lower than this one (e.g. `2.15.0`); versions that cannot be compared are"
            " listed too, marked `to_check`",
        ),
    ] = None,
    limit: Limit = 100,
    offset: Offset = 0,
) -> InstallPage:
    """Where a package is: the items you may read that have it, with the version and the source. With `below`, only
    the versions lower than it; without it, only the version of the package URL when it gives one."""
    params = {"purl": purl, "below": below, "limit": limit, "offset": offset}
    async with session(request) as s:
        row = await s.fetch("software installs", store.INSTALLS, params)
    return InstallPage.model_validate(_or_404(row, "package not found"))


# --- Feeds (step 3, ADR 0039) ----------------------------------------------------------------------------------------

FeedKind = Literal["osv", "kev", "epss", "nvd", "redhat"]
FeedCode = Annotated[str, Path(max_length=50, pattern=r"^[a-z][a-z0-9-]{1,49}$")]


class FeedProblem(BaseModel):
    key: str | None = Field(description="The document: an advisory id, a CVE id, a file or a line")
    problem: str | None = Field(description="Why it could not be read, in words")


class FeedImport(BaseModel):
    """One import of a feed from the mirror."""

    id: int
    feed: str
    state: Literal["running", "done", "failed"]
    job_id: int | None = Field(description="The job that ran it (`GET /jobs`)")
    started_at: datetime
    finished_at: datetime | None
    data_date: datetime | None = Field(description="The date of the data, from the manifest of the mirror")
    files_listed: int = Field(description="Files the manifest of the feed lists")
    files_applied: int = Field(description="Of them, files this import applied (the others were applied before)")
    new: int = Field(description="Documents (advisories, KEV entries, EPSS scores) new to Cairn")
    changed: int
    unchanged: int = Field(description="Documents read again that had not changed: nothing written")
    withdrawn: int = Field(description="Advisories the feed withdrew, or CVEs that left the KEV list")
    failed: int = Field(description="Documents that could not be read: counted, the import went on")
    problems: list[FeedProblem] = Field(description="The first 50 documents that could not be read")
    error: str | None = Field(description="Why the import failed (the mirror or a file of it)")


class Feed(BaseModel):
    """A vulnerability feed, read from the mirror."""

    code: str
    label: str
    kind: FeedKind
    path: str = Field(description="The folder of the feed in the mirror")
    enabled: bool = Field(description="False: the feed is not imported")
    last_success_at: datetime | None = Field(description="The end of the last import that ended well")
    data_date: datetime | None = Field(description="The date of the data of that import")
    stale_since: datetime | None = Field(
        description="Set by the daily check when the feed is on and had no successful import for 48 hours"
    )
    documents: int = Field(description="Documents of the feed that Cairn holds (EPSS: scores)")
    updated_by: str | None = Field(description="Who last turned it on or off")
    updated_at: datetime
    last_import: FeedImport | None


class FeedPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(description="False: the feed is no longer imported")


def _as_list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise TypeError("expected a JSON array")
    return value


@router.get("/feeds", operation_id="list_feeds", tags=["feeds"])
async def list_feeds(request: Request) -> list[Feed]:
    """The vulnerability feeds: on or off, the date of their data, and their last import."""
    async with session(request) as s:
        row = await s.fetch("list feeds", store.FEEDS)
    return [Feed.model_validate(v) for v in _as_list(row)]


@router.get("/feeds/imports", operation_id="list_feed_imports", tags=["feeds"])
async def list_feed_imports(
    request: Request,
    feed: Annotated[
        str | None, Query(max_length=50, pattern=r"^[a-z][a-z0-9-]{1,49}$", description="Only the imports of this feed")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[FeedImport]:
    """The imports of the feeds, newest first, with their counts and the documents that could not be read."""
    async with session(request) as s:
        row = await s.fetch("list feed imports", store.FEED_IMPORTS, {"feed": feed, "limit": limit})
    return [FeedImport.model_validate(v) for v in _as_list(row)]


@router.patch(
    "/feeds/{code}",
    operation_id="update_feed",
    tags=["feeds"],
    responses={
        403: {"description": "Only an administrator turns a feed on or off"},
        404: {"description": "No such feed"},
    },
)
async def update_feed(
    code: FeedCode,
    body: FeedPatch,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> Feed:
    """Turn a feed on or off (administrators only). A feed that is off is not imported, and the daily check does not
    report it."""
    who = identity(request)
    if who.mode != "open" and "admin" not in who.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only an administrator can turn a feed on or off")
    change = change_of(request, x_actor, x_reason, x_ticket, x_origin)
    async with session(request, change) as s:
        row = await s.fetch("update feed", store.SET_FEED, {"code": code, "enabled": body.enabled})
    return Feed.model_validate(_or_404(row, "feed not found"))


# --- Vulnerabilities of an item (step 4, ADR 0042) --------------------------------------------------------------------

Severity = Literal["critical", "high", "medium", "low", "none"]


class VulnerabilityInfo(BaseModel):
    code: str = Field(description="The CVE id, or the id of an advisory that has no CVE")
    summary: str | None
    severity: Severity | None
    cvss_score: float | None = Field(
        description="The CVSS base score: computed from a 3.x vector, else the one NVD gives (4.0, 2.0); null for none"
    )
    cvss_vector: str | None
    published: datetime | None
    withdrawn: bool
    kev_added: date | None = Field(description="Added to the CISA list of known exploited vulnerabilities on this day")
    kev_due: date | None
    kev_ransomware: bool | None
    epss_score: float | None = Field(description="The probability of exploitation in the next 30 days (FIRST EPSS)")
    epss_percentile: float | None


class ExposureReason(BaseModel):
    """A version on a list of the item that a feed names."""

    purl: str
    version: str | None = Field(description="Null when the list gives the package with no version")
    result: Literal["affected", "to_check"]
    feed: str
    fixed_version: str | None = Field(description="The first fixed version, when the feed gives it")
    exact: bool = Field(description="False for a less exact match: by CPE (NVD), or in the scheme generic")
    list_id: int | None = Field(description="The software list; null when the package is an identifier of the item")
    source: str = Field(description="The source of the list, or `identifier` (a purl or cpe identifier of the item)")
    source_label: str


DecisionStatus = Literal["not_affected", "false_positive", "mitigated", "risk_accepted", "confirmed"]
Justification = Literal[
    "code_not_present",
    "code_not_reachable",
    "requires_configuration",
    "requires_dependency",
    "requires_environment",
    "protected_by_compiler",
    "protected_at_runtime",
    "protected_at_perimeter",
    "protected_by_mitigating_control",
]


class ExposureDecision(BaseModel):
    """The decision of a person that applies to an exposure now."""

    id: int
    status: DecisionStatus = Field(
        description="`not_affected`, `false_positive`: left out of the open lists; `mitigated`, `risk_accepted`: in"
        " the lists, lower, until `expires_at`; `confirmed`: the item is affected"
    )
    justification: Justification | None = Field(description="For `not_affected`: why (the CycloneDX VEX list)")
    note: str
    expires_at: datetime | None = Field(description="After it the decision no longer applies")
    decided_by: str
    decided_at: datetime


class ExposureItem(BaseModel):
    id: uuid.UUID
    name: str
    class_code: str
    class_label: str
    organization_id: uuid.UUID
    organization_name: str | None
    criticality: Criticality | None


class Exposure(BaseModel):
    """A period in which an item has a vulnerability."""

    id: int
    ci: ExposureItem
    depth: int = Field(description="0: the item itself; else how many steps of its dependencies away")
    vulnerability: VulnerabilityInfo
    opened_at: datetime
    closed_at: datetime | None
    close_reason: Literal["fixed", "removed", "item_gone", "feed", "list_gone"] | None
    to_check: bool = Field(description="The version cannot be compared with the feed: check it, it is not safe")
    exact: bool = Field(description="False when every reason is a less exact match")
    reasons: list[ExposureReason] = Field(description="While it is open: the versions that make it")
    decision: ExposureDecision | None = Field(
        default=None, description="The decision of a person that applies now; null for none"
    )
    may_decide: bool = Field(
        default=False,
        description="You may record or revoke a decision on this item (the right to update it and write access to"
        " its organization)",
    )


class FeedDate(BaseModel):
    code: str
    label: str
    data_date: datetime | None = Field(description="The date of the data of its last successful import")


class CiVulnerabilities(BaseModel):
    """The vulnerabilities of one item, and with `include=dependencies` of what it depends on."""

    ci_id: uuid.UUID
    dependencies: bool
    state: Literal["open", "closed", "all"]
    decision: Literal["open", "dismissed", "all"] = Field(
        default="open", description="Which exposures, by the decision that applies: the filter `decision`"
    )
    hidden_dependencies: int = Field(
        description="Items it depends on that belong to organizations you may not read: counted, never read"
    )
    open: int = Field(description="Open exposures in the answer (all pages)")
    to_check: int = Field(description="Of them, exposures to check")
    dismissed: int = Field(
        default=0,
        description="Open exposures decided not affected or false positive (in the answer only with `decision`"
        " `dismissed` or `all`)",
    )
    total: int
    limit: int
    offset: int
    feeds: list[FeedDate]
    items: list[Exposure]


DecisionFilter = Annotated[
    Literal["open", "dismissed", "all"],
    Query(
        description="`open`: without the exposures decided not affected or false positive; `dismissed`: only those;"
        " `all`: every one"
    ),
]


@router.get(
    "/cis/{ci_id}/vulnerabilities",
    operation_id="ci_vulnerabilities",
    tags=["vulnerabilities"],
    responses={404: {"description": _NO_ITEM}},
)
async def ci_vulnerabilities(
    ci_id: uuid.UUID,
    request: Request,
    include: Annotated[
        Literal["dependencies"] | None,
        Query(description="`dependencies`: also the vulnerabilities of the items this one depends on"),
    ] = None,
    state: Annotated[Literal["open", "closed", "all"], Query(description="Open or closed exposures, or all")] = "open",
    decision: DecisionFilter = "open",
    limit: Limit = 100,
    offset: Offset = 0,
) -> CiVulnerabilities:
    """The vulnerabilities of the item: its exposures, known exploited first, then by EPSS and CVSS score, each with
    the versions that make it and the first fixed version. With `include=dependencies`, also those of the items it
    depends on that you may read; the others are only counted. The exposures decided not affected or false positive
    are left out unless `decision` asks for them; an accepted risk or a mitigation comes after the others."""
    params = {"ci": ci_id, "dependencies": include == "dependencies", "state": state, "limit": limit,
              "offset": offset, "decision": decision}  # fmt: skip
    async with session(request) as s:
        row = await s.fetch("item vulnerabilities", store.CI_VULNERABILITIES, params)
    return CiVulnerabilities.model_validate(_or_404(row, "configuration item not found"))


# --- The CVE page: vulnerabilities ranked by business impact (step 5, ADR 0043) ---------------------------------------

_NO_VULNERABILITY = "No such vulnerability"


class FeedFreshness(BaseModel):
    code: str
    label: str
    last_success_at: datetime | None = Field(description="The end of its last successful import; null: never imported")


class UnknownVulnerability(BaseModel):
    """The 404 of the CVE page: the usual `detail`, and how fresh the data is, so a missing CVE can be read."""

    detail: str
    feeds: list[FeedFreshness] = Field(description="The feeds that are on")


CveId = Annotated[
    str,
    Query(
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$",
        description="The CVE id (`CVE-2021-44228`), or the id of an advisory (`GHSA-jfh8-c2jp-5v3q`)",
    ),
]
Organization = Annotated[
    uuid.UUID | None,
    Query(description="Only the exposed items of this organization (the organizations you may read only)"),
]
SubOrganizations = Annotated[
    bool, Query(description="With `organization`: also the items of its sub-organizations, at any depth")
]
ItemClass = Annotated[
    str | None,
    Query(alias="class", max_length=100, description="Only the exposed items of this class; its subclasses included"),
]
ExposureStatus = Annotated[
    Literal["all", "affected", "to_check", "exact"],
    Query(
        description="`affected`: only exposures whose version is in a range; `to_check`: only those to check; "
        "`exact`: only those that are not less exact (not only matches by CPE)"
    ),
]


class RankedVulnerability(BaseModel):
    """A vulnerability with open exposures, and what gives it its place in the ranking."""

    code: str
    summary: str | None
    severity: Severity | None
    cvss_score: float | None
    published: datetime | None
    withdrawn: bool
    kev_added: date | None = Field(description="Known exploited (CISA KEV) since this day; ranks first")
    kev_due: date | None
    kev_ransomware: bool | None
    epss_score: float | None
    epss_percentile: float | None
    items: int = Field(description="Exposed items you may read")
    to_check: int = Field(description="Of them, items whose version cannot be compared: to check")
    accepted: int = Field(
        default=0,
        description="Of them, items with an accepted risk or a mitigation; when it is every item, the vulnerability"
        " ranks after the others",
    )
    reach_criticality: Criticality | None = Field(
        description="The highest business criticality the exposed items reach (themselves and what their failure"
        " impacts), among the items you may read; null when none has a criticality"
    )
    service_criticality: Criticality | None = Field(
        description="The highest criticality among the business services they reach; null when none"
    )


class VulnerabilityPage(BaseModel):
    """The vulnerabilities of the items you may read, ranked: known exploited first, then the business criticality
    reached, the EPSS score, the CVSS score and the number of items."""

    total: int = Field(description="Vulnerabilities that match the filters")
    items_exposed: int = Field(description="Items you may read that have at least one of them")
    limit: int
    offset: int
    decision: Literal["open", "dismissed", "all"] = Field(
        default="open", description="Which exposures, by the decision that applies: the filter `decision`"
    )
    reach_computed_at: datetime | None = Field(
        description="When the reach of the exposed items was computed (the oldest); live items are counted anyway"
    )
    feeds: list[FeedDate]
    items: list[RankedVulnerability]


class FeedRange(BaseModel):
    introduced: str | None = Field(description="Null: from the first version")
    fixed: str | None
    last_affected: str | None


class FeedStatement(BaseModel):
    """What one feed says the vulnerability affects."""

    feed: str
    feed_label: str | None
    data_date: datetime | None = Field(description="The date of the data of the feed")
    doc_key: str = Field(description="The document of the feed (the advisory id)")
    ecosystem: str | None
    namespace: str
    name: str | None
    distro: str
    cpe_vendor: str | None
    cpe_product: str | None
    status: Literal["affected", "not_affected"]
    ranges: list[FeedRange]


class OrganizationCount(BaseModel):
    id: uuid.UUID
    name: str | None
    items: int


class ServiceAtRisk(BaseModel):
    id: uuid.UUID
    name: str
    criticality: Criticality | None
    depth: int = Field(description="Steps from the nearest exposed item; 0 when it is exposed itself")
    organization_id: uuid.UUID
    organization_name: str | None


class VulnerabilityLink(BaseModel):
    type: str | None = Field(description="What the link is, as the feed says: `ADVISORY`, `FIX`, `WEB`...")
    url: str


class VulnerabilityDetail(BaseModel):
    """One vulnerability, as the CVE page shows it."""

    code: str
    summary: str | None
    severity: Severity | None
    cvss_score: float | None
    cvss_vector: str | None
    published: datetime | None
    modified: datetime | None
    withdrawn: bool
    kev_added: date | None
    kev_due: date | None
    kev_ransomware: bool | None
    epss_score: float | None
    epss_percentile: float | None
    epss_as_of: date | None
    links: list[VulnerabilityLink] = Field(description="References of the advisory (20 at most)")
    aliases: list[str]
    statements: list[FeedStatement] = Field(description="What each feed says (at most 100 statements)")
    feeds: list[FeedDate]
    exposed_items: int = Field(
        description="Items you may read with an open exposure, without those decided not affected or false positive"
    )
    to_check: int
    accepted: int = Field(default=0, description="Of them, items with an accepted risk or a mitigation")
    dismissed: int = Field(
        default=0,
        description="Items decided not affected or false positive: not in the other counts, the criticality or the"
        " business services",
    )
    organizations: list[OrganizationCount] = Field(description="The organizations of the exposed items")
    reach_criticality: Criticality | None = Field(
        description="The highest criticality among the exposed items and the items their failure impacts, that you"
        " may read"
    )
    impacted: int = Field(description="Items you may read that the failure of the exposed items impacts")
    hidden: int = Field(
        description="Impacted items of organizations you may not read: counted, never named, not in the criticality"
    )
    services: list[ServiceAtRisk] = Field(description="Business services at risk, most critical first (200 at most)")
    services_total: int


class ExposedContact(BaseModel):
    name: str
    kind: Literal["person", "team", "organization"]
    role: str
    role_label: str


class ExposedItem(BaseModel):
    """An item with an open exposure to the vulnerability."""

    id: int
    ci: ExposureItem
    contact: ExposedContact | None = Field(description="The first contact of the item by role: its owner if it has one")
    opened_at: datetime
    to_check: bool
    exact: bool
    reasons: list[ExposureReason] = Field(description="The versions that make it, with the first fixed version")
    decision: ExposureDecision | None = Field(
        default=None, description="The decision of a person that applies now; null for none"
    )
    may_decide: bool = Field(default=False, description="You may record or revoke a decision on this item")
    reach_criticality: Criticality | None = Field(
        description="The highest criticality its failure reaches among the items you may read (the item included)"
    )
    service_criticality: Criticality | None


class ExposedPage(BaseModel):
    code: str
    total: int
    limit: int
    offset: int
    decision: Literal["open", "dismissed", "all"] = Field(
        default="open", description="Which exposures, by the decision that applies: the filter `decision`"
    )
    items: list[ExposedItem]


@router.get("/vulnerabilities", operation_id="list_vulnerabilities", tags=["vulnerabilities"])
async def list_vulnerabilities(
    request: Request,
    organization: Organization = None,
    include_sub_organizations: SubOrganizations = True,
    scope: OrganizationScope = None,
    severity: Annotated[Severity | None, Query(description="Only the vulnerabilities of this severity")] = None,
    kev: Annotated[bool, Query(description="Only the known exploited ones (CISA KEV)")] = False,
    criticality: Annotated[
        Criticality | None, Query(description="Only those that reach at least this business criticality")
    ] = None,
    class_: ItemClass = None,
    status: ExposureStatus = "all",
    q: Annotated[
        str | None, Query(min_length=1, max_length=200, description="A part of the id, of an alias or of the summary")
    ] = None,
    decision: DecisionFilter = "open",
    service: Annotated[
        Criticality | None,
        Query(description="Only those that reach a business service of at least this criticality"),
    ] = None,
    undecided: Annotated[bool, Query(description="Only the exposures with no decision in force")] = False,
    opened_since: Annotated[
        date | None, Query(description="Only the exposures found on or after this day (UTC): `New this week`")
    ] = None,
    mine: Annotated[
        bool,
        Query(
            description="Only your items: you or one of your teams are the owner, the business owner, the technical"
            " owner or the support team. None with sign-in off, or when you are no person of Cairn"
        ),
    ] = False,
    epss_min: Annotated[float | None, Query(ge=0, le=1, description="Only an EPSS score of at least this")] = None,
    epss_max: Annotated[
        float | None, Query(ge=0, le=1, description="Only an EPSS score of at most this (422 below `epss_min`)")
    ] = None,
    feed: Annotated[
        str | None,
        Query(
            max_length=50,
            pattern=r"^[a-z][a-z0-9-]{1,49}$",
            description="Only those this feed names (its code): it says they affect a package",
        ),
    ] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> VulnerabilityPage:
    """The vulnerabilities of the items you may read, ranked by business impact: known exploited first, then the
    highest business criticality the exposed items reach (themselves and what their failure impacts, among the items
    you may read), then the EPSS score, the CVSS score and the number of items. Each row has what gives its rank. The
    exposures decided not affected or false positive are left out unless `decision` asks for them; a vulnerability
    whose every exposure is an accepted risk or a mitigation comes after the others. The filters of the triage list
    (`service`, `undecided`, `opened_since`, `mine`, the EPSS range, `feed`) narrow the list and its counts."""
    if epss_min is not None and epss_max is not None and epss_min > epss_max:
        raise HTTPException(_UNPROCESSABLE, "epss_min is above epss_max")
    params = {"organization": organization, "subtree": include_sub_organizations, "scope": scope,
              "severity": severity, "kev": kev, "criticality": criticality, "class": class_, "status": status,
              "q": q, "limit": limit,
              "offset": offset, "decision": decision, "service": service, "undecided": undecided,
              "opened_since": opened_since, "mine": mine, "epss_min": epss_min, "epss_max": epss_max,
              "feed": feed}  # fmt: skip
    async with session(request) as s:
        row = await s.fetch("list vulnerabilities", store.VULNERABILITIES, params)
    return VulnerabilityPage.model_validate(row)


class _DetailRow(BaseModel):
    detail: VulnerabilityDetail | None
    feeds: list[FeedFreshness] | None


@router.get(
    "/vulnerabilities/detail",
    operation_id="vulnerability_detail",
    response_model=VulnerabilityDetail,
    tags=["vulnerabilities"],
    responses={404: {"description": _NO_VULNERABILITY, "model": UnknownVulnerability}},
)
async def vulnerability_detail(
    request: Request,
    id: CveId,  # noqa: A002 (the name of the query parameter)
    organization: Organization = None,
    include_sub_organizations: SubOrganizations = True,
    scope: OrganizationScope = None,
) -> VulnerabilityDetail | JSONResponse:
    """One vulnerability: its record, what each feed says with the date of its data, the counts of the items you may
    read that have it, and the business services at risk (what the failure of these items impacts, live). Items of
    organizations you may not read are only counted. An unknown one is 404 with the usual `detail` and `feeds`: the
    time of the last successful import of each feed that is on."""
    params = {"code": id, "organization": organization, "subtree": include_sub_organizations, "scope": scope}
    async with session(request) as s:
        row = await s.fetch("vulnerability detail", store.VULNERABILITY_DETAIL, params)
    answer = _DetailRow.model_validate(row)
    if answer.detail is None:
        body = UnknownVulnerability(detail="vulnerability not found", feeds=answer.feeds or [])
        return JSONResponse(body.model_dump(mode="json"), status_code=status.HTTP_404_NOT_FOUND)
    return answer.detail


@router.get(
    "/vulnerabilities/exposed",
    operation_id="vulnerability_exposed",
    tags=["vulnerabilities"],
    responses={404: {"description": _NO_VULNERABILITY}},
)
async def vulnerability_exposed(
    request: Request,
    id: CveId,  # noqa: A002 (the name of the query parameter)
    organization: Organization = None,
    include_sub_organizations: SubOrganizations = True,
    scope: OrganizationScope = None,
    class_: ItemClass = None,
    status: ExposureStatus = "all",
    decision: DecisionFilter = "open",
    limit: Limit = 50,
    offset: Offset = 0,
) -> ExposedPage:
    """The items you may read that have the vulnerability: the item, its owner, the package and version, the fixed
    version, the decision that applies and the business criticality its failure reaches; highest reach first, the
    accepted risks and mitigations after the others."""
    params = {"code": id, "organization": organization, "subtree": include_sub_organizations, "scope": scope,
              "class": class_, "status": status, "limit": limit, "offset": offset, "decision": decision}  # fmt: skip
    async with session(request) as s:
        row = await s.fetch("vulnerability exposed", store.VULNERABILITY_EXPOSED, params)
    return ExposedPage.model_validate(_or_404(row, "vulnerability not found"))


# --- Decisions on a vulnerability and exposure over time (step 7, ADR 0045) ------------------------------------------

_DECISION_ERRORS: dict[int | str, dict[str, object]] = {
    403: {
        "description": "You may not update one of the items (class right `update` and write access to its organization)"
    },
    404: {"description": "No such vulnerability, or an item or decision outside the organizations you may read"},
    422: {"description": "The decision breaks a rule (a justification, a note, an end date, an open exposure)"},
}


class DecisionCreate(BaseModel):
    """A decision on a vulnerability for one or more items. Each item is checked on its own; nothing is recorded
    unless every item passes."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$",
        description="The CVE id (`CVE-2021-44228`), or the id of an advisory",
    )
    ci_ids: list[uuid.UUID] = Field(min_length=1, max_length=500, description="The items, each with an open exposure")
    status: DecisionStatus
    justification: Justification | None = Field(
        default=None, description="Required for `not_affected`, and only for it"
    )
    note: str = Field(min_length=1, max_length=4000, description="Why, in words. Required")
    expires_at: datetime | None = Field(
        default=None,
        description="When the decision ends: required for `risk_accepted` and `mitigated`; in the future, at most one"
        " year away",
    )


class DecisionRevoke(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[int] = Field(min_length=1, max_length=500, description="The decisions to revoke")


class DecisionItem(BaseModel):
    id: uuid.UUID
    name: str
    class_label: str
    organization_id: uuid.UUID = Field(description="The organization of the item when the decision was made")
    organization_name: str | None


class Decision(ExposureDecision):
    """A decision of a person on a vulnerability for an item, and what became of it."""

    code: str = Field(description="The vulnerability")
    ci: DecisionItem
    revoked_by: str | None
    revoked_at: datetime | None
    state: Literal["in_force", "replaced", "expired", "revoked"] = Field(
        description="`in_force`: it applies now; `replaced`: a newer decision applies, or the item moved to another"
        " organization; `expired`: its end date passed; `revoked`"
    )
    may_revoke: bool = Field(description="You may revoke it")


class DecisionPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[Decision] = Field(description="Newest first")


class SeverityCounts(BaseModel):
    critical: int
    high: int
    medium: int
    low: int
    none: int
    unknown: int = Field(description="Vulnerabilities with no severity")


class TrendDay(BaseModel):
    day: date
    open: int = Field(
        description="Open exposures (pairs of item and vulnerability) at the end of the day, without those decided"
        " not affected or false positive"
    )
    kev: int = Field(description="Of them, known exploited")
    severity: SeverityCounts = Field(description="Of them, per severity")
    dismissed: int = Field(description="Open exposures decided not affected or false positive")
    opened: int = Field(description="Exposures opened that day")
    closed: int = Field(description="Exposures closed that day")


class Trend(BaseModel):
    """The open exposures per day (UTC), counted every night."""

    first_day: date | None = Field(description="The first day counted for these organizations; null: none yet")
    last_day: date | None
    days: list[TrendDay]


def _as_decisions(row: object) -> list[Decision]:
    return [Decision.model_validate(v) for v in _as_list(_or_404(row, "vulnerability, item or decision not found"))]


@router.post(
    "/vulnerabilities/decisions",
    operation_id="decide_vulnerability",
    tags=["vulnerabilities"],
    status_code=201,
    responses=_DECISION_ERRORS,
)
async def decide_vulnerability(
    body: DecisionCreate,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> list[Decision]:
    """Record a decision on a vulnerability for one or more items: not affected (with a justification), false
    positive, mitigated or risk accepted (with an end date), or confirmed. A decision is never changed: revoke it and
    make a new one. You need the right to update each item and write access to its organization."""
    change = change_of(request, x_actor, x_reason, x_ticket, x_origin)
    params = {"code": body.id, "cis": body.ci_ids, "status": body.status, "justification": body.justification,
              "note": body.note, "expires": body.expires_at}  # fmt: skip
    async with session(request, change) as s:
        row = await s.fetch("decide vulnerability", store.DECIDE, params)
    return _as_decisions(row)


@router.post(
    "/vulnerabilities/decisions/revoke",
    operation_id="revoke_decisions",
    tags=["vulnerabilities"],
    responses=_DECISION_ERRORS,
)
async def revoke_decisions(
    body: DecisionRevoke,
    request: Request,
    x_actor: Actor = None,
    x_reason: Reason = None,
    x_ticket: Ticket = None,
    x_origin: Origin = None,
) -> list[Decision]:
    """Revoke decisions: they stay in the history, with who revoked them and when, and no longer apply."""
    change = change_of(request, x_actor, x_reason, x_ticket, x_origin)
    async with session(request, change) as s:
        row = await s.fetch("revoke decisions", store.REVOKE_DECISIONS, {"ids": body.ids})
    return _as_decisions(row)


@router.get(
    "/vulnerabilities/decisions",
    operation_id="list_decisions",
    tags=["vulnerabilities"],
    responses={404: {"description": _NO_VULNERABILITY}},
)
async def list_decisions(
    request: Request,
    id: Annotated[  # noqa: A002 (the name of the query parameter)
        str | None,
        Query(
            min_length=1,
            max_length=100,
            pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$",
            description="Only the decisions on this vulnerability (a CVE id or the id of an advisory)",
        ),
    ] = None,
    ci_id: Annotated[uuid.UUID | None, Query(description="Only the decisions on this item")] = None,
    organization: Organization = None,
    include_sub_organizations: SubOrganizations = True,
    scope: OrganizationScope = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> DecisionPage:
    """The decisions on vulnerabilities of the items you may read, newest first, with who made them and when: those
    in force, and those replaced, expired or revoked (the history)."""
    params = {"code": id, "ci": ci_id, "organization": organization, "subtree": include_sub_organizations,
              "scope": scope, "limit": limit, "offset": offset}  # fmt: skip
    async with session(request) as s:
        row = await s.fetch("list decisions", store.DECISIONS, params)
    return DecisionPage.model_validate(_or_404(row, "vulnerability not found"))


@router.get("/vulnerabilities/trend", operation_id="vulnerability_trend", tags=["vulnerabilities"])
async def vulnerability_trend(
    request: Request,
    organization: Organization = None,
    include_sub_organizations: SubOrganizations = True,
    scope: OrganizationScope = None,
    days: Annotated[int, Query(ge=7, le=730, description="How many days, up to the last one counted")] = 90,
) -> Trend:
    """The open exposures of the items you may read per day (UTC), by severity: counted every night, so the last day
    is yesterday. The exposures decided not affected or false positive are counted apart."""
    params = {"organization": organization, "subtree": include_sub_organizations, "scope": scope, "days": days}
    async with session(request) as s:
        row = await s.fetch("vulnerability trend", store.TREND, params)
    return Trend.model_validate(row)


# --- Fixed versions and patches (step 9, ADR 0047) --------------------------------------------------------------------

PatchId = Annotated[
    str,
    Query(
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$",
        description="The id of the advisory, e.g. `RHSA-2023:0946`",
    ),
]


class FixVulnerability(BaseModel):
    """A vulnerability of a package version, and its first fixed version."""

    code: str
    severity: Severity | None
    cvss_score: float | None
    kev_added: date | None
    to_check: bool = Field(description="The version cannot be compared with the feeds: check it, it is not safe")
    fixed_version: str | None = Field(
        description="The first fixed version above the installed one; null when no feed gives one"
    )
    fixed_by_upgrade: bool = Field(description="The recommended upgrade fixes it")


class PackageFix(BaseModel):
    """A package version on the item with open vulnerabilities, and the upgrade that fixes the most of them."""

    purl: str = Field(description="The package URL without version")
    ecosystem: str
    namespace: str
    name: str
    distro: str
    version: str = Field(description="The installed version")
    upgrade_to: str | None = Field(
        description="The lowest of the fixed versions the feeds give that fixes the most of its vulnerabilities; null"
        " when the feeds give no fixed version"
    )
    fixes: int = Field(description="Vulnerabilities that `upgrade_to` fixes")
    no_fix: int = Field(description="Vulnerabilities with no fixed version in the feeds")
    to_check: int = Field(description="Vulnerabilities whose version cannot be compared")
    vulnerabilities: list[FixVulnerability] = Field(description="Known exploited first, then by CVSS score")


class PackageUpgrade(BaseModel):
    purl: str
    version: str = Field(description="The installed version")
    fixed_version: str = Field(description="The version the advisory delivers")


class MissingPatch(BaseModel):
    """An advisory of a vendor that the item misses."""

    code: str = Field(description="The id of the advisory, e.g. `RHSA-2023:0946`")
    title: str | None
    url: str | None
    released: datetime | None
    feed: str
    vulnerabilities: list[str] = Field(description="The open vulnerabilities of the item it fixes")
    packages: list[PackageUpgrade] = Field(description="The package versions of the item it upgrades")


class CiFixes(BaseModel):
    """The fixes of one item: the recommended upgrade of each package with open vulnerabilities, and the advisories
    it misses. The exposures decided not affected or false positive do not count."""

    ci_id: uuid.UUID
    open: int = Field(description="Open vulnerabilities of the item that count")
    packages_total: int
    packages: list[PackageFix] = Field(description="Most known exploited, then most vulnerabilities (500 at most)")
    patches: list[MissingPatch] = Field(description="Newest first; none when the item is at the fixed versions")
    feeds: list[FeedDate]


class PatchSummary(BaseModel):
    """An advisory that items you may read miss."""

    code: str
    title: str | None
    url: str | None
    released: datetime | None
    feed: str
    items: int = Field(description="Items you may read that miss it")
    vulnerabilities: int = Field(description="Open vulnerabilities it fixes on those items")
    known_exploited: int = Field(description="Of them, known exploited (CISA KEV)")
    severity: Severity | None = Field(description="The highest severity among them")
    packages: list[str] = Field(description="Names of the packages it upgrades (10 at most)")


class PatchPage(BaseModel):
    total: int = Field(description="Advisories that match the filters")
    items_missing: int = Field(description="Items you may read that miss at least one of them")
    limit: int
    offset: int
    feeds: list[FeedDate]
    items: list[PatchSummary]


class PatchInfo(BaseModel):
    code: str
    title: str | None
    url: str | None
    released: datetime | None
    feed: str


class PatchVulnerability(BaseModel):
    code: str
    severity: Severity | None
    cvss_score: float | None
    kev_added: date | None


class PatchItem(BaseModel):
    ci: ExposureItem
    vulnerabilities: list[str] = Field(description="Its open vulnerabilities the advisory fixes")
    packages: list[PackageUpgrade]


class PatchItems(BaseModel):
    """The items you may read that miss one advisory."""

    patch: PatchInfo
    vulnerabilities: list[PatchVulnerability] = Field(
        description="Every vulnerability the advisory fixes, as the feed says (200 at most)"
    )
    total: int
    limit: int
    offset: int
    items: list[PatchItem]


@router.get(
    "/cis/{ci_id}/fixes",
    operation_id="ci_fixes",
    tags=["vulnerabilities"],
    responses={404: {"description": _NO_ITEM}},
)
async def ci_fixes(ci_id: uuid.UUID, request: Request) -> CiFixes:
    """The fixes of the item: for each package version with open vulnerabilities, the upgrade that fixes the most of
    them ("upgrade to 2.17.1 fixes 4") and the vulnerabilities with no fixed version; and the advisories of a vendor
    (RHSA) the item misses."""
    async with session(request) as s:
        row = await s.fetch("item fixes", store.CI_FIXES, {"ci": ci_id})
    return CiFixes.model_validate(_or_404(row, "configuration item not found"))


@router.get("/patches", operation_id="list_patches", tags=["vulnerabilities"])
async def list_patches(
    request: Request,
    organization: Organization = None,
    include_sub_organizations: SubOrganizations = True,
    scope: OrganizationScope = None,
    vulnerability: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=100,
            pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$",
            description="Only the advisories that fix this vulnerability (a CVE id or an alias)",
        ),
    ] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=100, description="A part of the advisory id")] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> PatchPage:
    """The advisories of vendors (RHSA) that items you may read miss, with how many items miss each and the open
    vulnerabilities they fix: those that fix a known exploited vulnerability first, then by severity and items."""
    params = {"organization": organization, "subtree": include_sub_organizations, "scope": scope,
              "vulnerability": vulnerability, "q": q, "limit": limit, "offset": offset}  # fmt: skip
    async with session(request) as s:
        row = await s.fetch("list patches", store.PATCHES, params)
    return PatchPage.model_validate(row)


@router.get(
    "/patches/items",
    operation_id="patch_items",
    tags=["vulnerabilities"],
    responses={404: {"description": "No such advisory"}},
)
async def patch_items(
    request: Request,
    id: PatchId,  # noqa: A002 (the name of the query parameter)
    organization: Organization = None,
    include_sub_organizations: SubOrganizations = True,
    scope: OrganizationScope = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> PatchItems:
    """The items you may read that miss the advisory, the most critical first, with the vulnerabilities it fixes on
    each and the package versions it upgrades."""
    params = {"code": id, "organization": organization, "subtree": include_sub_organizations, "scope": scope,
              "limit": limit, "offset": offset}  # fmt: skip
    async with session(request) as s:
        row = await s.fetch("patch items", store.PATCH_ITEMS, params)
    return PatchItems.model_validate(_or_404(row, "advisory not found"))
