"""Class pack: containers and images (roadmap 3.5, ADR 0025, migration 0024).

Container platforms, namespaces and container images are metamodel data: classes, attributes, a lookup list, an
identifier kind (its uniqueness rule is left to administrators), the relationship type `uses_image` with an attribute,
and rules. A bad image impacts the workloads that use it, and through them the applications.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import time
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate
from cairn.config import Settings
from test_auth import Answer, Api, as_dict, run

ACTOR = {"X-Actor": "lena", "X-Change-Reason": "containers pack test"}


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"pack_containers_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def scalar(url: str, statement: str) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(statement.encode()).fetchone()
        assert row is not None
        return row[0]


def ok(reply: Answer, code: int = 200) -> object:
    assert reply.status == code, (reply.status, reply.body)
    return reply.body


def refused(reply: Answer, code: int, *words: str) -> None:
    assert reply.status == code, (reply.status, reply.body)
    text = json.dumps(reply.body)
    for word in words:
        assert word in text, (word, text)


def rows(reply: Answer) -> list[dict[str, object]]:
    body = ok(reply)
    assert isinstance(body, list), body
    return [as_dict(x) for x in body]


async def ci(api: Api, name: str, cls: str, **fields: object) -> str:
    body = {"class": cls, "name": name, "lifecycle": "active", **fields}
    return str(as_dict(ok(await api("POST", "/cis", body=body, headers=ACTOR), 201))["id"])


async def link(api: Api, rel: str, source: str, target: str, **attrs: object) -> Answer:
    body = {"rel_type": rel, "source_id": source, "target_id": target, "attrs": attrs}
    return await api("POST", "/relationships", body=body, headers=ACTOR)


def test_ac1_the_classes_attributes_and_list_are_data(database: str) -> None:
    paths = scalar(
        database,
        "select string_agg(code || '=' || path::text || '=' || is_abstract, ',' order by code) from cmdb.ci_class "
        "where code in ('container_platform', 'namespace', 'container_image')",
    )
    assert paths == (
        "container_image=ci.container_image=false,container_platform=ci.container_platform=false,"
        "namespace=ci.namespace=false"
    )
    # Seeded without metamodel history: the version of a new database stays 0.
    assert scalar(database, "select count(*) from metamodel.history") == 0

    async def scenario(api: Api) -> None:
        attrs = {str(a["code"]): a for a in rows(await api("GET", "/classes/container_platform/attributes"))}
        assert {"distribution", "platform_version", "api_url", "console_url"} <= set(attrs)
        assert attrs["distribution"]["data_type"] == "lookup" and attrs["api_url"]["data_type"] == "url"
        image_attrs = {str(a["code"]) for a in rows(await api("GET", "/classes/container_image/attributes"))}
        assert {"registry", "repository", "tag"} <= image_attrs
        lists = ok(await api("GET", "/lookup-lists"))
        assert "container_distribution" in json.dumps(lists) and "OpenShift" in json.dumps(lists)
        await ci(api, "ocp-1", "container_platform", attrs={"distribution": "openshift", "api_url": "https://api.x"})
        refused(
            await api(
                "POST", "/cis", body={"class": "container_platform", "name": "bad", "attrs": {"distribution": "nope"}},
                headers=ACTOR,
            ),
            422,
        )  # fmt: skip
        model = as_dict(ok(await api("GET", "/metamodel")))
        types = {str(as_dict(t)["code"]): as_dict(t) for t in model["rel_types"]}  # type: ignore[attr-defined]
        assert types["uses_image"]["impact_flows"] == "to_source"
        assert [as_dict(a)["code"] for a in types["uses_image"]["attributes"]] == ["container"]  # type: ignore[attr-defined]

    run(open_mode(database), scenario)


def test_ac2_rules_place_namespaces_and_workloads_and_link_images(database: str) -> None:
    async def scenario(api: Api) -> None:
        node = await ci(api, "node-1", "virtual_machine")
        ocp = await ci(api, "ocp-1", "container_platform")
        ocp2 = await ci(api, "ocp-2", "container_platform")
        ok(await link(api, "member_of", node, ocp), 201)
        ns = await ci(api, "billing-prod", "namespace")
        ok(await link(api, "runs_on", ns, ocp), 201)
        refused(await link(api, "runs_on", ns, ocp2), 422, "at most 1")  # one platform per namespace
        wl = await ci(api, "billing-api", "openshift_workload", attrs={"replicas": 3})
        ok(await link(api, "runs_on", wl, ns), 201)
        img = await ci(api, "billing/api:2.4.1", "container_image", attrs={"repository": "billing/api", "tag": "2.4.1"})
        rel = as_dict(ok(await link(api, "uses_image", wl, img, container="api"), 201))
        assert rel["attrs"] == {"container": "api"}
        refused(await link(api, "uses_image", wl, img, port=1), 422)  # no such attribute (and exists already)
        inst = await ci(api, "billing-prod", "application_instance")
        ok(await link(api, "uses_image", inst, img), 201)
        refused(await link(api, "uses_image", ns, img), 422, "no rule")
        rules = rows(await api("GET", "/classes/openshift_workload/relationship-rules"))
        found = {(r["rel_type"], r["direction"], r["other_class"]) for r in rules}
        assert {("runs_on", "outgoing", "namespace"), ("uses_image", "outgoing", "container_image")} <= found

    run(open_mode(database), scenario)


def test_ac3_a_digest_is_an_identifier_and_the_suggested_rule_keeps_one_image_per_digest(database: str) -> None:
    async def scenario(api: Api) -> None:
        assert "image_digest" not in json.dumps(ok(await api("GET", "/uniqueness-rules")))  # none is seeded
        rule = {"class": "container_image", "identifier_kind": "image_digest", "scope": "global"}
        ok(await api("POST", "/uniqueness-rules", body=rule, headers=ACTOR), 201)
        digest = [{"kind": "image_digest", "value": "SHA256:ABC123"}]
        first = await ci(api, "img-a", "container_image", identifiers=digest)
        got = as_dict(ok(await api("GET", f"/cis/{first}")))
        assert [as_dict(i)["value"] for i in got["identifiers"]] == ["SHA256:ABC123"]  # type: ignore[attr-defined]
        again = [{"kind": "image_digest", "value": "sha256:abc123"}]
        body = {"class": "container_image", "name": "img-b", "identifiers": again}
        refused(await api("POST", "/cis", body=body, headers=ACTOR), 409)

    run(open_mode(database), scenario)


def test_ac4_a_bad_image_impacts_the_workloads_and_the_applications(database: str) -> None:
    async def scenario(api: Api) -> None:
        img = await ci(api, "img", "container_image")
        wl = await ci(api, "wl", "openshift_workload")
        inst = await ci(api, "app-prod", "application_instance")
        app = await ci(api, "app", "application")
        ok(await link(api, "uses_image", wl, img, container="web"), 201)
        ok(await link(api, "runs_on", inst, wl), 201)
        ok(await link(api, "contains", app, inst), 201)
        impact = as_dict(ok(await api("GET", f"/cis/{img}/impact")))
        hit = {str(as_dict(x)["name"]): as_dict(x) for x in impact["impacted"]}  # type: ignore[attr-defined]
        assert {"wl", "app-prod", "app"} <= set(hit)
        assert hit["wl"]["via"] == ["uses_image"]

        ocp = await ci(api, "ocp", "container_platform")
        ns = await ci(api, "ns", "namespace")
        ok(await link(api, "runs_on", ns, ocp), 201)
        ok(await link(api, "runs_on", wl, ns), 201)
        impact = as_dict(ok(await api("GET", f"/cis/{ocp}/impact")))
        hit = {str(as_dict(x)["name"]): as_dict(x) for x in impact["impacted"]}  # type: ignore[attr-defined]
        assert hit["app-prod"]["via"] == ["runs_on", "runs_on", "runs_on"]

    run(open_mode(database), scenario)


def test_ac5_the_large_seed_has_platforms_namespaces_and_images(postgres: Postgres) -> None:
    name = f"pack_containers_large_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url, large=True) >= 5_000
    counts = scalar(
        url,
        "select jsonb_object_agg(k.code, n) from (select class_id, count(*) n from cmdb.ci "
        "where name like 'demo-big-%' group by class_id) c join cmdb.ci_class k on k.id = c.class_id",
    )
    found = as_dict(counts)
    assert found["container_platform"] == 2 and found["namespace"] == 20 and found["container_image"] == 40
    used = scalar(
        url,
        "select count(*) from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id "
        "where t.code = 'uses_image' and r.deleted_at is null and r.attrs ? 'container'",
    )
    assert used == 50
    assert demo.load(url, large=True) == 0
