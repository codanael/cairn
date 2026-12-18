"""Class pack: database schemas (roadmap 3.5, ADR 0026, migration 0025).

A database schema is a class of its own: it runs on a database instance, and applications and their instances depend
on it, so the impact of an instance reaches the applications through their schemas. Product owners have on schemas the
rights they have on database instances.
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
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run

ACTOR = {"X-Actor": "lena", "X-Change-Reason": "database schemas pack test"}


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"pack_schemas_{time.monotonic_ns()}"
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


def token(key: TestKey, user: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


def test_ac1_the_class_and_its_attributes_are_data(database: str) -> None:
    path = scalar(database, "select path::text from cmdb.ci_class where code = 'database_schema'")
    assert path == "ci.database_schema"
    assert scalar(database, "select count(*) from metamodel.history") == 0

    async def scenario(api: Api) -> None:
        attrs = {str(a["code"]): a for a in rows(await api("GET", "/classes/database_schema/attributes"))}
        assert {"size_mb", "character_set", "schema_account"} <= set(attrs)
        assert attrs["size_mb"]["data_type"] == "int"
        made = await ci(api, "billing", "database_schema", attrs={"size_mb": 2048, "character_set": "UTF8"})
        assert as_dict(ok(await api("GET", f"/cis/{made}")))["attrs"] == {"size_mb": 2048, "character_set": "UTF8"}
        body = {"class": "database_schema", "name": "bad", "attrs": {"size_mb": "big"}}
        refused(await api("POST", "/cis", body=body, headers=ACTOR), 422)

    run(open_mode(database), scenario)


def test_ac2_a_schema_runs_on_one_instance_and_applications_depend_on_it(database: str) -> None:
    async def scenario(api: Api) -> None:
        db1 = await ci(api, "pg-1", "database_instance")
        db2 = await ci(api, "pg-2", "database_instance")
        schema = await ci(api, "billing", "database_schema")
        ok(await link(api, "runs_on", schema, db1), 201)
        refused(await link(api, "runs_on", schema, db2), 422, "at most 1")
        app = await ci(api, "billing-app", "application")
        inst = await ci(api, "billing-prod", "application_instance")
        ok(await link(api, "depends_on", app, schema), 201)
        ok(await link(api, "depends_on", inst, schema), 201)
        flow = as_dict(ok(await link(api, "data_flow", inst, schema, protocol="tcp", port=5432), 201))
        assert flow["attrs"] == {"protocol": "tcp", "port": 5432}
        srv = await ci(api, "srv", "server")
        refused(await link(api, "runs_on", schema, srv), 422, "no rule")
        rules = rows(await api("GET", "/classes/database_instance/relationship-rules"))
        found = {(r["rel_type"], r["direction"], r["other_class"]) for r in rules}
        assert ("runs_on", "incoming", "database_schema") in found
        rels = json.dumps(ok(await api("GET", f"/cis/{db1}/relationships")))
        assert "billing" in rels

    run(open_mode(database), scenario)


def test_ac3_a_failing_instance_impacts_the_applications_through_their_schemas(database: str) -> None:
    async def scenario(api: Api) -> None:
        db = await ci(api, "pg", "database_instance")
        schema = await ci(api, "sales", "database_schema")
        app = await ci(api, "sales-app", "application")
        svc = await ci(api, "sales-svc", "business_service")
        ok(await link(api, "runs_on", schema, db), 201)
        ok(await link(api, "depends_on", app, schema), 201)
        ok(await link(api, "depends_on", svc, app), 201)
        impact = as_dict(ok(await api("GET", f"/cis/{db}/impact")))
        hit = {str(as_dict(x)["name"]): as_dict(x) for x in impact["impacted"]}  # type: ignore[attr-defined]
        assert hit["sales"]["via"] == ["runs_on"]
        assert hit["sales-svc"]["via"] == ["runs_on", "depends_on", "depends_on"]
        deps = json.dumps(ok(await api("GET", f"/cis/{app}/dependencies")))
        assert "sales" in deps and "pg" in deps

    run(open_mode(database), scenario)


def test_ac4_product_owners_manage_schemas_as_database_instances(database: str) -> None:
    key = TestKey.make("schemas-key-1")
    po = token(key, "pia", "product-owner")

    async def scenario(api: Api) -> None:
        matrix = as_dict(ok(await api("GET", "/rights", token=token(key, "admin", "admin"))))
        mine = {
            str(as_dict(r)["action"])
            for r in matrix["rules"]  # type: ignore[attr-defined]
            if as_dict(r)["role"] == "product-owner" and as_dict(r)["class"] == "database_schema"
        }
        assert mine == {"create", "update", "delete", "link", "import"}  # import too since ADR 0066
        body = {"class": "database_schema", "name": "mine", "lifecycle": "active"}
        made = as_dict(ok(await api("POST", "/cis", body=body, headers=ACTOR, token=po), 201))
        ok(await api("DELETE", f"/cis/{made['id']}", headers=ACTOR, token=po), 204)
        srv = {"class": "server", "name": "srv", "lifecycle": "active"}
        # (ADR 0066: product owners no longer create servers; an importer does.)
        importer = token(key, "ivo", "importer")
        server = as_dict(ok(await api("POST", "/cis", body=srv, headers=ACTOR, token=importer), 201))
        refused(await api("DELETE", f"/cis/{server['id']}", headers=ACTOR, token=po), 403)

    run(oidc(database), scenario, FakeIssuer([key]))


def test_ac5_the_large_seed_has_schemas(postgres: Postgres) -> None:
    name = f"pack_schemas_large_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url, large=True) >= 5_000
    assert scalar(url, "select count(*) from cmdb.ci where name like 'demo-big-sch-%'") == 100
    used = scalar(
        url,
        "select count(*) from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id "
        "join cmdb.ci g on g.id = r.target_ci_id "
        "where t.code = 'depends_on' and r.deleted_at is null and g.name like 'demo-big-sch-%'",
    )
    assert used == 100
    assert demo.load(url, large=True) == 0
