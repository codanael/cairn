"""Class pack: end-user devices (roadmap 3.5, ADR 0025, migration 0029).

PCs, mobile phones, tablets and peripherals are metamodel data. Once an administrator adds the suggested rule, an IMEI
is unique over all organizations; the person who uses a device is a contact with the role `device_user`; software runs
on a PC, so a vulnerable product reaches the PCs too.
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

ACTOR = {"X-Actor": "lena", "X-Change-Reason": "end-user devices pack test"}


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"pack_devices_{time.monotonic_ns()}"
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


def test_ac1_the_classes_attributes_lists_and_role_are_data(database: str) -> None:
    paths = scalar(
        database,
        "select string_agg(code || '=' || path::text || '=' || is_abstract, ',' order by code) from cmdb.ci_class "
        "where code in ('end_user_device', 'pc', 'mobile_phone', 'tablet', 'peripheral')",
    )
    assert isinstance(paths, str)
    assert set(paths.split(",")) == {
        "end_user_device=ci.end_user_device=true",
        "pc=ci.end_user_device.pc=false",
        "mobile_phone=ci.end_user_device.mobile_phone=false",
        "tablet=ci.end_user_device.tablet=false",
        "peripheral=ci.end_user_device.peripheral=false",
    }
    assert scalar(database, "select count(*) from metamodel.history") == 0

    async def scenario(api: Api) -> None:
        attrs = {str(a["code"]): a for a in rows(await api("GET", "/classes/mobile_phone/attributes"))}
        assert attrs["phone_number"]["data_type"] == "phone" and attrs["warranty_end"]["data_type"] == "date"
        pc = {str(a["code"]): a for a in rows(await api("GET", "/classes/pc/attributes"))}
        assert pc["form_factor"]["data_type"] == "lookup"
        await ci(api, "pc-1", "pc", attrs={"form_factor": "laptop", "purchase_date": "2025-03-01"})
        bad = {"class": "mobile_phone", "name": "p", "attrs": {"phone_number": "call me"}}
        refused(await api("POST", "/cis", body=bad, headers=ACTOR), 422)
        roles = json.dumps(ok(await api("GET", "/contact-roles")))
        assert "device_user" in roles and "User of the device" in roles

    run(open_mode(database), scenario)


def test_ac2_with_the_suggested_rule_an_imei_is_unique_over_all_organizations(database: str) -> None:
    async def scenario(api: Api) -> None:
        assert ok(await api("GET", "/uniqueness-rules")) == []  # none is seeded
        rule = {"class": "end_user_device", "identifier_kind": "imei", "scope": "global"}
        ok(await api("POST", "/uniqueness-rules", body=rule, headers=ACTOR), 201)
        await ci(api, "phone-1", "mobile_phone", identifiers=[{"kind": "imei", "value": "350000000000001"}])
        org = as_dict(ok(await api("POST", "/organizations", body={"name": "Other unit"}, headers=ACTOR), 201))
        body = {
            "class": "tablet", "name": "tab-2", "organization_id": org["id"],
            "identifiers": [{"kind": "imei", "value": " 350000000000001 "}],
        }  # fmt: skip
        refused(await api("POST", "/cis", body=body, headers=ACTOR), 409)
        # The rule is on the IMEI only: two devices may share a serial number.
        await ci(api, "pc-1", "pc", identifiers=[{"kind": "serial_number", "value": "AB-123"}])
        await ci(api, "pc-2", "pc", identifiers=[{"kind": "serial_number", "value": "AB-123"}])

    run(open_mode(database), scenario)


def test_ac3_rules_contacts_and_software(database: str) -> None:
    async def scenario(api: Api) -> None:
        office = await ci(api, "office-12", "room")
        pc = await ci(api, "pc-1", "pc")
        printer = await ci(api, "prn-1", "peripheral", attrs={"peripheral_kind": "printer"})
        ok(await link(api, "located_in", pc, office), 201)
        ok(await link(api, "located_in", printer, office), 201)
        ok(await link(api, "cabled_to", pc, printer), 201)
        net = await ci(api, "lan", "subnet", attrs={"network": "10.3.0.0/24"})
        ip = await ci(api, "10.3.0.5", "ip_address", attrs={"address": "10.3.0.5"})
        ok(await link(api, "in_subnet", ip, net), 201)
        ok(await link(api, "assigned_to", ip, printer), 201)
        sw = await ci(api, "browser", "software", attrs={"vendor": "Demo", "version": "1.0"})
        ok(await link(api, "runs_on", sw, pc), 201)
        refused(await link(api, "runs_on", sw, printer), 422, "no rule")
        impact = as_dict(ok(await api("GET", f"/cis/{sw}/dependencies")))
        assert "pc-1" in json.dumps(impact)
        person = as_dict(ok(await api("POST", "/people", body={"name": "Pat Sample"}, headers=ACTOR), 201))
        body = {"party_id": person["id"], "role": "device_user"}
        contact = as_dict(ok(await api("POST", f"/cis/{pc}/contacts", body=body, headers=ACTOR), 201))
        assert contact["role"] == "device_user"

    run(open_mode(database), scenario)


def test_ac4_the_large_seed_has_end_user_devices(postgres: Postgres) -> None:
    name = f"pack_devices_large_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url, large=True) >= 5_000
    counts = as_dict(
        scalar(
            url,
            "select jsonb_object_agg(k.code, n) from (select class_id, count(*) n from cmdb.ci "
            "where name like 'demo-big-%' group by class_id) c join cmdb.ci_class k on k.id = c.class_id",
        )
    )
    assert (counts["pc"], counts["mobile_phone"], counts["peripheral"]) == (20, 10, 4)
    assert scalar(url, "select count(*) from cmdb.ci_identifier where kind = 'imei'") == 10
    assert demo.load(url, large=True) == 0
