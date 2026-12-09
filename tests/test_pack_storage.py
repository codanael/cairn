"""Class pack: storage (roadmap 3.5, ADR 0025, migration 0027).

Storage arrays, NAS and tape libraries, logical volumes and file shares are metamodel data. A host mounts a volume or
a share (with the mount point and the access as attributes of the relationship), so a failed array impacts the hosts
that use its volumes. A WWN is an identifier; with the suggested rule, it is unique over all organizations.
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

ACTOR = {"X-Actor": "lena", "X-Change-Reason": "storage pack test"}


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"pack_storage_{time.monotonic_ns()}"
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


def test_ac1_the_classes_attributes_and_lists_are_data(database: str) -> None:
    paths = scalar(
        database,
        "select string_agg(code || '=' || path::text || '=' || is_abstract, ',' order by code) from cmdb.ci_class "
        "where code in ('storage_device', 'storage_array', 'nas', 'tape_library', 'logical_volume', 'file_share')",
    )
    assert isinstance(paths, str)
    assert set(paths.split(",")) == {
        "storage_device=ci.storage_device=true",
        "storage_array=ci.storage_device.storage_array=false",
        "nas=ci.storage_device.nas=false",
        "tape_library=ci.storage_device.tape_library=false",
        "logical_volume=ci.logical_volume=false",
        "file_share=ci.file_share=false",
    }
    assert scalar(database, "select count(*) from metamodel.history") == 0

    async def scenario(api: Api) -> None:
        attrs = {str(a["code"]): a for a in rows(await api("GET", "/classes/logical_volume/attributes"))}
        assert {"size_gb", "raid_level", "lun_id"} <= set(attrs) and attrs["raid_level"]["data_type"] == "lookup"
        share = {str(a["code"]): a for a in rows(await api("GET", "/classes/file_share/attributes"))}
        assert share["share_protocol"]["data_type"] == "lookup"
        assert {"capacity_tb", "firmware_version"} <= {
            str(a["code"]) for a in rows(await api("GET", "/classes/nas/attributes"))
        }
        await ci(api, "lun-1", "logical_volume", attrs={"raid_level": "raid6", "size_gb": 512})
        body = {"class": "logical_volume", "name": "x", "attrs": {"raid_level": "raid7"}}
        refused(await api("POST", "/cis", body=body, headers=ACTOR), 422)
        model = as_dict(ok(await api("GET", "/metamodel")))
        types = {str(as_dict(t)["code"]): as_dict(t) for t in model["rel_types"]}  # type: ignore[attr-defined]
        assert types["mounts"]["impact_flows"] == "to_source"
        codes = {str(as_dict(a)["code"]) for a in types["mounts"]["attributes"]}  # type: ignore[attr-defined]
        assert codes == {"mount_point", "access"}

    run(open_mode(database), scenario)


def test_ac2_rules_and_the_attributes_of_a_mount(database: str) -> None:
    async def scenario(api: Api) -> None:
        room = await ci(api, "room", "room")
        san = await ci(api, "san-1", "storage_array")
        nas = await ci(api, "nas-1", "nas")
        lun = await ci(api, "lun-1", "logical_volume")
        share = await ci(api, "share-1", "file_share")
        srv = await ci(api, "srv-1", "server")
        vm = await ci(api, "vm-1", "virtual_machine")
        ok(await link(api, "located_in", san, room), 201)
        ok(await link(api, "contains", san, lun), 201)
        ok(await link(api, "contains", nas, share), 201)
        mount = as_dict(ok(await link(api, "mounts", srv, lun, mount_point="/data", access="read-write"), 201))
        assert mount["attrs"] == {"mount_point": "/data", "access": "read-write"}
        refused(await link(api, "mounts", vm, share, access="write"), 422)  # not a value of the list
        ok(await link(api, "mounts", vm, share, access="read-only"), 201)
        ok(await link(api, "cabled_to", srv, san, source_port="hba0"), 201)
        refused(await link(api, "contains", nas, lun), 422, "no rule")  # a NAS gives shares, not volumes
        refused(await link(api, "mounts", lun, srv), 422, "no rule")
        rules = rows(await api("GET", "/classes/server/relationship-rules"))
        found = {(r["rel_type"], r["direction"], r["other_class"]) for r in rules}
        assert {("mounts", "outgoing", "logical_volume"), ("mounts", "outgoing", "file_share")} <= found

    run(open_mode(database), scenario)


def test_ac3_a_failing_array_impacts_the_hosts_that_mount_its_volumes(database: str) -> None:
    async def scenario(api: Api) -> None:
        san = await ci(api, "san", "storage_array")
        lun = await ci(api, "lun", "logical_volume")
        srv = await ci(api, "db-srv", "server")
        db = await ci(api, "db", "database_instance")
        ok(await link(api, "contains", san, lun), 201)
        ok(await link(api, "mounts", srv, lun, mount_point="/data"), 201)
        ok(await link(api, "runs_on", db, srv), 201)
        impact = as_dict(ok(await api("GET", f"/cis/{san}/impact")))
        hit = {str(as_dict(x)["name"]): as_dict(x) for x in impact["impacted"]}  # type: ignore[attr-defined]
        assert hit["lun"]["via"] == ["contains"]
        assert hit["db-srv"]["via"] == ["contains", "mounts"]
        assert hit["db"]["via"] == ["contains", "mounts", "runs_on"]

    run(open_mode(database), scenario)


def test_ac4_a_wwn_is_an_identifier_and_the_suggested_rule_keeps_it_unique(database: str) -> None:
    async def scenario(api: Api) -> None:
        assert ok(await api("GET", "/uniqueness-rules")) == []  # none is seeded
        rule = {"class": "logical_volume", "identifier_kind": "wwn", "scope": "global"}
        ok(await api("POST", "/uniqueness-rules", body=rule, headers=ACTOR), 201)
        wwn = [{"kind": "wwn", "value": "60:05:08:B4:00:10:6B:AC"}]
        await ci(api, "lun-a", "logical_volume", identifiers=wwn)
        org = as_dict(ok(await api("POST", "/organizations", body={"name": "Other unit"}, headers=ACTOR), 201))
        body = {
            "class": "logical_volume", "name": "lun-b", "organization_id": org["id"],
            "identifiers": [{"kind": "wwn", "value": "60:05:08:b4:00:10:6b:ac"}],
        }  # fmt: skip
        refused(await api("POST", "/cis", body=body, headers=ACTOR), 409)
        kinds = json.dumps(ok(await api("GET", "/identifier-kinds")))
        assert '"wwn"' in kinds

    run(open_mode(database), scenario)


def test_ac5_the_large_seed_has_storage(postgres: Postgres) -> None:
    name = f"pack_storage_large_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url, large=True) >= 5_000
    count = scalar(
        url,
        "select count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id where c.name like 'demo-big-%' "
        "and (k.path <@ 'ci.storage_device'::ltree or k.code in ('logical_volume', 'file_share'))",
    )
    assert count == 54
    mounts = scalar(
        url,
        "select count(*) from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id "
        "where t.code = 'mounts' and r.deleted_at is null and r.attrs ? 'mount_point'",
    )
    assert mounts == 50
    assert scalar(url, "select count(*) from cmdb.ci_identifier where kind = 'wwn'") == 40
    assert demo.load(url, large=True) == 0
