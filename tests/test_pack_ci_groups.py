"""Class pack: CI groups (roadmap 3.5, ADR 0026, migration 0030).

A CI group is a class of its own: any CI may be in any number of groups through the relationship type `in_group`, and
a group may be in another group. Being in a group carries no impact: the impact of a member does not reach the group
or the other members. Product owners may delete groups.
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

ACTOR = {"X-Actor": "lena", "X-Change-Reason": "CI groups pack test"}


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"pack_groups_{time.monotonic_ns()}"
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


def test_ac1_the_class_its_attributes_and_the_relationship_type_are_data(database: str) -> None:
    assert scalar(database, "select path::text from cmdb.ci_class where code = 'ci_group'") == "ci.ci_group"
    assert scalar(database, "select impact_flows from cmdb.rel_type where code = 'in_group'") == "none"
    assert scalar(database, "select count(*) from metamodel.history") == 0

    async def scenario(api: Api) -> None:
        attrs = {str(a["code"]): a for a in rows(await api("GET", "/classes/ci_group/attributes"))}
        assert attrs["group_kind"]["data_type"] == "lookup" and attrs["purpose"]["data_type"] == "text"
        await ci(api, "patch-1", "ci_group", attrs={"group_kind": "patch_group", "purpose": "Wave 1"})
        bad = {"class": "ci_group", "name": "g", "attrs": {"group_kind": "fan_club"}}
        refused(await api("POST", "/cis", body=bad, headers=ACTOR), 422)

    run(open_mode(database), scenario)


def test_ac2_any_ci_is_in_any_number_of_groups(database: str) -> None:
    async def scenario(api: Api) -> None:
        wave = await ci(api, "patch-1", "ci_group")
        landscape = await ci(api, "billing", "ci_group")
        vm = await ci(api, "vm-1", "virtual_machine")
        app = await ci(api, "billing-app", "application")
        ok(await link(api, "in_group", vm, wave), 201)
        ok(await link(api, "in_group", vm, landscape), 201)
        ok(await link(api, "in_group", app, landscape), 201)
        ok(await link(api, "in_group", wave, landscape), 201)  # a group in a group
        refused(await link(api, "in_group", vm, app), 422, "no rule")
        refused(await link(api, "in_group", wave, wave), 422, "two different CIs")
        rels = rows(await api("GET", f"/cis/{landscape}/relationships"))
        incoming = [r for r in rels if r["rel_type"] == "in_group" and r["direction"] == "incoming"]
        members = {as_dict(r["ci"])["name"] for r in incoming}
        assert members == {"vm-1", "billing-app", "patch-1"}
        mine = [r for r in rows(await api("GET", f"/cis/{vm}/relationships")) if r["rel_type"] == "in_group"]
        assert {r["label"] for r in mine} == {"is in group"}

    run(open_mode(database), scenario)


def test_ac3_being_in_a_group_carries_no_impact(database: str) -> None:
    async def scenario(api: Api) -> None:
        group = await ci(api, "patch-1", "ci_group")
        vm = await ci(api, "vm-1", "virtual_machine")
        other = await ci(api, "vm-2", "virtual_machine")
        ok(await link(api, "in_group", vm, group), 201)
        ok(await link(api, "in_group", other, group), 201)
        impact = json.dumps(ok(await api("GET", f"/cis/{vm}/impact")))
        assert "patch-1" not in impact and "vm-2" not in impact
        deps = json.dumps(ok(await api("GET", f"/cis/{group}/dependencies")))
        assert "vm-1" not in deps

    run(open_mode(database), scenario)


def test_ac4_product_owners_delete_groups(database: str) -> None:
    key = TestKey.make("groups-key-1")
    po = token(key, "pia", "product-owner")

    async def scenario(api: Api) -> None:
        matrix = as_dict(ok(await api("GET", "/rights", token=token(key, "admin", "admin"))))
        mine = {
            str(as_dict(r)["action"])
            for r in matrix["rules"]  # type: ignore[attr-defined]
            if as_dict(r)["role"] == "product-owner" and as_dict(r)["class"] == "ci_group"
        }
        assert "delete" in mine
        body = {"class": "ci_group", "name": "mine", "lifecycle": "active"}
        made = as_dict(ok(await api("POST", "/cis", body=body, headers=ACTOR, token=po), 201))
        machine = {"class": "virtual_machine", "name": "v"}
        # (ADR 0066: product owners no longer create machines; an operator does.)
        operator = token(key, "olaf", "operator")
        vm = as_dict(ok(await api("POST", "/cis", body=machine, headers=ACTOR, token=operator), 201))
        rel = {"rel_type": "in_group", "source_id": vm["id"], "target_id": made["id"], "attrs": {}}
        ok(await api("POST", "/relationships", body=rel, headers=ACTOR, token=po), 201)
        ok(await api("DELETE", f"/cis/{made['id']}", headers=ACTOR, token=po), 204)
        refused(await api("DELETE", f"/cis/{vm['id']}", headers=ACTOR, token=po), 403)

    run(oidc(database), scenario, FakeIssuer([key]))


def test_ac5_the_large_seed_has_groups(postgres: Postgres) -> None:
    name = f"pack_groups_large_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url, large=True) >= 5_000
    sizes = as_dict(
        scalar(
            url,
            "select jsonb_object_agg(g.name, n) from (select r.target_ci_id, count(*) n from cmdb.ci_rel r "
            "join cmdb.rel_type t on t.id = r.rel_type_id where t.code = 'in_group' and r.deleted_at is null "
            "group by r.target_ci_id) m join cmdb.ci g on g.id = m.target_ci_id",
        )
    )
    assert sizes == {
        "demo-big-patch-1": 100, "demo-big-patch-2": 100, "demo-big-patch-3": 100, "demo-big-patch-4": 100,
        "demo-big-landscape-billing": 11,
    }  # fmt: skip
    assert demo.load(url, large=True) == 0
