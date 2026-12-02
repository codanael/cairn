"""Intent #9: product owners declare their application, its servers and its SBOM."""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import time
from collections.abc import Awaitable, Callable

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

from fastapi import FastAPI
from starlette.types import Message

import test_cmdb
from http_client import Reply
from test_cmdb import as_dict, make, scalar, with_app

database = test_cmdb.database  # the fixture: a fresh database with every migration

Api = Callable[..., Awaitable[Reply]]
APP = {"name": "Payroll", "owner": "alice", "business_criticality": 2, "environments": ["prod", "test"]}
ZERO = "019b0000-0000-7000-8000-000000000000"


def bom(*purls: str, version: str = "1.6", **extra: object) -> dict[str, object]:
    return {
        "bomFormat": "CycloneDX",
        "specVersion": version,
        "components": [
            {"type": "library", "name": p.split("/")[-1].split("@")[0], "version": p.split("@")[-1], "purl": p}
            for p in purls
        ],
        **extra,
    }


async def declare(api: Api, **over: object) -> dict[str, object]:
    reply = await api("POST", "/applications", {**APP, **over})
    assert reply.status == 201, reply.body
    return as_dict(reply.body)


def instance_of(app: dict[str, object], env: str) -> str:
    for e in app["environments"]:  # type: ignore[attr-defined]
        if e["environment"] == env:
            return str(e["instance"]["id"])
    raise AssertionError(env)


async def get(api: Api, app_id: object) -> dict[str, object]:
    reply = await api("GET", f"/applications/{app_id}")
    assert reply.status == 200, reply.body
    return as_dict(reply.body)


def env_of(app: dict[str, object], env: str) -> dict[str, object]:
    return next(e for e in app["environments"] if e["environment"] == env)  # type: ignore[attr-defined]


def purls(app: dict[str, object], env: str) -> list[str]:
    return [c["purl"] for c in env_of(app, env)["components"]]  # type: ignore[attr-defined]


async def raw_post(app: FastAPI, path: str, raw: bytes) -> Reply:
    """POST a body that need not be valid JSON."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "scheme": "http",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode())],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
        "app": app,
    }
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, send)  # type: ignore[arg-type]
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return Reply(int(start["status"]), json.loads(body) if body else None)


def with_raw(url: str, scenario: Callable[[Api, Callable[[str, bytes], Awaitable[Reply]]], Awaitable[None]]) -> None:
    import asyncio

    from cairn.app import create_app
    from cairn.config import Settings
    from http_client import call

    app = create_app(Settings(database_url=url))

    async def go() -> None:
        async with app.router.lifespan_context(app):

            async def api(
                method: str,
                path: str,
                body: object | None = None,
                headers: dict[str, str] | None = None,
                query: str = "",
            ) -> Reply:
                return await call(app, method, path, body, headers, query)

            async def raw(path: str, data: bytes) -> Reply:
                return await raw_post(app, path, data)

            await scenario(api, raw)

    asyncio.run(go())


# --- AC1: declare an application -------------------------------------------------------------


def test_ac1_declaring_creates_application_business_service_and_one_instance_per_environment(database: str) -> None:
    async def scenario(api: Api) -> None:
        app = await declare(api)
        assert app["name"] == "Payroll" and app["owner"] == "alice" and app["business_criticality"] == 2
        assert [e["environment"] for e in app["environments"]] == ["prod", "test"]  # type: ignore[attr-defined]
        assert len(app["business_services"]) == 1  # type: ignore[arg-type]

    with_app(database, scenario)
    q = "select count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id where k.code = "
    assert scalar(database, q + "'application'") == 1
    assert scalar(database, q + "'business_service'") == 1
    assert scalar(database, q + "'application_instance'") == 2
    rels = (
        "select count(*) from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id "
        "join cmdb.ci s on s.id = r.source_ci_id join cmdb.ci_class sk on sk.id = s.class_id "
        "join cmdb.ci_class tk on tk.id = (select class_id from cmdb.ci where id = r.target_ci_id) "
        "where t.code = '{}' and sk.code = '{}' and tk.code = '{}'"
    )
    assert scalar(database, rels.format("depends_on", "business_service", "application")) == 1
    assert scalar(database, rels.format("contains", "application", "application_instance")) == 2


def test_ac1_criticality_outside_1_to_4_and_bad_requests_are_422_and_store_nothing(database: str) -> None:
    async def scenario(api: Api) -> None:
        for bad in (
            {"business_criticality": 0},
            {"business_criticality": 5},
            {"business_criticality": "high"},
            {"environments": []},
            {"environments": ["prod", "prod"]},
            {"environments": [" "]},
            {"name": ""},
            {"owner": ""},
            {"colour": "red"},
        ):
            assert (await api("POST", "/applications", {**APP, **bad})).status == 422, bad
        missing = {k: v for k, v in APP.items() if k != "owner"}
        assert (await api("POST", "/applications", missing)).status == 422

    with_app(database, scenario)
    assert scalar(database, "select count(*) from cmdb.ci") == 0


def test_ac1_the_database_itself_refuses_a_criticality_outside_1_to_4(database: str) -> None:
    async def scenario(api: Api) -> None:
        assert (await test_cmdb.new_ci(api, "application", "a", business_criticality=4)).status == 201
        assert (await test_cmdb.new_ci(api, "application", "b", business_criticality=9)).status == 422

    with_app(database, scenario)


# --- AC2: servers ---------------------------------------------------------------------------


def test_ac2_attaching_servers_creates_runs_on_and_unknown_servers_are_422(database: str) -> None:
    async def scenario(api: Api) -> None:
        app = await declare(api)
        inst = instance_of(app, "prod")
        s1, s2 = await make(api, "server", "srv1"), await make(api, "server", "srv2")
        ok = await api("POST", f"/application-instances/{inst}/servers", {"server_ids": [s1, s2]})
        assert ok.status == 200, ok.body
        names = [h["name"] for h in env_of(as_dict(ok.body), "prod")["servers"]]  # type: ignore[attr-defined]
        assert names == ["srv1", "srv2"]
        # again: nothing new
        again = await api("POST", f"/application-instances/{inst}/servers", {"server_ids": [s1]})
        assert again.status == 200 and len(env_of(as_dict(again.body), "prod")["servers"]) == 2  # type: ignore[arg-type]
        # an unknown server rejects the whole call, even next to a known one
        s3 = await make(api, "server", "srv3")
        bad = await api("POST", f"/application-instances/{inst}/servers", {"server_ids": [s3, ZERO]})
        assert bad.status == 422 and ZERO in json.dumps(bad.body)
        assert len(env_of(await get(api, app["id"]), "prod")["servers"]) == 2  # type: ignore[arg-type]
        # something that is not a host is not a server
        other = await make(api, "application", "other")
        assert (await api("POST", f"/application-instances/{inst}/servers", {"server_ids": [other]})).status == 422
        assert (await api("POST", f"/application-instances/{inst}/servers", {"server_ids": []})).status == 422
        assert (await api("POST", f"/application-instances/{ZERO}/servers", {"server_ids": [s1]})).status == 404

    with_app(database, scenario)
    assert (
        scalar(
            database,
            "select count(*) from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id "
            "where t.code = 'runs_on' and r.deleted_at is null",
        )
        == 2
    )


# --- AC3: SBOM ------------------------------------------------------------------------------


def test_ac3_each_component_becomes_software_with_purl_and_version_linked_to_the_instance(database: str) -> None:
    log4j = "pkg:maven/org.apache.logging.log4j/log4j-core@2.14.1"

    async def scenario(api: Api) -> None:
        app = await declare(api)
        inst = instance_of(app, "prod")
        doc = bom(log4j, "pkg:npm/left-pad@1.3.0", version="1.5")
        doc["components"].append({"type": "library", "name": "no-purl"})  # type: ignore[attr-defined]
        reply = await api("POST", f"/application-instances/{inst}/sbom", doc)
        assert reply.status == 200, reply.body
        assert as_dict(reply.body)["linked"] == 2 and as_dict(reply.body)["skipped_without_purl"] == 1
        got = await get(api, app["id"])
        comps = env_of(got, "prod")["components"]
        assert {(c["purl"], c["version"]) for c in comps} == {(log4j, "2.14.1"), ("pkg:npm/left-pad@1.3.0", "1.3.0")}  # type: ignore[attr-defined]
        assert env_of(got, "test")["components"] == []
        # a second instance with the same component shares the software CI
        other = await api("POST", f"/application-instances/{instance_of(app, 'test')}/sbom", bom(log4j))
        assert other.status == 200

    with_app(database, scenario)
    assert scalar(database, "select count(*) from cmdb.ci where attrs ->> 'purl' = 'pkg:npm/left-pad@1.3.0'") == 1
    assert scalar(database, "select count(*) from cmdb.ci where attrs ->> 'purl' like '%log4j-core@2.14.1'") == 1


def test_ac3_nested_components_are_recorded_and_duplicates_count_once(database: str) -> None:
    async def scenario(api: Api) -> None:
        inst = instance_of(await declare(api), "prod")
        doc = bom("pkg:pypi/a@1", "pkg:pypi/a@1")
        doc["components"][0]["components"] = [{"type": "library", "name": "b", "version": "2", "purl": "pkg:pypi/b@2"}]  # type: ignore[index]
        reply = await api("POST", f"/application-instances/{inst}/sbom", doc)
        assert reply.status == 200 and as_dict(reply.body)["components"] == 2

    with_app(database, scenario)


def test_ac3_non_cycloneDX_invalid_json_and_unsupported_versions_are_422(database: str) -> None:
    async def scenario(api: Api, raw: Callable[[str, bytes], Awaitable[Reply]]) -> None:
        inst = instance_of(await declare(api), "prod")
        path = f"/application-instances/{inst}/sbom"
        assert (await raw(path, b"{not json")).status == 422
        assert (await raw(path, b"[1, 2]")).status == 422
        assert (await api("POST", path, {"bomFormat": "SPDX", "specVersion": "1.6"})).status == 422
        assert (await api("POST", path, bom("pkg:npm/a@1", version="1.4"))).status == 422
        assert (await api("POST", path, {"bomFormat": "CycloneDX"})).status == 422
        assert (await api("POST", path, {**bom(), "components": "x"})).status == 422
        assert (await api("POST", path, {**bom(), "components": [1]})).status == 422
        assert (await api("POST", path, bom("not-a-purl"))).status == 422
        assert (await api("POST", f"/application-instances/{ZERO}/sbom", bom("pkg:npm/a@1"))).status == 404
        assert (await api("POST", path, bom("pkg:npm/a@1"))).status == 200

    with_raw(database, scenario)
    assert scalar(database, "select count(*) from cmdb.ci where attrs ? 'purl'") == 1


# --- AC4: idempotence and removal -----------------------------------------------------------------


def test_ac4_the_same_sbom_twice_changes_nothing_and_a_dropped_component_ends_its_link_in_history(
    database: str,
) -> None:
    async def scenario(api: Api) -> None:
        app = await declare(api)
        inst = instance_of(app, "prod")
        path = f"/application-instances/{inst}/sbom"
        assert (await api("POST", path, bom("pkg:npm/a@1", "pkg:npm/b@2"))).status == 200
        versions = scalar(database, "select count(*) from cmdb.ci_rel_history")
        cis = scalar(database, "select count(*) from cmdb.ci_history")
        again = await api("POST", path, bom("pkg:npm/b@2", "pkg:npm/a@1"))
        assert as_dict(again.body)["linked"] == 0 and as_dict(again.body)["unlinked"] == 0
        assert scalar(database, "select count(*) from cmdb.ci_rel_history") == versions
        assert scalar(database, "select count(*) from cmdb.ci_history") == cis

        dropped = await api("POST", path, bom("pkg:npm/b@2"))
        assert as_dict(dropped.body)["unlinked"] == 1
        assert purls(await get(api, app["id"]), "prod") == ["pkg:npm/b@2"]
        # the ended link is still in history, as a deleted relationship version
        assert (
            scalar(
                database,
                "select count(*) from cmdb.ci_rel_history h "
                "join cmdb.ci s on s.id = (h.snapshot ->> 'target_ci_id')::uuid "
                "where h.op = 'D' and s.attrs ->> 'purl' = 'pkg:npm/a@1'",
            )
            == 1
        )
        # the component coming back is linked again
        back = await api("POST", path, bom("pkg:npm/a@1", "pkg:npm/b@2"))
        assert as_dict(back.body)["linked"] == 1
        assert purls(await get(api, app["id"]), "prod") == ["pkg:npm/a@1", "pkg:npm/b@2"]

    with_app(database, scenario)


def test_ac4_an_sbom_does_not_touch_links_that_are_not_sbom_components(database: str) -> None:
    async def scenario(api: Api) -> None:
        app = await declare(api)
        inst = instance_of(app, "prod")
        db = await make(api, "database_instance", "pg")
        rel = await api("POST", "/relationships", {"rel_type": "depends_on", "source_id": inst, "target_id": db})
        assert rel.status == 201
        assert (await api("POST", f"/application-instances/{inst}/sbom", bom())).status == 200
        got = await api("GET", f"/cis/{inst}/impact")  # the instance still depends on the database
        assert got.status == 200
        assert (
            scalar(
                database,
                "select count(*) from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id "
                "where t.code = 'depends_on' and r.deleted_at is null",
            )
            == 2  # business service -> application, instance -> database
        )

    with_app(database, scenario)


# --- AC5: the application view ---------------------------------------------------------------


def test_ac5_get_application_returns_environments_instances_servers_and_components(database: str) -> None:
    async def scenario(api: Api) -> None:
        app = await declare(api)
        prod = instance_of(app, "prod")
        srv = await make(api, "server", "srv1")
        vm = await make(api, "virtual_machine", "vm1")
        assert (await api("POST", f"/application-instances/{prod}/servers", {"server_ids": [srv, vm]})).status == 200
        assert (await api("POST", f"/application-instances/{prod}/sbom", bom("pkg:npm/a@1"))).status == 200
        got = await get(api, app["id"])
        assert got["name"] == "Payroll" and got["owner"] == "alice" and got["business_criticality"] == 2
        env = env_of(got, "prod")
        assert env["instance"]["id"] == prod  # type: ignore[index]
        assert {(s["name"], s["class"]) for s in env["servers"]} == {("srv1", "server"), ("vm1", "virtual_machine")}  # type: ignore[attr-defined]
        assert [c["purl"] for c in env["components"]] == ["pkg:npm/a@1"]  # type: ignore[attr-defined]
        assert env_of(got, "test")["servers"] == []
        assert (await api("GET", f"/applications/{ZERO}")).status == 404
        assert (await api("GET", f"/applications/{srv}")).status == 404  # not an application
        assert (await api("GET", "/applications/not-a-uuid")).status == 422

    with_app(database, scenario)


# --- Constraint: 5,000 components in under 10 seconds -----------------------------------------------


def test_constraint_an_sbom_of_5000_components_is_recorded_in_under_10_seconds(database: str) -> None:
    async def scenario(api: Api) -> None:
        app = await declare(api, environments=["prod"])
        inst = instance_of(app, "prod")
        path = f"/application-instances/{inst}/sbom"
        doc = bom(*(f"pkg:maven/org.example/lib{n}@1.{n}" for n in range(5000)))
        start = time.perf_counter()
        reply = await api("POST", path, doc)
        elapsed = time.perf_counter() - start
        assert reply.status == 200 and as_dict(reply.body)["linked"] == 5000
        assert elapsed < 10, elapsed
        start = time.perf_counter()
        assert as_dict((await api("POST", path, doc)).body)["linked"] == 0
        assert time.perf_counter() - start < 10
        assert len(env_of(await get(api, app["id"]), "prod")["components"]) == 5000  # type: ignore[arg-type]

    with_app(database, scenario)
