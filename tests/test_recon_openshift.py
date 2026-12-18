"""Reconciliation, step 12: the OpenShift / Kubernetes connector (roadmap 4.7, ADR 0036).

A small fake API server (http.server in a thread, recorded answers, lists in pages with `limit` and `continue`) stands
for the cluster.

- The connector reads the platform, nodes, namespaces, workloads and images; the Kubernetes UID is the key and the
  identifier `cloud_resource_id`, the image digest the key and the identifier `image_digest`; namespaces run on the
  platform, workloads run in their namespace and use their images, nodes are members of the platform.
- It reads every page; a list whose `continue` token expired is read again.
- TLS is checked (with a CA file), no redirect is followed, and the token is never logged.
- As the job `recon.collect`: the items are created, a namespace label (and a name prefix) sets the owner organization
  through owner rules, and with the check of reads on, two units each see only their namespaces.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import logging
import ssl
import threading
import time
import urllib.error
import urllib.parse
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.config import Settings
from cairn.recon import collect, openshift
from cairn.recon.sdk import Config, Record
from test_auth import Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import new_org, ok, process, user

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "recon openshift test"}
TOKEN = "sa-token-canary-7f3a"  # noqa: S105 (a made-up token)

D_PORTAL = "sha256:" + "a" * 64
D_SHOP = "sha256:" + "b" * 64
D_DB = "sha256:" + "c" * 64


# --- Recorded answers of the API server -------------------------------------------------------------------------------


def meta(name: str, uid: str, namespace: str | None = None, **extra: object) -> dict[str, object]:
    m: dict[str, object] = {"name": name, "uid": uid, **extra}
    if namespace:
        m["namespace"] = namespace
    return m


def owned(kind: str, name: str) -> list[dict[str, object]]:
    return [{"apiVersion": "apps/v1", "kind": kind, "name": name, "uid": f"uid-{name}", "controller": True}]


def node(name: str, uid: str, system_uuid: str) -> dict[str, object]:
    return {
        "metadata": meta(name, uid, labels={"node-role.kubernetes.io/worker": "", "kubernetes.io/hostname": name}),
        "status": {
            "capacity": {"cpu": "8", "memory": "16393408Ki"},
            "addresses": [{"type": "InternalIP", "address": "10.0.0.1"}, {"type": "Hostname", "address": name}],
            "nodeInfo": {"systemUUID": system_uuid, "osImage": "Red Hat Enterprise Linux CoreOS",
                         "kubeletVersion": "v1.29.5"},
        },
    }  # fmt: skip


def workload(name: str, uid: str, namespace: str, replicas: int, image: str) -> dict[str, object]:
    return {
        "metadata": meta(name, uid, namespace),
        "spec": {"replicas": replicas, "template": {"spec": {"containers": [{"name": name, "image": image}]}}},
    }


def pod(name: str, namespace: str, owner: list[dict[str, object]], container: str, image: str, image_id: str) -> object:
    return {
        "metadata": meta(name, f"uid-pod-{name}", namespace, ownerReferences=owner),
        "spec": {"containers": [{"name": container, "image": image}]},
        "status": {"containerStatuses": [{"name": container, "image": image, "imageID": image_id}]},
    }


LISTS: dict[str, list[object]] = {
    "/api/v1/namespaces": [
        {"metadata": meta("kube-system", "uid-kube-system")},
        {"metadata": meta("health-portal", "uid-ns-health", labels={"cairn.io/owner": "health", "team": "web"})},
        {"metadata": meta("retail-shop", "uid-ns-retail")},
        {"metadata": meta("openshift-monitoring", "uid-ns-mon")},
        {"metadata": meta("tools", "uid-ns-tools")},
    ],
    "/api/v1/nodes": [node("worker-1", "uid-node-1", "4C4C4544-0001"), node("worker-2", "uid-node-2", "4C4C4544-0002")],
    "/apis/apps/v1/deployments": [
        workload("portal", "uid-dep-portal", "health-portal", 2, "registry.example.local/health/portal:1.2"),
        workload("shop", "uid-dep-shop", "retail-shop", 3, "quay.example/retail/shop:7"),
        workload("prometheus", "uid-dep-prom", "openshift-monitoring", 1, "registry.example.local/prom:2"),
    ],
    "/apis/apps/v1/statefulsets": [
        workload("db", "uid-sts-db", "retail-shop", 1, f"registry.example.local/retail/postgres@{D_DB}"),
    ],
    "/apis/apps/v1/daemonsets": [],
    "/apis/apps/v1/replicasets": [
        {"metadata": meta("portal-6d9", "uid-portal-6d9", "health-portal",
                          ownerReferences=owned("Deployment", "portal"))},
        {"metadata": meta("shop-77f", "uid-shop-77f", "retail-shop", ownerReferences=owned("Deployment", "shop"))},
    ],
    "/api/v1/replicationcontrollers": [],
    "/api/v1/pods": [
        pod("portal-6d9-a", "health-portal", owned("ReplicaSet", "portal-6d9"), "portal",
            "registry.example.local/health/portal:1.2", f"registry.example.local/health/portal@{D_PORTAL}"),
        pod("portal-6d9-b", "health-portal", owned("ReplicaSet", "portal-6d9"), "portal",
            "registry.example.local/health/portal:1.2", f"registry.example.local/health/portal@{D_PORTAL}"),
        pod("shop-77f-a", "retail-shop", owned("ReplicaSet", "shop-77f"), "shop", "quay.example/retail/shop:7",
            f"docker-pullable://quay.example/retail/shop@{D_SHOP}"),
        pod("db-0", "retail-shop", owned("StatefulSet", "db"), "db",
            f"registry.example.local/retail/postgres@{D_DB}", D_DB),
        pod("lonely", "tools", [], "x", "busybox", "docker.io/library/busybox@sha256:" + "d" * 64),
    ],
}  # fmt: skip
OBJECTS: dict[str, object] = {
    "/version": {"major": "1", "minor": "29", "gitVersion": "v1.29.5+abc"},
    "/apis/config.openshift.io/v1/clusterversions/version": {"status": {"desired": {"version": "4.16.3"}}},
}


class FakeApi(ThreadingHTTPServer):
    """A fake API server: the recorded lists in pages of `limit`, the objects, 404 for the rest; 401 without the
    token. `expire` names lists whose first continue token answers 410 once; `redirect` answers 302 to every call."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.calls: list[str] = []
        self.auth: list[str | None] = []
        self.expire: set[str] = set()
        self.redirect: str | None = None
        self.forbidden: set[str] = set()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


class Handler(BaseHTTPRequestHandler):
    server: FakeApi

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 (the name http.server uses)
        del format, args

    def answer(self, status: int, body: object) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        srv = self.server
        srv.calls.append(self.path)
        srv.auth.append(self.headers.get("Authorization"))
        if srv.redirect:
            self.send_response(302)
            self.send_header("Location", srv.redirect + self.path)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self.answer(401, {"kind": "Status", "code": 401})
            return
        parts = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(parts.query))
        if parts.path in srv.forbidden:
            self.answer(403, {"kind": "Status", "code": 403, "message": "forbidden"})
            return
        if parts.path in OBJECTS:
            self.answer(200, OBJECTS[parts.path])
            return
        if parts.path not in LISTS:
            self.answer(404, {"kind": "Status", "code": 404, "message": "the server could not find it"})
            return
        items = LISTS[parts.path]
        start = int(query.get("continue", "0") or 0)
        if start and parts.path in srv.expire:
            srv.expire.discard(parts.path)
            self.answer(410, {"kind": "Status", "code": 410, "reason": "Expired"})
            return
        limit = int(query.get("limit", "0") or 0) or len(items) or 1
        page = items[start : start + limit]
        more = str(start + limit) if start + limit < len(items) else ""
        self.answer(200, {"kind": "List", "metadata": {"continue": more}, "items": page})


@pytest.fixture
def fake() -> Iterator[FakeApi]:
    srv = FakeApi()
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


SETTINGS: dict[str, object] = {"cluster_name": "ocp1", "page_size": 2, "exclude_namespaces": ["openshift-"]}


def collect_records(url: str, **extra: object) -> list[Record]:
    config = Config(source="ocp1", settings={"url": url, **SETTINGS, **extra}, secret=TOKEN)
    return list(openshift.OpenShiftConnector().collect(config))


def by_key(records: list[Record]) -> dict[tuple[str, str], Record]:
    return {(r.type, r.key): r for r in records}


# --- The connector against the fake API server, without a database ------------------------------------------------


def test_the_connector_reads_every_kind_in_pages_and_links_them(
    fake: FakeApi, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        records = collect_records(fake.url)
    found = by_key(records)
    assert openshift.OpenShiftConnector.record_types == ("platform", "node", "namespace", "workload", "image")

    platform = found[("platform", "uid-kube-system")].payload
    assert platform["name"] == "ocp1" and platform["distribution"] == "openshift" and platform["version"] == "4.16.3"
    assert platform["uid"] == "uid-kube-system" and platform["api_url"] == fake.url

    worker = found[("node", "uid-node-1")]
    assert worker.payload["name"] == "worker-1" and worker.payload["cpu"] == 8 and worker.payload["memory_mb"] == 16009
    assert list(worker.links) == [{"rel_type": "member_of", "to": "uid-kube-system", "to_type": "platform"}]

    health = found[("namespace", "uid-ns-health")]
    assert health.payload["name"] == "ocp1/health-portal" and health.payload["owner"] == "health"
    assert health.payload["namespace"] == "health-portal"
    assert list(health.links) == [{"rel_type": "runs_on", "to": "uid-kube-system", "to_type": "platform"}]
    assert "owner" not in found[("namespace", "uid-ns-retail")].payload
    # An excluded namespace and its workloads are not sent.
    assert ("namespace", "uid-ns-mon") not in found and ("workload", "uid-dep-prom") not in found

    portal = found[("workload", "uid-dep-portal")]
    assert portal.payload["name"] == "ocp1/health-portal/portal" and portal.payload["owner"] == "health"
    assert portal.payload["kind"] == "Deployment" and portal.payload["replicas"] == 2
    assert {"rel_type": "runs_on", "to": "uid-ns-health", "to_type": "namespace"} in portal.links
    assert {"rel_type": "uses_image", "to": D_PORTAL, "to_type": "image"} in portal.links
    db = found[("workload", "uid-sts-db")]
    assert db.payload["kind"] == "StatefulSet"
    assert [x["to"] for x in db.links if x["rel_type"] == "uses_image"] == [D_DB]

    images = {k: r.payload for (t, k), r in found.items() if t == "image"}
    # Only images of the workloads sent: not those of a bare pod or of an excluded namespace.
    assert set(images) == {D_PORTAL, D_SHOP, D_DB}
    assert images[D_PORTAL] == {
        "name": f"registry.example.local/health/portal@{D_PORTAL}", "digest": D_PORTAL,
        "registry": "registry.example.local", "repository": "health/portal", "tag": "1.2",
    }  # fmt: skip
    assert images[D_SHOP]["registry"] == "quay.example" and images[D_SHOP]["tag"] == "7"
    assert images[D_DB]["repository"] == "retail/postgres" and "tag" not in images[D_DB]

    # Every list was read in pages of 2, with the continue token; the token went with every call.
    pods = [c for c in fake.calls if c.startswith("/api/v1/pods")]
    assert pods == ["/api/v1/pods?limit=2", "/api/v1/pods?limit=2&continue=2", "/api/v1/pods?limit=2&continue=4"]
    assert set(fake.auth) == {f"Bearer {TOKEN}"}
    # DeploymentConfigs (404 here: not OpenShift's apps API) are an empty list.
    assert any(c.startswith("/apis/apps.openshift.io/v1/deploymentconfigs") for c in fake.calls)
    # The log holds counts, never the token or a name of the cluster.
    logged = " ".join(r.getMessage() + json.dumps(r.__dict__, default=str) for r in caplog.records)
    assert TOKEN not in logged and "health-portal" not in logged


def test_a_list_the_token_may_not_read_fails_the_run(fake: FakeApi) -> None:
    # 403 is a missing right, also for DeploymentConfigs (404: the cluster has none). Read as an empty list, a full run
    # would report every DeploymentConfig of an OpenShift cluster as missing, and the missing policy would retire them.
    fake.forbidden.add("/apis/apps.openshift.io/v1/deploymentconfigs")
    with pytest.raises(openshift.OpenShiftError, match="403 for /apis/apps.openshift.io/v1/deploymentconfigs"):
        collect_records(fake.url)


def test_a_list_whose_continue_token_expired_is_read_again(fake: FakeApi) -> None:
    fake.expire.add("/api/v1/pods")
    records = collect_records(fake.url)
    assert ("image", D_SHOP) in by_key(records)
    pods = [c for c in fake.calls if c.startswith("/api/v1/pods")]
    assert pods[:3] == ["/api/v1/pods?limit=2", "/api/v1/pods?limit=2&continue=2", "/api/v1/pods?limit=2"]


def test_a_refusal_of_the_api_server_fails_the_collect_and_names_no_data(fake: FakeApi) -> None:
    config = Config(source="ocp1", settings={"url": fake.url}, secret="wrong")  # noqa: S106 (a made-up token)
    with pytest.raises(openshift.OpenShiftError) as failed:
        list(openshift.OpenShiftConnector().collect(config))
    assert str(failed.value) == "the API server answered 401 for /api/v1/namespaces"
    with pytest.raises(ValueError, match="token"):
        list(openshift.OpenShiftConnector().collect(Config(source="ocp1", settings={"url": fake.url})))


def test_no_redirect_is_followed(fake: FakeApi) -> None:
    other = FakeApi()
    thread = threading.Thread(target=other.serve_forever, daemon=True)
    thread.start()
    try:
        fake.redirect = other.url
        with pytest.raises(openshift.OpenShiftError, match="302"):
            collect_records(fake.url)
        assert other.calls == []
    finally:
        other.shutdown()
        other.server_close()


def test_settings_are_checked() -> None:
    read = openshift.Settings.read
    assert read({"url": "https://api.ocp1.example:6443/"}).url == "https://api.ocp1.example:6443"
    for bad in ({}, {"url": "http://api.ocp1.example:6443"}, {"url": "https://u:p@api.ocp1.example"},
                {"url": "ftp://x"}, {"url": "https://x", "page_size": 0}, {"url": "https://x", "use_proxy": "yes"},
                {"url": "https://x", "exclude_namespaces": "openshift-"}):  # fmt: skip
        with pytest.raises(ValueError, match="setting"):
            read(bad)
    assert read({"url": "http://127.0.0.1:8080"}).url == "http://127.0.0.1:8080"


def test_image_references_and_quantities() -> None:
    ref = openshift.image_ref(f"docker-pullable://reg.local:5000/a/b@{D_SHOP}", "reg.local:5000/a/b:9")
    assert ref == openshift.ImageRef(D_SHOP, "reg.local:5000/a/b", "9")
    # A bare digest counts only when the container names it: else it is the id of the image on the node.
    assert openshift.image_ref(D_DB, f"reg.local/x/y@{D_DB}") == openshift.ImageRef(D_DB, "reg.local/x/y", None)
    assert openshift.image_ref(D_DB, "reg.local/x/y:1") is None
    assert openshift.image_ref(f"docker://{D_DB}", "reg.local/x/y:1") is None
    assert openshift.image_ref(f"reg.local/x@{D_DB}\n") is None
    assert openshift.image_ref("reg.local/x/y:1") is None
    assert openshift.image_ref("reg.local/x@sha256:short") is None
    assert openshift.memory_mb("64Gi") == 65536 and openshift.memory_mb("1500M") == 1430
    assert openshift.memory_mb("lots") is None
    assert openshift.cpu_count("8") == 8 and openshift.cpu_count("7500m") is None


def test_the_connector_is_registered_for_the_worker() -> None:
    assert "cairn.recon.openshift" in collect.CONNECTOR_MODULES
    assert isinstance(collect.find_connector("openshift"), openshift.OpenShiftConnector)
    names = {(m["record_type"], m["target"]) for m in openshift.MAPPING}
    assert ("image", "identifier:image_digest") in names and ("workload", "identifier:cloud_resource_id") in names


class Raw(BaseHTTPRequestHandler):
    """An API server that answers every call with the bytes of the server attribute `body` (`chunks` times)."""

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 (the name http.server uses)
        del format, args

    def do_GET(self) -> None:
        body, chunks = getattr(self.server, "body", b""), getattr(self.server, "chunks", 1)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        try:
            for _ in range(chunks):
                self.wfile.write(body)
        except OSError:
            pass  # the client stopped reading


def raw_server(body: bytes, chunks: int = 1) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Raw)
    srv.daemon_threads = True
    srv.body, srv.chunks = body, chunks  # type: ignore[attr-defined]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_an_answer_that_is_too_large_or_not_json_fails_and_quotes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(openshift, "MAX_ANSWER", 1024**2)
    for body, chunks, message in ((b"x" * 65536, 64, "larger than"), (b"<html>secret-page</html>", 1, "not JSON"),
                                  (b"\xff\xfe", 1, "not JSON")):  # fmt: skip
        srv = raw_server(body, chunks)
        try:
            with pytest.raises(openshift.OpenShiftError, match=message) as failed:
                collect_records(f"http://127.0.0.1:{srv.server_address[1]}")
            assert "secret-page" not in str(failed.value) and TOKEN not in str(failed.value)
        finally:
            srv.shutdown()
            srv.server_close()


def test_a_list_that_never_ends_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(openshift, "MAX_ITEMS", 10)
    pages = iter(range(1000))

    def get(path: str) -> tuple[int, object]:
        return 200, {"metadata": {"continue": str(next(pages))}, "items": [{"metadata": {}}] * 3}

    with pytest.raises(openshift.OpenShiftError, match="more than 10 items"):
        openshift._list(get, "/api/v1/pods", 3)  # noqa: SLF001 (the paging of one list)


def test_a_token_a_header_cannot_hold_is_refused_without_quoting_it() -> None:
    settings = openshift.Settings.read({"url": "https://api.ocp1.example:6443"})
    for bad in (TOKEN + "\n", f"{TOKEN} x", ""):
        with pytest.raises(ValueError, match="token") as failed:
            openshift.http_get(settings, bad)
        assert TOKEN not in str(failed.value)


def test_plain_http_only_on_a_loopback_address() -> None:
    read = openshift.Settings.read
    for good in ("http://127.0.0.1:8080", "http://[::1]:8080", "http://localhost:8080", "http://127.0.0.2"):
        assert read({"url": good}).url == good
    for bad in (
        "http://127.0.0.1.evil.example",
        "http://localhost.evil.example",
        "http://10.0.0.1",
        "http://[::ffff:10.0.0.1]",
        "http://127.0.0.1@evil.example",
        "http://evil.example#@127.0.0.1",
    ):
        with pytest.raises(ValueError, match="setting"):
            read({"url": bad})


# --- TLS --------------------------------------------------------------------------------------------------------------


@pytest.fixture
def tls_fake(fake: FakeApi) -> Iterator[tuple[str, Path]]:
    """The fake API server again, behind TLS with the test-only certificate of tests/data/tls."""
    cert = Path(__file__).parent / "data/tls/test-only-cert.pem"
    key = Path(__file__).parent / "data/tls/test-only-key.pem"
    srv = FakeApi()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    srv.socket = context.wrap_socket(srv.socket, server_side=True)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"https://127.0.0.1:{srv.server_address[1]}", cert
    srv.shutdown()
    srv.server_close()


def test_tls_is_checked_with_the_ca_file(tls_fake: tuple[str, Path]) -> None:
    url, ca = tls_fake
    with pytest.raises(urllib.error.URLError, match="CERTIFICATE_VERIFY_FAILED"):
        collect_records(url)
    records = collect_records(url, ca_file=str(ca))
    assert ("platform", "uid-kube-system") in by_key(records)


# --- With the database: the job recon.collect ----------------------------------------------------------------------


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_ocp_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("recon-openshift-key-1")


def rows(url: str, sql: str, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode(), params).fetchall()


async def collect_and_apply(api: Api, url: str, token: str | None = None) -> dict[str, object]:
    """Run the job recon.collect of the source ocp1, approve the run when it waits, and apply it; return the run."""
    with psycopg.connect(url) as conn:
        conn.execute(b"insert into jobs.job (kind, payload, created_by, max_attempts) "
                     b"values ('recon.collect', '{\"source\": \"ocp1\"}', 'test', 1)")  # fmt: skip
    await process(url)
    result = rows(url, "select result, error from jobs.job where kind = 'recon.collect' order by id desc limit 1")[0]
    assert isinstance(result[0], dict) and result[0]["state"] == "loaded", result
    rid = int(result[0]["run_id"])
    await process(url)
    found = as_dict(ok(await api("GET", f"/sync-runs?run_id={rid}", token=token))["items"][0])  # type: ignore[index]
    if found["state"] == "planned":
        ok(await api("POST", f"/sync-runs/approve?run_id={rid}", headers=ACTOR, token=token))
        await process(url)
        found = as_dict(ok(await api("GET", f"/sync-runs?run_id={rid}", token=token))["items"][0])  # type: ignore[index]
    return found


async def ocp_source(api: Api, url: str, provider: str, health: str, retail: str, token: str | None = None) -> None:
    config = {"settings": {"url": url, **SETTINGS}, "secret_name": "ocp1-token"}
    body = {"code": "ocp1", "label": "OpenShift 1", "kind": "connector", "connector": "openshift",
            "organization_id": provider, "subject": "sub-ocp1-reader", "config": config}  # fmt: skip
    ok(await api("POST", "/sources", body=body, headers=ACTOR, token=token), 201)
    rules = {"rules": [
        {"from_field": "owner", "match": "equals", "value": "health", "organization_id": health},
        {"from_field": "namespace", "match": "prefix", "value": "retail-", "organization_id": retail},
    ]}  # fmt: skip
    ok(await api("PUT", "/sources/ocp1/owner-rules", body=rules, headers=ACTOR, token=token))


ITEMS = """
select k.code, c.name, o.name
from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id join party.organization_info o on o.id = c.org_id
where c.deleted_at is null order by k.code, c.name
"""


def test_ac_the_job_creates_the_platform_nodes_namespaces_workloads_and_images(
    database: str, fake: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CAIRN_SECRET_OCP1_TOKEN", TOKEN)

    async def scenario(api: Api) -> None:
        provider = await new_org(api, "Provider")
        health = str(ok(await api("POST", "/organizations", body={"name": "Health", "parent_id": provider},
                                  headers=ACTOR), 201)["id"])  # fmt: skip
        retail = str(ok(await api("POST", "/organizations", body={"name": "Retail", "parent_id": provider},
                                  headers=ACTOR), 201)["id"])  # fmt: skip
        await ocp_source(api, fake.url, provider, health, retail)
        done = await collect_and_apply(api, database)
        assert done["state"] == "done", done
        items = rows(database, ITEMS)
        for row in [
            ("container_image", f"quay.example/retail/shop@{D_SHOP}", "Provider"),
            ("container_platform", "ocp1", "Provider"),
            ("namespace", "ocp1/health-portal", "Health"),  # the label cairn.io/owner = health
            ("namespace", "ocp1/kube-system", "Provider"),  # no rule: the organization of the source
            ("namespace", "ocp1/retail-shop", "Retail"),  # the name prefix retail-
            ("openshift_workload", "ocp1/health-portal/portal", "Health"),
            ("openshift_workload", "ocp1/retail-shop/db", "Retail"),
            ("openshift_workload", "ocp1/retail-shop/shop", "Retail"),
            ("virtual_machine", "worker-1", "Provider"),
            ("virtual_machine", "worker-2", "Provider"),
        ]:
            assert row in items, (row, items)
        assert len([i for i in items if i[0] == "container_image"]) == 3
        # Identifiers: the Kubernetes UID and the image digest.
        idents = rows(
            database, "select c.name, i.kind, i.value from cmdb.ci_identifier i join cmdb.ci c on c.id = i.ci_id"
        )
        assert ("ocp1/health-portal", "cloud_resource_id", "uid-ns-health") in idents
        assert ("ocp1/retail-shop/db", "cloud_resource_id", "uid-sts-db") in idents
        assert ("ocp1", "cloud_resource_id", "uid-kube-system") in idents
        assert ("worker-1", "hostname", "worker-1") in idents
        assert (f"quay.example/retail/shop@{D_SHOP}", "image_digest", D_SHOP) in idents
        # Links.
        rels = rows(database, "select s.name, t.code, g.name from cmdb.ci_rel r "
                              "join cmdb.rel_type t on t.id = r.rel_type_id join cmdb.ci s on s.id = r.source_ci_id "
                              "join cmdb.ci g on g.id = r.target_ci_id "
                              "where r.deleted_at is null")  # fmt: skip
        for rel in [
            ("ocp1/health-portal", "runs_on", "ocp1"),
            ("ocp1/health-portal/portal", "runs_on", "ocp1/health-portal"),
            ("ocp1/health-portal/portal", "uses_image", f"registry.example.local/health/portal@{D_PORTAL}"),
            ("ocp1/retail-shop/db", "uses_image", f"registry.example.local/retail/postgres@{D_DB}"),
            ("worker-2", "member_of", "ocp1"),
        ]:
            assert rel in rels, (rel, rels)
        # Attributes.
        attrs = rows(database, "select c.name, c.attrs from cmdb.ci c where c.name in ('ocp1', 'worker-1', "
                               "'ocp1/retail-shop/shop')")  # fmt: skip
        by_name = {str(n): as_dict(a) for n, a in attrs}
        assert by_name["ocp1"]["distribution"] == "openshift" and by_name["ocp1"]["platform_version"] == "4.16.3"
        assert by_name["worker-1"]["cpu_count"] == 8 and by_name["worker-1"]["memory_mb"] == 16009
        assert by_name["ocp1/retail-shop/shop"]["replicas"] == 3
        # The default mapping of the connector was given to the source.
        mapping = ok(await api("GET", "/sources/ocp1/mapping"))["rows"]
        assert isinstance(mapping, list)
        assert {(as_dict(r)["record_type"], as_dict(r)["target"]) for r in mapping} >= {
            ("image", "identifier:image_digest"), ("namespace", "identifier:cloud_resource_id")}  # fmt: skip

        # A second run with the same cluster changes nothing; the token is in no job result or error.
        again = await collect_and_apply(api, database)
        assert again["state"] == "done", again
        assert rows(database, ITEMS) == items
        assert TOKEN not in json.dumps(rows(database, "select result, error from jobs.job"))

    run(Settings(database_url=database), scenario)


def test_ac_two_units_each_see_only_their_namespaces(
    database: str, fake: FakeApi, key: TestKey, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CAIRN_SECRET_OCP1_TOKEN", TOKEN)
    admin = user(key, "ada", "admin")
    hana = user(key, "hana", "product-owner")
    rita = user(key, "rita", "product-owner")

    async def scenario(api: Api) -> None:
        provider = await new_org(api, "Provider", admin)
        health = str(ok(await api("POST", "/organizations", body={"name": "Health", "parent_id": provider},
                                  headers=ACTOR, token=admin), 201)["id"])  # fmt: skip
        retail = str(ok(await api("POST", "/organizations", body={"name": "Retail", "parent_id": provider},
                                  headers=ACTOR, token=admin), 201)["id"])  # fmt: skip
        for subject, org, level in (("sub-ocp1-reader", provider, "write"), ("sub-hana", health, "read"),
                                    ("sub-rita", retail, "read")):  # fmt: skip
            body = {"subject": subject, "organization_id": org, "level": level}
            ok(await api("POST", "/grants", body=body, token=admin, headers=ACTOR), 201)
        await ocp_source(api, fake.url, provider, health, retail, admin)
        ok(await api("PUT", "/write-scope", body={"checked": True}, token=admin, headers=ACTOR))
        ok(await api("PUT", "/read-scope", body={"checked": True}, token=admin, headers=ACTOR))

        # The run writes as the source (write on Provider and its units), with the checks on.
        done = await collect_and_apply(api, database, admin)
        assert done["state"] == "done", done

        async def names(token: str, cls: str) -> list[str]:
            page = ok(await api("GET", f"/cis?class={cls}&limit=200", token=token))
            return sorted(str(as_dict(i)["name"]) for i in page["items"])  # type: ignore[attr-defined]

        assert await names(hana, "namespace") == ["ocp1/health-portal"]
        assert await names(rita, "namespace") == ["ocp1/retail-shop"]
        assert await names(hana, "openshift_workload") == ["ocp1/health-portal/portal"]
        assert await names(rita, "openshift_workload") == ["ocp1/retail-shop/db", "ocp1/retail-shop/shop"]
        assert "ocp1/kube-system" in await names(admin, "namespace")

    run(oidc(database), scenario, FakeIssuer([key]))
