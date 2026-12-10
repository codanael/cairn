"""The OpenShift / Kubernetes connector (roadmap 4.7, ADR 0036): the platform, its nodes, namespaces, workloads and
images, read from the API server.

Plain HTTPS calls (urllib, the standard library only) with the bearer token of a read-only service account. TLS is
checked (the CA file of the setting `ca_file`, else the CA certificates of the system); a redirect is an error, never
followed, so the token goes only to the address of the setting `url`. No proxy unless `use_proxy`. Lists are read in
pages (`limit` and `continue`); a list whose `continue` token expired (410) is read again from its start. One call
ends within `timeout` seconds and reads at most `MAX_ANSWER` bytes; a list holds at most `MAX_ITEMS` items.

Records (one source per cluster), their key is the Kubernetes UID:

- `platform`: the cluster (key: the UID of the namespace `kube-system`, else the host of `url`).
- `node`: a node, `member_of` the platform.
- `namespace`: a namespace (an OpenShift project), `runs_on` the platform.
- `workload`: a Deployment, StatefulSet, DaemonSet or DeploymentConfig; `runs_on` its namespace, `uses_image` the
  images its pods run.
- `image`: an image by its digest (the key), from the pods (`imageID`) and from templates that name a digest.

Namespaces and workloads carry `namespace` (the name of the namespace) and `owner` (the value of the label
`owner_label` of the namespace, default `cairn.io/owner`): owner rules of the source on these fields give the owner
organization (section "OpenShift" of docs/connectors.md). Only counts are logged: never a token, an answer or a name.
"""

import http.client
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
from dataclasses import dataclass
from typing import cast

from cairn.recon.collect import register_connector
from cairn.recon.sdk import Config, NoRedirect, Record

log = logging.getLogger("cairn.recon.openshift")

NAME = "openshift"
RECORD_TYPES = ("platform", "node", "namespace", "workload", "image")
DEFAULT_OWNER_LABEL = "cairn.io/owner"
DEFAULT_PAGE = 500
MAX_PAGE = 5000
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}|sha512:[0-9a-f]{128}")
MAX_ANSWER = 256 * 1024**2  # bytes of one answer of the API server; more fails the run
MAX_ITEMS = 1_000_000  # items of one list; more fails the run (a server that never ends its list)
_RESTARTS = 2  # a list whose continue token expired is read again from its start, at most this many times

# Workload kinds: (kind, list path, optional). An optional list that the API server does not have (404) is empty:
# DeploymentConfig exists on OpenShift only.
_WORKLOADS: tuple[tuple[str, str, bool], ...] = (
    ("Deployment", "/apis/apps/v1/deployments", False),
    ("StatefulSet", "/apis/apps/v1/statefulsets", False),
    ("DaemonSet", "/apis/apps/v1/daemonsets", False),
    ("DeploymentConfig", "/apis/apps.openshift.io/v1/deploymentconfigs", True),
)
# Controllers between a pod and its workload: (kind, list path, optional).
_CONTROLLERS: tuple[tuple[str, str, bool], ...] = (
    ("ReplicaSet", "/apis/apps/v1/replicasets", False),
    ("ReplicationController", "/api/v1/replicationcontrollers", False),
)

Json = dict[str, object]
# One GET of the API server: path with its query in; status and decoded JSON answer out.
Get = Callable[[str], tuple[int, object]]


class OpenShiftError(RuntimeError):
    """The API server refused a call or gave an answer that is not a Kubernetes list. The message names the path of
    the list (`/api/v1/nodes`) and the status, never a token or a part of the answer."""


# The default mapping: rows of `PUT /sources/{code}/mapping`. An administrator may change them (a node class other than
# virtual machine, another name).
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
    *_rows("platform", "container_platform", [
        ("name", "name", None), ("lifecycle", None, "active"),
        ("identifier:cloud_resource_id", "uid", None),
        ("attr:distribution", "distribution", None), ("attr:platform_version", "version", None),
        ("attr:api_url", "api_url", None),
    ]),
    *_rows("node", "virtual_machine", [
        ("name", "name", None), ("lifecycle", None, "active"),
        ("identifier:cloud_resource_id", "uid", None), ("identifier:hostname", "hostname", None),
        ("attr:fqdn", "hostname", None), ("attr:os_family", None, "linux"),
        ("attr:cpu_count", "cpu", None), ("attr:memory_mb", "memory_mb", None),
    ]),
    *_rows("namespace", "namespace", [
        ("name", "name", None), ("lifecycle", None, "active"),
        ("identifier:cloud_resource_id", "uid", None),
    ]),
    *_rows("workload", "openshift_workload", [
        ("name", "name", None), ("lifecycle", None, "active"),
        ("identifier:cloud_resource_id", "uid", None), ("attr:replicas", "replicas", None),
    ]),
    *_rows("image", "container_image", [
        ("name", "name", None), ("lifecycle", None, "active"),
        ("identifier:image_digest", "digest", None),
        ("attr:registry", "registry", None), ("attr:repository", "repository", None), ("attr:tag", "tag", None),
    ]),
)  # fmt: skip


# --- Settings --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    """The settings of a source of this connector (`source_config.settings`). The token is the secret of the source."""

    url: str
    ca_file: str | None = None
    cluster_name: str | None = None
    owner_label: str = DEFAULT_OWNER_LABEL
    exclude_namespaces: tuple[str, ...] = ()
    page_size: int = DEFAULT_PAGE
    timeout: float = 60
    use_proxy: bool = False

    @classmethod
    def read(cls, settings: Mapping[str, object]) -> Settings:
        """The settings, checked; a ValueError names the setting, never a value of a secret (there is none here)."""
        url = settings.get("url")
        if not isinstance(url, str) or not url:
            raise ValueError("the setting `url` (the address of the API server) is missing")
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" and not (parts.scheme == "http" and _loopback(parts.hostname)):
            raise ValueError("the setting `url` is an https address (http only on this machine, for tests)")
        if parts.username or parts.password or parts.query or parts.fragment or not parts.hostname:
            raise ValueError("the setting `url` is the address of the API server: no user, query or fragment")
        ca_file = _text(settings, "ca_file")
        cluster = _text(settings, "cluster_name")
        label = _text(settings, "owner_label") or DEFAULT_OWNER_LABEL
        exclude = settings.get("exclude_namespaces", [])
        if not isinstance(exclude, list) or not all(isinstance(x, str) and x for x in exclude):
            raise ValueError("the setting `exclude_namespaces` is a list of name prefixes")
        page = settings.get("page_size", DEFAULT_PAGE)
        if not isinstance(page, int) or isinstance(page, bool) or not 1 <= page <= MAX_PAGE:
            raise ValueError(f"the setting `page_size` is a whole number from 1 to {MAX_PAGE}")
        timeout = settings.get("timeout", 60)
        if not isinstance(timeout, int | float) or isinstance(timeout, bool) or not 1 <= timeout <= 600:
            raise ValueError("the setting `timeout` is a number of seconds from 1 to 600")
        proxy = settings.get("use_proxy", False)
        if not isinstance(proxy, bool):
            raise ValueError("the setting `use_proxy` is true or false")
        return cls(url.rstrip("/"), ca_file, cluster, label, tuple(cast("list[str]", exclude)), page, float(timeout),
                   proxy)  # fmt: skip


def _text(settings: Mapping[str, object], key: str) -> str | None:
    value = settings.get(key)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(f"the setting `{key}` is a text")
    return value


def _loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return host is not None and ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# --- HTTP ------------------------------------------------------------------------------------------------------------


def http_get(settings: Settings, token: str) -> Get:
    """GET calls of the API server at `settings.url` with the bearer token: TLS checked (with `ca_file` when set), no
    redirect followed, no proxy unless `use_proxy`. A call ends within `settings.timeout` seconds and reads at most
    `MAX_ANSWER` bytes."""
    if not token or any(not 0x21 <= ord(c) <= 0x7E for c in token):
        raise ValueError("the token of the service account holds a space, a line end or a sign a header cannot hold")
    context = ssl.create_default_context(cafile=settings.ca_file)
    handlers: list[urllib.request.BaseHandler] = [urllib.request.HTTPSHandler(context=context), NoRedirect()]
    if not settings.use_proxy:
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    head = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    def get(path: str) -> tuple[int, object]:
        request = urllib.request.Request(settings.url + path, headers=head)  # noqa: S310 (https, or http on loopback)
        deadline = time.monotonic() + settings.timeout
        try:
            with opener.open(request, timeout=settings.timeout) as reply:
                raw = _read(reply, deadline, _where(path))
        except urllib.error.HTTPError as exc:
            exc.close()  # the body of a refusal is not read: it may echo data, and it may be large
            return exc.code, None
        try:
            return reply.status, json.loads(raw or b"null")
        except ValueError:  # also a text that is not UTF-8; the message would quote the answer
            raise OpenShiftError(f"the API server gave an answer that is not JSON for {_where(path)}") from None

    return get


def _read(reply: http.client.HTTPResponse, deadline: float, where: str) -> bytes:
    """The body of an answer, at most `MAX_ANSWER` bytes and before `deadline`: an endless or slow answer fails."""
    size = reply.headers.get("Content-Length")
    if size is not None and size.isdigit() and int(size) > MAX_ANSWER:
        raise OpenShiftError(f"the answer of the API server for {where} is larger than {MAX_ANSWER} bytes")
    chunks: list[bytes] = []
    total = 0
    while chunk := reply.read1(1024**2):
        total += len(chunk)
        if total > MAX_ANSWER:
            raise OpenShiftError(f"the answer of the API server for {where} is larger than {MAX_ANSWER} bytes")
        if time.monotonic() > deadline:
            raise OpenShiftError(f"the API server did not answer within the timeout for {where}")
        chunks.append(chunk)
    return b"".join(chunks)


def _where(path: str) -> str:
    return path.split("?", 1)[0]


def _list(get: Get, path: str, page: int, optional: bool = False) -> list[Json]:
    """Every item of the list `path`, page by page. A 404 of an optional list is an empty list."""
    for _ in range(_RESTARTS + 1):
        items: list[Json] = []
        token = ""
        while True:
            query = {"limit": str(page)} | ({"continue": token} if token else {})
            status, answer = get(f"{path}?{urllib.parse.urlencode(query)}")
            if status == 404 and optional and not items:
                return []
            if status == 410 and token:
                break  # the continue token expired: read the list again from its start
            if status != 200 or not isinstance(answer, dict) or not isinstance(answer.get("items") or [], list):
                raise OpenShiftError(f"the API server answered {status} for {_where(path)}")
            items += [i for i in cast("list[object]", answer.get("items") or []) if isinstance(i, dict)]
            if len(items) > MAX_ITEMS:
                raise OpenShiftError(f"the list {_where(path)} has more than {MAX_ITEMS} items")
            meta = answer.get("metadata")
            token = str(meta.get("continue") or "") if isinstance(meta, dict) else ""
            if not token:
                return items
    raise OpenShiftError(f"the list {_where(path)} changed too fast to be read")


def _get(get: Get, path: str) -> Json | None:
    """One object, or None when the API server does not have it (404) or does not show it (403)."""
    status, answer = get(path)
    if status in (403, 404):
        return None
    if status != 200 or not isinstance(answer, dict):
        raise OpenShiftError(f"the API server answered {status} for {path}")
    return answer


# --- Reading objects -------------------------------------------------------------------------------------------------


def _obj(value: object, *path: str) -> object:
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _str(value: object, *path: str) -> str | None:
    found = _obj(value, *path)
    return found if isinstance(found, str) and found else None


def _dict(value: object, *path: str) -> dict[str, object]:
    found = _obj(value, *path)
    return found if isinstance(found, dict) else {}


def _seq(value: object, *path: str) -> list[object]:
    found = _obj(value, *path)
    return found if isinstance(found, list) else []


_UNITS = {"": 1, "k": 1000, "M": 1000**2, "G": 1000**3, "T": 1000**4,
          "Ki": 1024, "Mi": 1024**2, "Gi": 1024**3, "Ti": 1024**4}  # fmt: skip


def memory_mb(quantity: str | None) -> int | None:
    """A Kubernetes quantity of memory (`16393408Ki`, `64Gi`) in MB (MiB), or None."""
    found = re.fullmatch(r"(\d+)(|k|M|G|T|Ki|Mi|Gi|Ti)", quantity or "")
    if not found:
        return None
    return int(found[1]) * _UNITS[found[2]] // 1024**2


def cpu_count(quantity: str | None) -> int | None:
    """A whole number of CPUs (`8`), or None (`7500m` is not a whole number of CPUs)."""
    return int(quantity) if quantity and quantity.isdigit() else None


@dataclass(frozen=True)
class ImageRef:
    """One image a container runs: its digest, and the reference it came with."""

    digest: str
    repository: str  # with its registry, without tag or digest: registry.example.local/billing/api
    tag: str | None


def image_ref(reference: str | None, fallback: str | None = None) -> ImageRef | None:
    """The digest and repository of an image reference: `repo@sha256:...`, `docker-pullable://repo@sha256:...`, or a
    bare digest that `fallback` (the `image` of the container, `repo@sha256:...`) also names. None without a digest. A
    bare digest that the container does not name is the id of the image on the node (`docker://sha256:...`), not the
    digest of the registry: None."""
    if not reference:
        return None
    ref = reference.split("://", 1)[1] if "://" in reference else reference
    repo, _, digest = ref.rpartition("@")
    digest = digest.lower()
    if not _DIGEST.fullmatch(digest):
        return None
    tag = None
    base = fallback or ""
    if not repo:
        named, _, named_digest = base.rpartition("@")
        if not named or named_digest.lower() != digest:
            return None
        repo = named
    if "@" not in base:
        last = base.rsplit("/", 1)[-1]
        if ":" in last:
            tag = last.rsplit(":", 1)[1]
    head, _, last = repo.rpartition("/")
    if ":" in last:  # a tag in the repository part of the reference
        repo = f"{head}/{last.rsplit(':', 1)[0]}" if head else last.rsplit(":", 1)[0]
    return ImageRef(digest, repo, tag)


def _order(ref: ImageRef) -> tuple[str, str]:
    return ref.repository, ref.tag or ""


def _split_repo(repository: str) -> tuple[str | None, str]:
    first, _, rest = repository.partition("/")
    if rest and ("." in first or ":" in first or first == "localhost"):
        return first, rest
    return None, repository


# --- The connector ---------------------------------------------------------------------------------------------------


class OpenShiftConnector:
    """Reads one OpenShift or Kubernetes cluster. The secret of the source is the token of its service account."""

    name = NAME
    record_types: Sequence[str] = RECORD_TYPES
    mapping: Sequence[Mapping[str, object]] = MAPPING

    def __init__(self, get: Callable[[Settings, str], Get] = http_get) -> None:
        self._http = get

    def collect(self, config: Config) -> Iterator[Record]:
        settings = Settings.read(config.settings)
        if not config.secret:
            raise ValueError("the openshift connector needs the token of a service account: name it in `secret_name`")
        get = self._http(settings, config.secret)
        yield from read_cluster(get, settings)


def read_cluster(get: Get, settings: Settings) -> Iterator[Record]:
    """Every record of the cluster. All lists are read before the first record goes: a list that fails fails the run
    before anything is sent."""
    page = settings.page_size
    host = urllib.parse.urlsplit(settings.url).hostname or "cluster"
    cluster = settings.cluster_name or host.removeprefix("api.")

    namespaces = _list(get, "/api/v1/namespaces", page)
    nodes = _list(get, "/api/v1/nodes", page)
    workloads = [(kind, w) for kind, path, optional in _WORKLOADS for w in _list(get, path, page, optional)]
    controllers = {(kind, _str(c, "metadata", "namespace"), _str(c, "metadata", "name")): c
                   for kind, path, optional in _CONTROLLERS for c in _list(get, path, page, optional)}  # fmt: skip
    pods = _list(get, "/api/v1/pods", page)
    version = _get(get, "/version")
    openshift = _get(get, "/apis/config.openshift.io/v1/clusterversions/version")

    # The platform: the UID of kube-system is the usual id of a cluster.
    system_uid = next((_str(n, "metadata", "uid") for n in namespaces if _str(n, "metadata", "name") == "kube-system"),
                      None)  # fmt: skip
    ocp_version = _str(openshift, "status", "desired", "version")
    k8s_version = (_str(version, "gitVersion") or "").removeprefix("v") or None
    platform_key = system_uid or host
    yield Record("platform", platform_key, _clean({
        "name": cluster, "uid": system_uid, "api_url": settings.url,
        "distribution": "openshift" if openshift is not None else "kubernetes",
        "version": ocp_version or k8s_version, "kubernetes_version": k8s_version,
    }))  # fmt: skip
    to_platform = {"to": platform_key, "to_type": "platform"}

    for node in nodes:
        uid = _str(node, "metadata", "uid")
        name = _str(node, "metadata", "name")
        if not uid or not name:
            continue
        labels = _dict(node, "metadata", "labels")
        hostname = next((_str(a, "address") for a in _seq(node, "status", "addresses")
                         if _str(a, "type") == "Hostname"), None) or name  # fmt: skip
        yield Record("node", uid, _clean({
            "name": name, "uid": uid, "hostname": hostname,
            "system_uuid": _str(node, "status", "nodeInfo", "systemUUID"),
            "cpu": cpu_count(_str(node, "status", "capacity", "cpu")),
            "memory_mb": memory_mb(_str(node, "status", "capacity", "memory")),
            "os_image": _str(node, "status", "nodeInfo", "osImage"),
            "kubelet_version": _str(node, "status", "nodeInfo", "kubeletVersion"),
            "roles": sorted(k.split("/", 1)[1] for k in labels if k.startswith("node-role.kubernetes.io/")),
        }), [{"rel_type": "member_of", **to_platform}])  # fmt: skip

    # Namespaces, and the owner each one gives to its workloads.
    owners: dict[str, str | None] = {}
    ns_uids: dict[str, str] = {}
    for ns in namespaces:
        uid = _str(ns, "metadata", "uid")
        name = _str(ns, "metadata", "name")
        if not uid or not name or name.startswith(settings.exclude_namespaces):
            continue
        ns_labels = {k: str(v) for k, v in _dict(ns, "metadata", "labels").items() if isinstance(v, str)}
        owners[name] = ns_labels.get(settings.owner_label) or None
        ns_uids[name] = uid
        yield Record("namespace", uid, _clean({
            "name": f"{cluster}/{name}", "uid": uid, "namespace": name, "cluster": cluster,
            "owner": owners[name], "labels": ns_labels,
        }), [{"rel_type": "runs_on", **to_platform}])  # fmt: skip

    # The images of each workload: digests named by its template, and those its pods run.
    by_owner: dict[tuple[str, str, str], list[ImageRef]] = {}
    for pod in pods:
        owner = _workload_of(pod, controllers)
        if owner is None:
            continue
        specs = {_str(c, "name"): _str(c, "image") for c in _seq(pod, "spec", "containers")}
        specs |= {_str(c, "name"): _str(c, "image") for c in _seq(pod, "spec", "initContainers")}
        for status in _seq(pod, "status", "containerStatuses") + _seq(pod, "status", "initContainerStatuses"):
            ref = image_ref(_str(status, "imageID"), specs.get(_str(status, "name")) or _str(status, "image"))
            if ref is not None:
                by_owner.setdefault(owner, []).append(ref)

    images: dict[str, ImageRef] = {}
    for kind, w in workloads:
        uid = _str(w, "metadata", "uid")
        name = _str(w, "metadata", "name")
        namespace = _str(w, "metadata", "namespace")
        if not uid or not name or not namespace or namespace not in owners:
            continue
        refs = list(by_owner.get((kind, namespace, name), []))
        for c in _seq(w, "spec", "template", "spec", "containers") + _seq(w, "spec", "template", "spec",
                                                                             "initContainers"):  # fmt: skip
            ref = image_ref(_str(c, "image"), _str(c, "image"))
            if ref is not None:
                refs.append(ref)
        digests = sorted({r.digest for r in refs})
        for r in refs:  # one reference per digest, the same on every run: the first in order of all the references
            if r.digest not in images or _order(r) < _order(images[r.digest]):
                images[r.digest] = r
        replicas = _obj(w, "spec", "replicas")
        if kind == "DaemonSet":
            replicas = _obj(w, "status", "desiredNumberScheduled")
        yield Record("workload", uid, _clean({
            "name": f"{cluster}/{namespace}/{name}", "uid": uid, "kind": kind, "namespace": namespace,
            "workload": name, "cluster": cluster, "owner": owners[namespace],
            "replicas": replicas if isinstance(replicas, int) and not isinstance(replicas, bool) else None,
        }), [{"rel_type": "runs_on", "to": ns_uids[namespace], "to_type": "namespace"}]
            + [{"rel_type": "uses_image", "to": d, "to_type": "image"} for d in digests])  # fmt: skip

    for digest, ref in sorted(images.items()):
        registry, repository = _split_repo(ref.repository)
        yield Record("image", digest, _clean({
            "name": f"{ref.repository}@{digest}" if ref.repository else digest, "digest": digest,
            "registry": registry, "repository": repository or None, "tag": ref.tag,
        }))  # fmt: skip
    log.info("openshift cluster read", extra={"nodes": len(nodes), "namespaces": len(owners),
                                              "workloads": len(workloads), "images": len(images)})  # fmt: skip


def _workload_of(
    pod: Json, controllers: Mapping[tuple[str, str | None, str | None], Json]
) -> tuple[str, str, str] | None:
    """The workload (kind, namespace, name) a pod belongs to, through a ReplicaSet or ReplicationController."""
    namespace = _str(pod, "metadata", "namespace")
    if namespace is None:
        return None
    current: object = pod
    for _ in range(3):
        ref = next((r for r in _seq(current, "metadata", "ownerReferences") if _obj(r, "controller") is True), None)
        kind, name = _str(ref, "kind"), _str(ref, "name")
        if kind is None or name is None:
            return None
        if kind in ("Deployment", "StatefulSet", "DaemonSet", "DeploymentConfig"):
            return kind, namespace, name
        current = controllers.get((kind, namespace, name))
        if current is None:
            return None
    return None


def _clean(payload: Json) -> Json:
    return {k: v for k, v in payload.items() if v is not None}


register_connector(NAME, OpenShiftConnector)
