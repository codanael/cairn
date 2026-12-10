"""Public interface of the vuln module: the software lists of items and the SBOM upload (step 2, ADR 0038), and the
vulnerability feeds (step 3, ADR 0039: `GET /feeds`, `GET /feeds/imports`, `PATCH /feeds/{code}`), and the
vulnerabilities of an item (step 4, ADR 0042: `GET /cis/{ci_id}/vulnerabilities`), and the CVE page (step 5, ADR
0043: `GET /vulnerabilities` ranked by business impact, `GET /vulnerabilities/detail`, `GET /vulnerabilities/exposed`;
the id of a vulnerability is a query parameter).

An SBOM (CycloneDX JSON, 1.4 to 1.6) uploaded on an item is a run of the source `sbom-upload`: the database keeps the
document as the payload of one record and loads its components as the software list of the item. Push and connector
sources send records of the types `sbom` and `packages` (docs/connectors.md); the engine loads them the same way. Reads
follow the read scope: a package is listed only when the caller sees it on an item, and every count is a count of
items the caller reads. Documents are data of the caller: they never go into logs, spans or error messages.
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, status
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from cairn.auth.api import identity
from cairn.cmdb.api import Actor, Criticality, Origin, Reason, Ticket, change_of, session
from cairn.vuln import sbom, store

__all__ = ["router"]

router = APIRouter(tags=["software"])

_NO_ITEM = "No such item, or one outside the organizations you may read"
_NO_PACKAGE = "No such package on the items you may read"
_UPLOAD_ERRORS: dict[int | str, dict[str, object]] = {
    403: {"description": "You may not update this item (class right `update` and write access to its organization)"},
    404: {"description": _NO_ITEM},
    413: {"description": f"The file is larger than {sbom.MAX_BYTES // (1024 * 1024)} MiB"},
    422: {
        "description": "The file is not a CycloneDX SBOM in JSON (1.4 to 1.6), it has too many components, or the item"
        " is deleted"
    },
}
_SBOM_BODY: dict[str, object] = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": {"type": "object", "additionalProperties": True}}},
        "description": (
            f"A CycloneDX SBOM, JSON, versions 1.4 to 1.6, at most {sbom.MAX_BYTES // (1024 * 1024)} MiB and"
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


class PackagePage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[PackageCount]


class VersionCount(BaseModel):
    version: str
    to_check: bool = Field(description="The version cannot be read in the scheme of the package: it is never safe")
    items: int


class PackageVersions(BaseModel):
    package: Package
    items: int = Field(description="Items you may read that have the package")
    no_version_items: int = Field(description="Of them, items where the source gives no version")
    versions: list[VersionCount] = Field(description="In the order of the scheme; versions to check last")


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
    """Upload an SBOM of the item (CycloneDX JSON, 1.4 to 1.6). It replaces the list this upload gave the item before;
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
    limit: Limit = 100,
    offset: Offset = 0,
) -> PackagePage:
    """The packages on the items you may read, with how many versions and items have them."""
    params = {"q": q, "ecosystem": ecosystem, "limit": limit, "offset": offset}
    async with session(request) as s:
        row = await s.fetch("list software", store.PACKAGES, params)
    return PackagePage.model_validate(row)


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

FeedKind = Literal["osv", "kev", "epss", "nvd"]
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


class FeedDate(BaseModel):
    code: str
    label: str
    data_date: datetime | None = Field(description="The date of the data of its last successful import")


class CiVulnerabilities(BaseModel):
    """The vulnerabilities of one item, and with `include=dependencies` of what it depends on."""

    ci_id: uuid.UUID
    dependencies: bool
    state: Literal["open", "closed", "all"]
    hidden_dependencies: int = Field(
        description="Items it depends on that belong to organizations you may not read: counted, never read"
    )
    open: int = Field(description="Open exposures in the answer (all pages)")
    to_check: int = Field(description="Of them, exposures to check")
    total: int
    limit: int
    offset: int
    feeds: list[FeedDate]
    items: list[Exposure]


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
    limit: Limit = 100,
    offset: Offset = 0,
) -> CiVulnerabilities:
    """The vulnerabilities of the item: its exposures, known exploited first, then by EPSS and CVSS score, each with
    the versions that make it and the first fixed version. With `include=dependencies`, also those of the items it
    depends on that you may read; the others are only counted."""
    params = {"ci": ci_id, "dependencies": include == "dependencies", "state": state, "limit": limit,
              "offset": offset}  # fmt: skip
    async with session(request) as s:
        row = await s.fetch("item vulnerabilities", store.CI_VULNERABILITIES, params)
    return CiVulnerabilities.model_validate(_or_404(row, "configuration item not found"))


# --- The CVE page: vulnerabilities ranked by business impact (step 5, ADR 0043) ---------------------------------------

_NO_VULNERABILITY = "No such vulnerability"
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
    exposed_items: int = Field(description="Items you may read with an open exposure")
    to_check: int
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
    reach_criticality: Criticality | None = Field(
        description="The highest criticality its failure reaches among the items you may read (the item included)"
    )
    service_criticality: Criticality | None


class ExposedPage(BaseModel):
    code: str
    total: int
    limit: int
    offset: int
    items: list[ExposedItem]


@router.get("/vulnerabilities", operation_id="list_vulnerabilities", tags=["vulnerabilities"])
async def list_vulnerabilities(
    request: Request,
    organization: Organization = None,
    include_sub_organizations: SubOrganizations = True,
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
    limit: Limit = 50,
    offset: Offset = 0,
) -> VulnerabilityPage:
    """The vulnerabilities of the items you may read, ranked by business impact: known exploited first, then the
    highest business criticality the exposed items reach (themselves and what their failure impacts, among the items
    you may read), then the EPSS score, the CVSS score and the number of items. Each row has what gives its rank."""
    params = {"organization": organization, "subtree": include_sub_organizations, "severity": severity, "kev": kev,
              "criticality": criticality, "class": class_, "status": status, "q": q, "limit": limit,
              "offset": offset}  # fmt: skip
    async with session(request) as s:
        row = await s.fetch("list vulnerabilities", store.VULNERABILITIES, params)
    return VulnerabilityPage.model_validate(row)


@router.get(
    "/vulnerabilities/detail",
    operation_id="vulnerability_detail",
    tags=["vulnerabilities"],
    responses={404: {"description": _NO_VULNERABILITY}},
)
async def vulnerability_detail(
    request: Request,
    id: CveId,  # noqa: A002 (the name of the query parameter)
    organization: Organization = None,
    include_sub_organizations: SubOrganizations = True,
) -> VulnerabilityDetail:
    """One vulnerability: its record, what each feed says with the date of its data, the counts of the items you may
    read that have it, and the business services at risk (what the failure of these items impacts, live). Items of
    organizations you may not read are only counted."""
    params = {"code": id, "organization": organization, "subtree": include_sub_organizations}
    async with session(request) as s:
        row = await s.fetch("vulnerability detail", store.VULNERABILITY_DETAIL, params)
    return VulnerabilityDetail.model_validate(_or_404(row, "vulnerability not found"))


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
    class_: ItemClass = None,
    status: ExposureStatus = "all",
    limit: Limit = 50,
    offset: Offset = 0,
) -> ExposedPage:
    """The items you may read that have the vulnerability: the item, its owner, the package and version, the fixed
    version and the business criticality its failure reaches; highest reach first."""
    params = {"code": id, "organization": organization, "subtree": include_sub_organizations, "class": class_,
              "status": status, "limit": limit, "offset": offset}  # fmt: skip
    async with session(request) as s:
        row = await s.fetch("vulnerability exposed", store.VULNERABILITY_EXPOSED, params)
    return ExposedPage.model_validate(_or_404(row, "vulnerability not found"))
