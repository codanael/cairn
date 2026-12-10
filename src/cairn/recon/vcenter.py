"""The vCenter connector (roadmap 4.6, ADR 0041): clusters, ESXi hosts and virtual machines of one vCenter.

The vSphere API (SOAP, with pyVmomi) for the inventory and the vSphere Automation API (REST, standard library) for
the tags, both with the user of the setting `username` and its password, the secret of the source. TLS is checked (the
CA file of the setting `ca_file`, else the CA certificates of the system, and the host name); no proxy, no redirect.
Objects are read with the property collector in pages of `page_size`. Everything is read before the first record
goes: a failing call fails the run before anything is sent.

Records (one source per vCenter), keyed by the managed object id (`vm-62`, unique in one vCenter):

- `cluster`: a cluster of hosts (`<datacenter>/<cluster>`).
- `host`: an ESXi host, `member_of` its cluster. Identifiers: BIOS UUID (`smbios_uuid`), serial number, host name.
- `vm`: a virtual machine, `runs_on` its host. Identifiers: instance UUID (`cloud_resource_id`), BIOS UUID
  (`smbios_uuid`), guest host name (`hostname`), MAC addresses (`mac_address`, kept, not used to match). Templates
  are left out.

Hosts and VMs carry `datacenter`, `cluster`, `folder` (VMs: the folder path, `DC1/health/web`), `resource_pool` (VMs:
the pool path below the root pool, `health/web`) and `tags` (`{"<category>": "<tag>"}` for the categories of the
setting `tag_categories`): owner rules of the source on these fields give the owner organization. The connector ships
a default mapping and template "which source wins" rules (vCenter before edits by hand for the CPU count, the memory
and the power state), given to the source on its first collect. Only counts are logged.
"""

import base64
import contextlib
import ipaddress
import json
import logging
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import cast

from pyVim import connect as _connect
from pyVmomi import vim, vmodl

from cairn.recon.collect import register_builtin
from cairn.recon.sdk import Config, NoRedirect, Record

log = logging.getLogger("cairn.recon.vcenter")

# pyVmomi has no types for these: named here, called with keywords and checked where their results are read.
_Make = Callable[..., object]
SmartConnect = cast("_Make", _connect.SmartConnect)
Disconnect = cast("Callable[[object], None]", _connect.Disconnect)
_PC = vmodl.query.PropertyCollector
TraversalSpec = cast("_Make", _PC.TraversalSpec)
ObjectSpec = cast("_Make", _PC.ObjectSpec)
PropertySpec = cast("_Make", _PC.PropertySpec)
FilterSpec = cast("_Make", _PC.FilterSpec)
RetrieveOptions = cast("_Make", _PC.RetrieveOptions)

NAME = "vcenter"
RECORD_TYPES = ("cluster", "host", "vm")
DEFAULT_PAGE = 500
MAX_PAGE = 5000
MAX_OBJECTS = 1_000_000  # objects of one kind; more fails the run
MAX_ANSWER = 64 * 1024**2  # bytes of one answer of the REST API (tags)
_CATEGORY = re.compile(r"^[^\x00-\x1f]{1,200}$")

Json = dict[str, object]

POWER = {"poweredOn": "on", "poweredOff": "off", "suspended": "suspended", "standBy": "standby"}
GUEST_FAMILY = {"linuxGuest": "linux", "windowsGuest": "windows", "solarisGuest": "unix", "darwinGuestFamily": "unix",
                "otherGuestFamily": "other"}  # fmt: skip


class VCenterError(RuntimeError):
    """vCenter refused a call or gave an answer the connector cannot use. The message names the step and the kind of
    fault, never a name, a password or a part of the answer."""


# The default mapping: rows of `PUT /sources/{code}/mapping`. An administrator may change them.
def _rows(record_type: str, class_code: str, fields: Sequence[tuple[str, str | None, object]]) -> list[Json]:
    rows: list[Json] = []
    for target, from_field, const in fields:
        row: Json = {"record_type": record_type, "target": target, "class_code": class_code}
        if from_field is None:
            row |= {"transform": "const", "transform_arg": const}
        else:
            row["from_field"] = from_field
        if target == "name":
            row["may_create"] = True
        rows.append(row)
    return rows


MAPPING: tuple[Json, ...] = (
    *_rows("cluster", "vmware_cluster", [("name", "name", None), ("lifecycle", None, "active")]),
    *_rows("host", "server", [
        ("name", "name", None), ("lifecycle", None, "active"),
        ("identifier:smbios_uuid", "bios_uuid", None), ("identifier:serial_number", "serial_number", None),
        ("identifier:hostname", "hostname", None),
        ("attr:fqdn", "hostname", None), ("attr:os_family", None, "other"),
        ("attr:cpu_count", "cpu", None), ("attr:memory_mb", "memory_mb", None),
        ("attr:power_state", "power_state", None),
    ]),
    *_rows("vm", "virtual_machine", [
        ("name", "name", None), ("lifecycle", None, "active"),
        ("identifier:cloud_resource_id", "instance_uuid", None), ("identifier:smbios_uuid", "bios_uuid", None),
        ("identifier:hostname", "hostname", None), ("identifier:mac_address", "macs", None),
        ("attr:fqdn", "hostname", None), ("attr:os_family", "os_family", None),
        ("attr:cpu_count", "cpu", None), ("attr:memory_mb", "memory_mb", None),
        ("attr:power_state", "power_state", None),
    ]),
)  # fmt: skip

# Template "which source wins" rules (ADR 0030): for hosts (servers and virtual machines), vCenter comes before edits by
# hand (`manual`) and before the other sources for the CPU count, the memory and the power state. `source: None` is the
# source of the connector. Given to a source on its first collect, unless a rule names it already. `manual` moves from 0
# to 20 only (the priority of a source is at least 0, lower wins): an edit by hand still comes before the files (50) and
# the other sources (100) for these fields.
RULES: tuple[Json, ...] = tuple(
    {"class_code": "host", "attr": f"attr:{attr}", "source": source, "priority": priority}
    for attr in ("cpu_count", "memory_mb", "power_state")
    for source, priority in ((None, 10), ("manual", 20))
)


# --- Settings --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    """The settings of a source of this connector (`source_config.settings`). The password is the secret."""

    host: str
    port: int
    username: str
    ca_file: str | None = None
    datacenters: tuple[str, ...] = ()
    tag_categories: tuple[str, ...] = ()
    page_size: int = DEFAULT_PAGE
    timeout: float = 60

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"https://{host}:{self.port}"

    @classmethod
    def read(cls, settings: Mapping[str, object]) -> Settings:
        """The settings, checked; a ValueError names the setting, never a value."""
        url = settings.get("url")
        if not isinstance(url, str) or not url:
            raise ValueError("the setting `url` (the address of vCenter, https://vcenter.example) is missing")
        parts = urllib.parse.urlsplit(url)
        try:
            port = parts.port
        except ValueError:
            raise ValueError("the setting `url` has a bad port") from None
        if parts.scheme != "https":
            raise ValueError("the setting `url` is an https address")
        if (parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/", "/sdk")
                or not parts.hostname):  # fmt: skip
            raise ValueError("the setting `url` is the address of vCenter: no user, path, query or fragment")
        username = settings.get("username")
        if not isinstance(username, str) or not username.strip() or len(username) > 200:
            raise ValueError("the setting `username` (the vCenter user that reads) is missing")
        names: dict[str, tuple[str, ...]] = {}
        for key in ("datacenters", "tag_categories"):
            value = settings.get(key, [])
            if not isinstance(value, list) or not all(isinstance(x, str) and _CATEGORY.match(x) for x in value):
                raise ValueError(f"the setting `{key}` is a list of names")
            names[key] = tuple(cast("list[str]", value))
        ca_file = settings.get("ca_file")
        if ca_file is not None and (not isinstance(ca_file, str) or not ca_file):
            raise ValueError("the setting `ca_file` is the path of a CA file")
        page = settings.get("page_size", DEFAULT_PAGE)
        if not isinstance(page, int) or isinstance(page, bool) or not 1 <= page <= MAX_PAGE:
            raise ValueError(f"the setting `page_size` is a whole number from 1 to {MAX_PAGE}")
        timeout = settings.get("timeout", 60)
        if not isinstance(timeout, int | float) or isinstance(timeout, bool) or not 1 <= timeout <= 600:
            raise ValueError("the setting `timeout` is a number of seconds from 1 to 600")
        return cls(parts.hostname, port or 443, username, ca_file, names["datacenters"], names["tag_categories"],
                   page, float(timeout))  # fmt: skip


def tls_context(settings: Settings) -> ssl.SSLContext:
    """TLS checked: the CA file (else the CA certificates of the system) and the host name."""
    context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=settings.ca_file)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


# --- The inventory (SOAP, pyVmomi) -----------------------------------------------------------------------------------


@dataclass
class Inventory:
    """What the connector reads: the properties of each object by managed object id, by kind."""

    datacenters: dict[str, Json] = field(default_factory=dict)
    folders: dict[str, Json] = field(default_factory=dict)
    computes: dict[str, Json] = field(default_factory=dict)  # clusters and standalone hosts' compute resources
    pools: dict[str, Json] = field(default_factory=dict)
    hosts: dict[str, Json] = field(default_factory=dict)
    vms: dict[str, Json] = field(default_factory=dict)
    tags: dict[str, dict[str, str]] = field(default_factory=dict)  # moid -> {category: tag}


_PROPS: tuple[tuple[str, type, tuple[str, ...]], ...] = (
    ("datacenters", vim.Datacenter, ("name", "parent")),
    ("folders", vim.Folder, ("name", "parent")),
    ("computes", vim.ComputeResource, ("name", "parent")),
    ("pools", vim.ResourcePool, ("name", "parent")),
    ("hosts", vim.HostSystem, ("name", "parent", "hardware.systemInfo", "hardware.memorySize",
                               "summary.hardware.numCpuCores", "runtime.powerState")),
    ("vms", vim.VirtualMachine, ("name", "parent", "parentVApp", "resourcePool", "config.instanceUuid", "config.uuid",
                                 "config.template", "config.hardware.numCPU", "config.hardware.memoryMB",
                                 "config.hardware.device", "runtime.host", "runtime.powerState", "guest.hostName",
                                 "guest.guestFamily")),
)  # fmt: skip


def _ref(value: object) -> str | None:
    """The managed object id of a reference (`vim.HostSystem:host-21` gives `host-21`), or None."""
    moid = getattr(value, "_moId", None)
    return moid if isinstance(moid, str) and moid else None


def _kind(value: object) -> str:
    return type(value).__name__.rsplit(".", 1)[-1]


def read_inventory(content: object, settings: Settings) -> Inventory:
    """Every object of the kinds the connector reads, with the property collector, in pages."""
    inventory = Inventory()
    # pyVmomi objects: read by name (B009), as they have no types.
    collector = getattr(content, "propertyCollector")  # noqa: B009
    views = getattr(content, "viewManager")  # noqa: B009
    root = getattr(content, "rootFolder")  # noqa: B009
    for attr, kind, paths in _PROPS:
        view = views.CreateContainerView(root, [kind], True)
        try:
            traverse = TraversalSpec(name="view", path="view", skip=False, type=vim.view.ContainerView)
            spec = FilterSpec(
                objectSet=[ObjectSpec(obj=view, skip=True, selectSet=[traverse])],
                propSet=[PropertySpec(type=kind, pathSet=list(paths), all=False)],
            )
            options = RetrieveOptions(maxObjects=settings.page_size)
            found: dict[str, Json] = getattr(inventory, attr)
            page = collector.RetrievePropertiesEx([spec], options)
            while page is not None:
                for item in page.objects or []:
                    moid = _ref(item.obj)
                    if moid is not None:
                        props: Json = {p.name: p.val for p in item.propSet or []}
                        props["_kind"] = _kind(item.obj)
                        found[moid] = props
                if len(found) > MAX_OBJECTS:
                    raise VCenterError(f"vCenter has more than {MAX_OBJECTS} objects of one kind")
                if not page.token:
                    break
                page = collector.ContinueRetrievePropertiesEx(page.token)
        finally:
            view.Destroy()
    return inventory


# --- Tags (REST, standard library) -----------------------------------------------------------------------------------


Call = Callable[[str, str, object], object]


def rest_session(settings: Settings, password: str) -> tuple[Call, Callable[[], None]]:
    """Calls of the vSphere Automation API (`/rest`) in a session of the user, and the logout. TLS checked, no proxy,
    no redirect. A refused call is a VCenterError that names the path and the status, never the answer."""
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=tls_context(settings)), NoRedirect(),
                                         urllib.request.ProxyHandler({}))  # fmt: skip
    head = {"Accept": "application/json", "Content-Type": "application/json"}

    def raw(method: str, path: str, body: object, extra: Mapping[str, str]) -> object:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(  # noqa: S310 (https only)
            f"{settings.url}/rest{path}", data=data, method=method, headers=head | dict(extra)
        )
        where = path.split("?", 1)[0].split("/id:", 1)[0]
        try:
            with opener.open(request, timeout=settings.timeout) as reply:
                text = reply.read(MAX_ANSWER + 1)
        except urllib.error.HTTPError as exc:
            exc.close()
            raise VCenterError(f"vCenter answered {exc.code} for {where}") from None
        if len(text) > MAX_ANSWER:
            raise VCenterError(f"the answer of vCenter for {where} is too large")
        try:
            answer = json.loads(text) if text else None
        except ValueError:
            raise VCenterError(f"vCenter gave an answer that is not JSON for {where}") from None
        return answer.get("value") if isinstance(answer, dict) else None

    basic = base64.b64encode(f"{settings.username}:{password}".encode()).decode()
    token = raw("POST", "/com/vmware/cis/session", None, {"Authorization": f"Basic {basic}"})
    if not isinstance(token, str) or not token:
        raise VCenterError("vCenter gave no session for /com/vmware/cis/session")
    session = {"vmware-api-session-id": token}

    def call(method: str, path: str, body: object) -> object:
        return raw(method, path, body, session)

    def logout() -> None:
        with contextlib.suppress(VCenterError, OSError):  # the tags are read; a failing logout changes nothing
            raw("DELETE", "/com/vmware/cis/session", None, session)

    return call, logout


def read_tags(call: Call, categories: Sequence[str]) -> dict[str, dict[str, str]]:
    """The tags of the named categories, by managed object id: `{moid: {category: tag}}`. With several tags of one
    category on an object, the first by name."""
    wanted = {c.lower(): c for c in categories}
    names: dict[str, str] = {}
    for cid in _strings(call("GET", "/com/vmware/cis/tagging/category", None)):
        found = call("GET", f"/com/vmware/cis/tagging/category/id:{urllib.parse.quote(cid, safe='')}", None)
        name = found.get("name") if isinstance(found, dict) else None
        if isinstance(name, str) and name.lower() in wanted:
            names[cid] = wanted[name.lower()]
    tags: dict[str, tuple[str, str]] = {}
    if names:
        for tid in _strings(call("GET", "/com/vmware/cis/tagging/tag", None)):
            found = call("GET", f"/com/vmware/cis/tagging/tag/id:{urllib.parse.quote(tid, safe='')}", None)
            if isinstance(found, dict) and found.get("category_id") in names and isinstance(found.get("name"), str):
                tags[tid] = (names[str(found["category_id"])], str(found["name"]))
    out: dict[str, dict[str, str]] = {}
    if tags:
        attached = call("POST", "/com/vmware/cis/tagging/tag-association?~action=list-attached-objects-on-tags",
                        {"tag_ids": sorted(tags)})  # fmt: skip
        for entry in attached if isinstance(attached, list) else []:
            tag = tags.get(str(entry.get("tag_id"))) if isinstance(entry, dict) else None
            if tag is None:
                continue
            for obj in entry.get("object_ids") or []:
                moid = obj.get("id") if isinstance(obj, dict) else None
                if isinstance(moid, str):
                    mine = out.setdefault(moid, {})
                    if tag[0] not in mine or tag[1] < mine[tag[0]]:
                        mine[tag[0]] = tag[1]
    return out


def _strings(value: object) -> list[str]:
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


# --- Records ---------------------------------------------------------------------------------------------------------


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _uuid(value: object) -> str | None:
    text = _text(value)
    return text.lower() if text and re.fullmatch(r"[0-9A-Fa-f-]{32,36}", text) else None


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _hostname(value: object) -> str | None:
    """A host name or FQDN in lower case; None for an IP address or a name with other signs."""
    text = _text(value)
    if not text or not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,252})", text):
        return None
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return text.lower()
    return None


class Tree:
    """Names and paths of the inventory: the datacenter of an object, the path of a folder or a resource pool."""

    def __init__(self, inv: Inventory) -> None:
        self.inv = inv
        self.parents: dict[str, str | None] = {}
        self.names: dict[str, str] = {}
        self.kinds: dict[str, str] = {}
        for kind in (inv.datacenters, inv.folders, inv.computes, inv.pools, inv.hosts, inv.vms):
            for moid, props in kind.items():
                self.parents[moid] = _ref(props.get("parent")) or _ref(props.get("parentVApp"))
                self.names[moid] = _text(props.get("name")) or moid
                self.kinds[moid] = str(props.get("_kind"))

    def chain(self, moid: str | None) -> list[str]:
        """The object and its parents, up to the root folder (at most 100)."""
        out: list[str] = []
        while moid is not None and moid not in out and len(out) < 100:
            out.append(moid)
            moid = self.parents.get(moid)
        return out

    def datacenter(self, moid: str) -> str | None:
        return next((m for m in self.chain(moid) if m in self.inv.datacenters), None)

    def folder(self, moid: str) -> str | None:
        """`<datacenter>/<folder>/...` of the folders above an object, without the hidden folder `vm`."""
        parts: list[str] = []
        for m in self.chain(self.parents.get(moid)):
            if m in self.inv.datacenters:
                return "/".join([self.names[m], *reversed(parts[:-1] if parts else [])])
            if m in self.inv.folders:
                parts.append(self.names[m])
        return None

    def pool(self, moid: str | None) -> str | None:
        """`<pool>/<pool>` below the root pool of a compute resource, or None for the root pool."""
        parts = [self.names[m] for m in self.chain(moid) if m in self.inv.pools]
        return "/".join(reversed(parts[:-1])) or None


def records(inv: Inventory, settings: Settings) -> Iterator[Record]:
    """The records of the clusters, hosts and VMs of the datacenters of the setting `datacenters` (all by default)."""
    tree = Tree(inv)
    wanted = {d.lower() for d in settings.datacenters}

    def keep(moid: str) -> bool:
        dc = tree.datacenter(moid)
        return not wanted or (dc is not None and tree.names[dc].lower() in wanted)

    clusters: dict[str, str] = {}
    for moid, props in sorted(inv.computes.items()):
        if props.get("_kind") != "ClusterComputeResource" or not keep(moid):
            continue
        dc = tree.datacenter(moid)
        name = f"{tree.names[dc]}/{tree.names[moid]}" if dc else tree.names[moid]
        clusters[moid] = tree.names[moid]
        yield Record("cluster", moid, _clean({"name": name, "moid": moid, "datacenter": tree.names.get(dc or ""),
                                              "tags": inv.tags.get(moid) or None}))  # fmt: skip

    hosts: set[str] = set()
    for moid, props in sorted(inv.hosts.items()):
        if not keep(moid):
            continue
        hosts.add(moid)
        info = props.get("hardware.systemInfo")
        serial = _text(getattr(info, "serialNumber", None))
        if serial is None:  # older versions: in the other identifying information
            for other in getattr(info, "otherIdentifyingInfo", None) or []:
                key = getattr(getattr(other, "identifierType", None), "key", None)
                if key in ("SerialNumberTag", "ServiceTag") and _text(getattr(other, "identifierValue", None)):
                    serial = _text(other.identifierValue)
                    break
        memory = _int(props.get("hardware.memorySize"))
        compute = tree.parents.get(moid)
        cluster = compute if compute in clusters else None
        dc = tree.datacenter(moid)
        yield Record("host", moid, _clean({
            "name": tree.names[moid], "moid": moid, "hostname": _hostname(props.get("name")),
            "bios_uuid": _uuid(getattr(info, "uuid", None)), "serial_number": serial,
            "vendor": _text(getattr(info, "vendor", None)), "model": _text(getattr(info, "model", None)),
            "cpu": _int(props.get("summary.hardware.numCpuCores")),
            "memory_mb": memory // 1024**2 if memory is not None else None,
            "power_state": POWER.get(str(props.get("runtime.powerState")), "unknown"),
            "datacenter": tree.names.get(dc or ""), "cluster": clusters.get(cluster or ""),
            "tags": inv.tags.get(moid) or None,
        }), [{"rel_type": "member_of", "to": cluster, "to_type": "cluster"}] if cluster else [])  # fmt: skip

    vms = 0
    for moid, props in sorted(inv.vms.items()):
        if props.get("config.template") is True or not keep(moid):
            continue
        host = _ref(props.get("runtime.host"))
        devices = props.get("config.hardware.device")
        macs = sorted({str(d.macAddress).lower() for d in (devices if isinstance(devices, list) else [])
                       if isinstance(d, vim.vm.device.VirtualEthernetCard) and _text(d.macAddress)})  # fmt: skip
        dc = tree.datacenter(moid)
        compute = next((m for m in tree.chain(_ref(props.get("resourcePool"))) if m in inv.computes), None)
        vms += 1
        yield Record("vm", moid, _clean({
            "name": tree.names[moid], "moid": moid,
            "instance_uuid": _uuid(props.get("config.instanceUuid")), "bios_uuid": _uuid(props.get("config.uuid")),
            "hostname": _hostname(props.get("guest.hostName")), "macs": macs or None,
            "cpu": _int(props.get("config.hardware.numCPU")), "memory_mb": _int(props.get("config.hardware.memoryMB")),
            "power_state": POWER.get(str(props.get("runtime.powerState")), "unknown"),
            "os_family": GUEST_FAMILY.get(str(props.get("guest.guestFamily"))),
            "datacenter": tree.names.get(dc or ""), "cluster": clusters.get(compute or ""),
            "folder": tree.folder(moid), "resource_pool": tree.pool(_ref(props.get("resourcePool"))),
            "tags": inv.tags.get(moid) or None,
        }), [{"rel_type": "runs_on", "to": host, "to_type": "host"}] if host in hosts else [])  # fmt: skip
    log.info("vcenter inventory read", extra={"clusters": len(clusters), "hosts": len(hosts), "vms": vms})


def _clean(payload: Json) -> Json:
    return {k: v for k, v in payload.items() if v is not None}


# --- The connector ---------------------------------------------------------------------------------------------------


def read_vcenter(settings: Settings, password: str) -> Inventory:
    """Sign in, read the inventory and the tags, sign out."""
    try:
        si = SmartConnect(host=settings.host, port=settings.port, user=settings.username, pwd=password,
                          sslContext=tls_context(settings), httpConnectionTimeout=settings.timeout,
                          connectionPoolTimeout=-1)  # fmt: skip
    except vim.fault.InvalidLogin:
        raise VCenterError("vCenter refused the user name or the password") from None
    except vmodl.MethodFault as exc:
        raise VCenterError(f"vCenter refused the sign-in ({_kind(exc)})") from None
    try:
        content = getattr(si, "RetrieveContent")()  # noqa: B009 (no types)
        inventory = read_inventory(content, settings)
    except vmodl.MethodFault as exc:
        raise VCenterError(f"vCenter refused to read the inventory ({_kind(exc)})") from None
    finally:
        with contextlib.suppress(vmodl.MethodFault, OSError):  # the inventory is read: a failing sign-out is no error
            Disconnect(si)
    if settings.tag_categories:
        call, logout = rest_session(settings, password)
        try:
            inventory.tags = read_tags(call, settings.tag_categories)
        finally:
            logout()
    return inventory


class VCenterConnector:
    """Reads one vCenter. The secret of the source is the password of the user of the setting `username`."""

    name = NAME
    record_types: Sequence[str] = RECORD_TYPES
    mapping: Sequence[Mapping[str, object]] = MAPPING
    rules: Sequence[Mapping[str, object]] = RULES

    def __init__(self, read: Callable[[Settings, str], Inventory] = read_vcenter) -> None:
        self._read = read

    def collect(self, config: Config) -> Iterator[Record]:
        settings = Settings.read(config.settings)
        if not config.secret:
            raise ValueError("the vcenter connector needs the password of `username`: name its secret in "
                             "`secret_name`")  # fmt: skip
        started = time.monotonic()
        inventory = self._read(settings, config.secret)
        log.info("vcenter read", extra={"seconds": round(time.monotonic() - started, 1)})
        yield from records(inventory, settings)


register_builtin(NAME, VCenterConnector)
