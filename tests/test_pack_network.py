"""Class pack: network devices, subnets and IP addresses, inventory only (roadmap 3.5, ADR 0026, migration 0026).

Switches, routers, firewalls and load balancers, subnets and IP addresses are metamodel data. The database keeps an
address inside the network of its subnet, the suggested rules keep a network and an address unique per organization,
and
`GET /cis/{ci_id}/addresses` lists the addresses of a subnet as the caller (read isolation).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import threading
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
from test_tenancy_rls import assert_no_leak, build

ACTOR = {"X-Actor": "lena", "X-Change-Reason": "network pack test"}


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"pack_network_{time.monotonic_ns()}"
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


def test_ac1_the_classes_attributes_and_lists_are_data(database: str) -> None:
    paths = scalar(
        database,
        "select string_agg(code || '=' || path::text || '=' || is_abstract, ',' order by code) from cmdb.ci_class "
        "where code in ('network_device', 'network_switch', 'network_router', 'network_firewall', 'load_balancer', "
        "'subnet', 'ip_address')",
    )
    assert isinstance(paths, str)
    assert {
        "network_device=ci.network_device=true",
        "network_switch=ci.network_device.network_switch=false",
        "network_router=ci.network_device.network_router=false",
        "network_firewall=ci.network_device.network_firewall=false",
        "load_balancer=ci.network_device.load_balancer=false",
        "subnet=ci.subnet=false",
        "ip_address=ci.ip_address=false",
    } == set(paths.split(","))
    assert scalar(database, "select count(*) from metamodel.history") == 0

    async def scenario(api: Api) -> None:
        attrs = {str(a["code"]): a for a in rows(await api("GET", "/classes/network_switch/attributes"))}
        assert {"management_ip", "firmware_version", "network_role", "port_count"} <= set(attrs)
        assert attrs["network_role"]["data_type"] == "lookup"
        subnet = {str(a["code"]): a for a in rows(await api("GET", "/classes/subnet/attributes"))}
        assert subnet["network"]["data_type"] == "cidr" and subnet["network"]["is_required"] is True
        ip = {str(a["code"]): a for a in rows(await api("GET", "/classes/ip_address/attributes"))}
        assert ip["address"]["data_type"] == "ip" and ip["allocation"]["data_type"] == "lookup"
        await ci(api, "sw-1", "network_switch", attrs={"network_role": "access", "management_ip": "10.0.0.2"})
        refused(await api("POST", "/cis", body={"class": "subnet", "name": "no-net"}, headers=ACTOR), 422, "network")
        bad = {"class": "ip_address", "name": "x", "attrs": {"address": "10.0.0.0/24"}}
        refused(await api("POST", "/cis", body=bad, headers=ACTOR), 422)
        refused(
            await api("POST", "/cis", body={"class": "network_device", "name": "x"}, headers=ACTOR), 422, "abstract"
        )

    run(open_mode(database), scenario)


def test_ac2_rules_place_devices_and_link_addresses(database: str) -> None:
    async def scenario(api: Api) -> None:
        room = await ci(api, "room-1", "room")
        sw = await ci(api, "sw-1", "network_switch")
        fw = await ci(api, "fw-1", "network_firewall")
        srv = await ci(api, "srv-1", "server")
        ok(await link(api, "located_in", sw, room), 201)
        ok(await link(api, "cabled_to", srv, sw, source_port="eth0", target_port="Gi1/0/1"), 201)
        ok(await link(api, "cabled_to", sw, fw), 201)
        net = await ci(api, "lan", "subnet", attrs={"network": "10.1.2.0/24"})
        other = await ci(api, "dmz", "subnet", attrs={"network": "10.9.0.0/24"})
        ip = await ci(api, "10.1.2.15", "ip_address", attrs={"address": "10.1.2.15", "allocation": "static"})
        ok(await link(api, "in_subnet", ip, net), 201)
        refused(await link(api, "in_subnet", ip, other), 422)  # one subnet (and not in that network)
        ok(await link(api, "assigned_to", ip, srv), 201)
        refused(await link(api, "assigned_to", ip, sw), 422, "at most 1")  # one item per address
        refused(await link(api, "in_subnet", srv, net), 422, "no rule")
        rules = rows(await api("GET", "/classes/server/relationship-rules"))
        found = {(r["rel_type"], r["direction"], r["other_class"]) for r in rules}
        assert {("assigned_to", "incoming", "ip_address"), ("cabled_to", "outgoing", "network_device")} <= found

    run(open_mode(database), scenario)


def test_ac3_an_address_stays_inside_the_network_of_its_subnet(database: str) -> None:
    async def scenario(api: Api) -> None:
        net = await ci(api, "lan", "subnet", attrs={"network": "10.1.2.0/24"})
        inside = await ci(api, "a", "ip_address", attrs={"address": "10.1.2.15"})
        outside = await ci(api, "b", "ip_address", attrs={"address": "10.1.3.15"})
        v6 = await ci(api, "c", "ip_address", attrs={"address": "fd00::1"})
        ok(await link(api, "in_subnet", inside, net), 201)
        refused(await link(api, "in_subnet", outside, net), 422, "10.1.3.15", "not inside")
        refused(await link(api, "in_subnet", v6, net), 422, "not inside")
        moved = await api("PATCH", f"/cis/{inside}", body={"attrs": {"address": "10.1.9.1"}}, headers=ACTOR)
        refused(moved, 422, "not inside the network 10.1.2.0/24")
        ok(await api("PATCH", f"/cis/{inside}", body={"attrs": {"address": "10.1.2.200"}}, headers=ACTOR))
        shrink = await api("PATCH", f"/cis/{net}", body={"attrs": {"network": "10.1.2.0/25"}}, headers=ACTOR)
        refused(shrink, 422, "1 address(es)", "10.1.2.200")
        ok(await api("PATCH", f"/cis/{net}", body={"attrs": {"network": "10.1.0.0/16"}}, headers=ACTOR))
        ok(await link(api, "in_subnet", outside, net), 201)  # now inside the larger network
        site = await ci(api, "site", "site", attrs={"address": "1 Main Street"})
        ok(await api("PATCH", f"/cis/{site}", body={"attrs": {"address": "2 Main Street"}}, headers=ACTOR))

    run(open_mode(database), scenario)


def test_ac4_the_suggested_rules_keep_networks_and_addresses_unique_per_organization(database: str) -> None:
    async def scenario(api: Api) -> None:
        assert ok(await api("GET", "/uniqueness-rules")) == []  # none is seeded
        for cls, attribute in (("subnet", "network"), ("ip_address", "address")):
            rule = {"class": cls, "attribute": attribute, "scope": "organization"}
            ok(await api("POST", "/uniqueness-rules", body=rule, headers=ACTOR), 201)
        await ci(api, "lan", "subnet", attrs={"network": "10.1.2.0/24"})
        body = {"class": "subnet", "name": "lan-2", "attrs": {"network": "10.1.2.0/24"}}
        refused(await api("POST", "/cis", body=body, headers=ACTOR), 409)
        await ci(api, "a", "ip_address", attrs={"address": "10.1.2.15"})
        body = {"class": "ip_address", "name": "b", "attrs": {"address": "10.1.2.15"}}
        refused(await api("POST", "/cis", body=body, headers=ACTOR), 409)
        org = as_dict(ok(await api("POST", "/organizations", body={"name": "Other unit"}, headers=ACTOR), 201))
        ok(await api("POST", "/cis", body=body | {"organization_id": org["id"]}, headers=ACTOR), 201)

    run(open_mode(database), scenario)


def test_ac5_the_addresses_of_a_subnet_by_address_with_their_item(database: str) -> None:
    async def scenario(api: Api) -> None:
        net = await ci(api, "lan", "subnet", attrs={"network": "10.1.2.0/28"})
        srv = await ci(api, "web01", "server")
        for address, name in (("10.1.2.10", "ten"), ("10.1.2.9", "nine"), ("10.1.2.1", "gateway")):
            ip = await ci(api, name, "ip_address", attrs={"address": address, "allocation": "static"})
            ok(await link(api, "in_subnet", ip, net), 201)
            if name == "nine":
                ok(await link(api, "assigned_to", ip, srv), 201)
        got = as_dict(ok(await api("GET", f"/cis/{net}/addresses")))
        assert got["network"] == "10.1.2.0/28" and got["size"] == 16 and got["used"] == 3
        listed = [as_dict(a) for a in got["addresses"]]  # type: ignore[attr-defined]
        assert [a["address"] for a in listed] == ["10.1.2.1", "10.1.2.9", "10.1.2.10"]  # by address, not as text
        assert listed[1]["assigned_to"] == {"id": srv, "name": "web01", "class": "server"}
        assert listed[0]["assigned_to"] is None and listed[0]["allocation"] == "Static"
        assert listed[0]["lifecycle"] == "active"
        empty = as_dict(ok(await api("GET", f"/cis/{srv}/addresses")))
        assert empty == {"ci_id": srv, "network": None, "size": None, "used": 0, "addresses": []}
        v6 = await ci(api, "v6", "subnet", attrs={"network": "fd00::/64"})
        assert as_dict(ok(await api("GET", f"/cis/{v6}/addresses")))["size"] is None
        assert (await api("GET", "/cis/00000000-0000-0000-0000-000000000001/addresses")).status == 404

    run(open_mode(database), scenario)


def test_ac6_a_unit_sees_only_its_addresses_in_a_shared_subnet(database: str) -> None:
    e = build(database)
    key = TestKey.make("network-key-1")
    admin = token(key, "ada", "admin")
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        async def made(name: str, cls: str, org: str, attrs: dict[str, object]) -> str:
            body = {"class": cls, "name": name, "organization_id": org, "lifecycle": "active", "attrs": attrs}
            return str(as_dict(ok(await api("POST", "/cis", body=body, headers=ACTOR, token=admin), 201))["id"])

        net = await made("shared-lan", "subnet", e.it, {"network": "10.5.0.0/24"})
        mine = await made("alpha-ip", "ip_address", e.retail, {"address": "10.5.0.7"})
        theirs = await made("zeta-ip", "ip_address", e.health, {"address": "10.5.0.8"})
        for ip in (mine, theirs):
            body = {"rel_type": "in_subnet", "source_id": ip, "target_id": net}
            ok(await api("POST", "/relationships", body=body, headers=ACTOR, token=admin), 201)
        reply = await api("GET", f"/cis/{net}/addresses", token=alma)
        assert_no_leak(e, "addresses of a shared subnet", reply)
        got = as_dict(ok(reply))
        assert got["used"] == 1 and [as_dict(a)["name"] for a in got["addresses"]] == ["alpha-ip"]  # type: ignore[attr-defined]
        assert len(as_dict(ok(await api("GET", f"/cis/{net}/addresses", token=admin)))["addresses"]) == 2  # type: ignore[arg-type]
        assert (await api("GET", f"/cis/{theirs}/addresses", token=alma)).status == 404

    run(oidc(database), scenario, FakeIssuer([key]))


def test_ac7_the_large_seed_has_a_network_and_the_list_is_fast(postgres: Postgres) -> None:
    name = f"pack_network_large_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url, large=True) >= 5_000
    devices = scalar(
        url,
        "select count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "
        "where c.name like 'demo-big-%' and k.path <@ 'ci.network_device'::ltree",
    )
    assert devices == 8
    assert scalar(url, "select count(*) from cmdb.ci where name like 'demo-big-net-%'") == 2
    assert scalar(url, "select count(*) from cmdb.ci where name like 'demo-big-ip-%'") == 400
    from cairn.cmdb import store

    with psycopg.connect(url) as conn:
        found = conn.execute(b"select id from cmdb.ci where name = 'demo-big-net-1'").fetchone()
        assert found is not None
        sql = store.SUBNET_ADDRESSES.encode()
        conn.execute(sql, {"id": found[0]}).fetchone()  # warm
        start = time.perf_counter()
        row = conn.execute(sql, {"id": found[0]}).fetchone()
        elapsed_ms = (time.perf_counter() - start) * 1000
        assert row is not None and row[0]["used"] == 200 and row[0]["size"] == 256
        assert elapsed_ms < 500, elapsed_ms
    assert demo.load(url, large=True) == 0


# --- Review: locks, scoped callers, one form (AC9-AC11) --------------------------------------------------------------


def _wait_until_blocked(url: str, pid: int) -> bool:
    """True when backend `pid` waits for a lock (within 5 s)."""
    with psycopg.connect(url, autocommit=True) as watch:
        for _ in range(100):
            row = watch.execute(b"select wait_event_type from pg_stat_activity where pid = %s", (pid,)).fetchone()
            if row is not None and row[0] == "Lock":
                return True
            time.sleep(0.05)
    return False


def _second_while_first(url: str, first: str, first_params: tuple[object, ...], second: str,
                        second_params: tuple[object, ...]) -> tuple[bool, Exception | None]:  # fmt: skip
    """Run `first` in a transaction, then `second` in another one before the first commits. Returns whether the
    second waited for the first, and its error (None when it was committed)."""
    errors: list[Exception] = []
    with psycopg.connect(url) as one, psycopg.connect(url) as two:
        one.execute(b"select cmdb.begin_change('test', 'first')")
        one.execute(first.encode(), first_params)
        two.execute(b"select cmdb.begin_change('test', 'second')")
        pid = two.info.backend_pid

        def act() -> None:
            try:
                two.execute(second.encode(), second_params)
                two.commit()
            except psycopg.Error as error:
                two.rollback()
                errors.append(error)

        worker = threading.Thread(target=act)
        worker.start()
        blocked = _wait_until_blocked(url, pid)
        one.commit()
        worker.join(10)
        assert not worker.is_alive()
    return blocked, errors[0] if errors else None


SHRINK = 'update cmdb.ci set attrs = attrs || \'{"network": "10.1.2.0/25"}\' where id = %s'
LINK = (
    "insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id) "
    "select id, %s, %s from cmdb.rel_type where code = 'in_subnet'"
)


def test_ac9_a_link_and_a_new_address_wait_for_a_smaller_network(database: str) -> None:
    async def scenario(api: Api) -> tuple[str, str, str]:
        net = await ci(api, "lan", "subnet", attrs={"network": "10.1.2.0/24"})
        free = await ci(api, "free", "ip_address", attrs={"address": "10.1.2.200"})
        linked = await ci(api, "linked", "ip_address", attrs={"address": "10.1.2.20"})
        ok(await link(api, "in_subnet", linked, net), 201)
        return net, free, linked

    net, free, linked = run(open_mode(database), scenario)
    # A link of an address that only the old network holds.
    blocked, error = _second_while_first(database, SHRINK, (net,), LINK, (free, net))
    assert blocked, "the link did not wait for the change of the network"
    assert error is not None and "not inside the network 10.1.2.0/25" in str(error), error
    # Back to /24, then a new address that only the old network holds.
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('test', 'back')")
        conn.execute(b'update cmdb.ci set attrs = attrs || \'{"network": "10.1.2.0/24"}\' where id = %s', (net,))
    move = 'update cmdb.ci set attrs = attrs || \'{"address": "10.1.2.210"}\' where id = %s'
    blocked, error = _second_while_first(database, SHRINK, (net,), move, (linked,))
    assert blocked, "the new address did not wait for the change of the network"
    assert error is not None and "not inside the network 10.1.2.0/25" in str(error), error
    # And the other way: a smaller network waits for a link, then counts it.
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('test', 'back')")
        conn.execute(b'update cmdb.ci set attrs = attrs || \'{"network": "10.1.2.0/24"}\' where id = %s', (net,))
    blocked, error = _second_while_first(database, LINK, (free, net), SHRINK, (net,))
    assert blocked, "the change of the network did not wait for the link"
    assert error is not None and "10.1.2.200" in str(error), error


def test_ac10_a_scoped_caller_may_only_make_a_network_larger(database: str) -> None:
    e = build(database)
    key = TestKey.make("network-key-2")
    admin = token(key, "ada", "admin")
    alma = token(key, "alma", "operator")  # networks are infrastructure (ADR 0066)

    async def scenario(api: Api) -> None:
        async def made(name: str, cls: str, org: str, attrs: dict[str, object]) -> str:
            body = {"class": cls, "name": name, "organization_id": org, "lifecycle": "active", "attrs": attrs}
            return str(as_dict(ok(await api("POST", "/cis", body=body, headers=ACTOR, token=admin), 201))["id"])

        net = await made("alpha-lan", "subnet", e.retail, {"network": "10.6.0.0/24"})
        theirs = await made("zeta-ip", "ip_address", e.health, {"address": "10.6.0.200"})
        body = {"rel_type": "in_subnet", "source_id": theirs, "target_id": net}
        ok(await api("POST", "/relationships", body=body, headers=ACTOR, token=admin), 201)
        for smaller in ("10.6.0.0/25", "10.7.0.0/24"):
            reply = await api("PATCH", f"/cis/{net}", body={"attrs": {"network": smaller}}, headers=ACTOR, token=alma)
            refused(reply, 403, "larger")
            assert_no_leak(e, "a smaller network", reply)
            assert "10.6.0.200" not in json.dumps(reply.body)
        larger = {"attrs": {"network": "10.6.0.0/23"}}
        ok(await api("PATCH", f"/cis/{net}", body=larger, headers=ACTOR, token=alma))
        # An administrator reads every address: the check of AC3 names it.
        smaller = {"attrs": {"network": "10.6.0.0/25"}}
        refused(await api("PATCH", f"/cis/{net}", body=smaller, headers=ACTOR, token=admin), 422, "10.6.0.200")
        ok(await api("PATCH", f"/cis/{net}", body={"attrs": {"network": "10.6.0.0/24"}}, headers=ACTOR, token=admin))

    run(oidc(database), scenario, FakeIssuer([key]))


def test_ac11_addresses_and_networks_are_kept_in_one_form(database: str) -> None:
    async def scenario(api: Api) -> None:
        rule = {"class": "ip_address", "attribute": "address", "scope": "organization"}
        ok(await api("POST", "/uniqueness-rules", body=rule, headers=ACTOR), 201)
        net = await ci(api, "v6", "subnet", attrs={"network": "FD00:0::/64", "gateway": "FD00:0:0::FFFF"})
        got = as_dict(ok(await api("GET", f"/cis/{net}")))
        assert got["attrs"] == {"network": "fd00::/64", "gateway": "fd00::ffff"}
        ip = await ci(api, "a", "ip_address", attrs={"address": "FD00:0:0::1"})
        assert as_dict(ok(await api("GET", f"/cis/{ip}")))["attrs"] == {"address": "fd00::1"}
        ok(await link(api, "in_subnet", ip, net), 201)
        body = {"class": "ip_address", "name": "b", "attrs": {"address": "fd00::1"}}
        refused(await api("POST", "/cis", body=body, headers=ACTOR), 409)
        sw = await ci(api, "sw", "network_switch", attrs={"management_ip": "10.0.0.2"})
        assert as_dict(ok(await api("GET", f"/cis/{sw}")))["attrs"] == {"management_ip": "10.0.0.2"}
        ok(await api("PATCH", f"/cis/{ip}", body={"attrs": {"address": "FD00::2"}}, headers=ACTOR))
        assert as_dict(ok(await api("GET", f"/cis/{ip}")))["attrs"] == {"address": "fd00::2"}
        site = await ci(api, "site", "site", attrs={"address": "1 Main Street"})
        assert as_dict(ok(await api("GET", f"/cis/{site}")))["attrs"] == {"address": "1 Main Street"}

    run(open_mode(database), scenario)
