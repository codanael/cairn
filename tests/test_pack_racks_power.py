"""Class pack: racks and power (roadmap 3.5, ADR 0026, migration 0028).

Racks and enclosures are places (under `location`); the position of an item in a rack is an attribute of its
`located_in` relationship, and the database keeps the units inside the rack and free. PDUs and power sources power
devices with `powered_by`, whose providers are alternatives.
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

ACTOR = {"X-Actor": "lena", "X-Change-Reason": "racks pack test"}


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"pack_racks_{time.monotonic_ns()}"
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


def test_ac1_the_classes_attributes_and_types_are_data(database: str) -> None:
    paths = scalar(
        database,
        "select string_agg(code || '=' || path::text || '=' || is_abstract, ',' order by code) from cmdb.ci_class "
        "where code in ('rack', 'enclosure', 'power_device', 'power_source', 'pdu')",
    )
    assert isinstance(paths, str)
    assert set(paths.split(",")) == {
        "rack=ci.location.rack=false",
        "enclosure=ci.location.enclosure=false",
        "power_device=ci.power_device=true",
        "power_source=ci.power_device.power_source=false",
        "pdu=ci.power_device.pdu=false",
    }
    assert scalar(database, "select count(*) from metamodel.history") == 0

    async def scenario(api: Api) -> None:
        rack = {str(a["code"]): a for a in rows(await api("GET", "/classes/rack/attributes"))}
        assert rack["height_u"]["is_required"] is True and rack["height_u"]["data_type"] == "int"
        refused(await api("POST", "/cis", body={"class": "rack", "name": "r"}, headers=ACTOR), 422, "height_u")
        await ci(api, "ups-1", "power_source", attrs={"source_kind": "ups", "capacity_kva": 40})
        model = as_dict(ok(await api("GET", "/metamodel")))
        types = {str(as_dict(t)["code"]): as_dict(t) for t in model["rel_types"]}  # type: ignore[attr-defined]
        assert types["powered_by"]["provider_mode"] == "any_of" and types["powered_by"]["impact_flows"] == "to_source"
        located = {str(as_dict(a)["code"]) for a in types["located_in"]["attributes"]}  # type: ignore[attr-defined]
        assert located == {"position_u", "height_units"}

    run(open_mode(database), scenario)


def test_ac2_racks_nest_in_rooms_and_items_take_free_units(database: str) -> None:
    async def scenario(api: Api) -> None:
        room = await ci(api, "room", "room")
        rack = await ci(api, "rack-1", "rack", attrs={"height_u": 42})
        ok(await link(api, "located_in", rack, room), 201)
        srv = await ci(api, "srv-1", "server")
        rel = as_dict(ok(await link(api, "located_in", srv, rack, position_u=10, height_units=2), 201))
        assert rel["attrs"] == {"position_u": 10, "height_units": 2}
        sw = await ci(api, "sw-1", "network_switch")
        refused(await link(api, "located_in", sw, rack, position_u=11), 422, "units 11 to 11", "srv-1")
        refused(await link(api, "located_in", sw, rack, position_u=42, height_units=2), 422, "outside the rack")
        refused(await link(api, "located_in", sw, rack, position_u=0), 422, "start at 1")
        refused(await link(api, "located_in", sw, rack, height_units=1), 422, "position")
        ok(await link(api, "located_in", sw, rack, position_u=12), 201)  # just above the server
        pdu = await ci(api, "pdu-a", "pdu")
        ok(await link(api, "located_in", pdu, rack), 201)  # no position: on the side
        vm = await ci(api, "vm-1", "virtual_machine")
        refused(await link(api, "located_in", vm, room, position_u=1), 422, "only for an item in a rack")
        # Moving the server to free units, then to taken ones.
        path = f"/relationships/{rel['id']}"
        moved = await api("PATCH", path, body={"attrs": {"position_u": 20}, "row_version": rel["row_version"]},
                          headers=ACTOR)  # fmt: skip
        moved_rel = as_dict(ok(moved))
        back = {"attrs": {"position_u": 11}, "row_version": moved_rel["row_version"]}
        refused(await api("PATCH", path, body=back, headers=ACTOR), 422, "sw-1")
        # A rack cannot get lower than the items it holds.
        refused(await api("PATCH", f"/cis/{rack}", body={"attrs": {"height_u": 20}}, headers=ACTOR), 422, "srv-1")
        ok(await api("PATCH", f"/cis/{rack}", body={"attrs": {"height_u": 21}}, headers=ACTOR))
        # An enclosure goes in a rack and holds blades; the location path follows.
        encl = await ci(api, "encl-1", "enclosure")
        ok(await link(api, "located_in", encl, rack, position_u=1, height_units=8), 201)
        blade = await ci(api, "blade-1", "server")
        ok(await link(api, "located_in", blade, encl), 201)
        got = as_dict(ok(await api("GET", f"/cis/{blade}")))
        assert [as_dict(p)["name"] for p in got["location_path"]] == ["room", "rack-1", "encl-1"]  # type: ignore[attr-defined]
        refused(await link(api, "located_in", rack, encl), 422)

    run(open_mode(database), scenario)


def test_ac3_power_redundancy_and_the_impact_of_a_room(database: str) -> None:
    async def scenario(api: Api) -> None:
        room = await ci(api, "room", "room")
        rack = await ci(api, "rack", "rack", attrs={"height_u": 42})
        ok(await link(api, "located_in", rack, room), 201)
        ups = await ci(api, "ups", "power_source", attrs={"source_kind": "ups"})
        pdu_a, pdu_b = await ci(api, "pdu-a", "pdu"), await ci(api, "pdu-b", "pdu")
        srv = await ci(api, "srv", "server")
        inst = await ci(api, "inst", "application_instance", attrs={"ha_mode": "none"})
        ok(await link(api, "located_in", srv, rack, position_u=1), 201)
        ok(await link(api, "runs_on", inst, srv), 201)
        for pdu in (pdu_a, pdu_b):
            ok(await link(api, "powered_by", pdu, ups), 201)
            ok(await link(api, "powered_by", srv, pdu, outlet="A1"), 201)
        impact = as_dict(ok(await api("GET", f"/cis/{pdu_a}/impact")))
        hit = {str(as_dict(x)["name"]): as_dict(x) for x in impact["impacted"]}  # type: ignore[attr-defined]
        assert hit["srv"]["via"] == ["powered_by"] and hit["srv"]["severity"] == "degraded"  # the other PDU works
        impact = as_dict(ok(await api("GET", f"/cis/{ups}/impact")))
        hit = {str(as_dict(x)["name"]): as_dict(x) for x in impact["impacted"]}  # type: ignore[attr-defined]
        assert hit["srv"]["severity"] == "down"  # both PDUs are down
        impact = as_dict(ok(await api("GET", f"/cis/{room}/impact")))
        hit = {str(as_dict(x)["name"]): as_dict(x) for x in impact["impacted"]}  # type: ignore[attr-defined]
        assert hit["srv"]["via"] == ["located_in", "located_in"]
        assert hit["inst"]["outcome"] == "stops"  # the HA walk goes down through the rack

    run(open_mode(database), scenario)


def test_ac4_the_large_seed_has_racks_and_power(postgres: Postgres) -> None:
    name = f"pack_racks_large_{time.monotonic_ns()}"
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
    assert (counts["rack"], counts["enclosure"], counts["pdu"], counts["power_source"]) == (4, 4, 8, 2)
    placed = scalar(
        url,
        "select count(*) from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id "
        "where t.code = 'located_in' and r.deleted_at is null and r.attrs ? 'position_u'",
    )
    assert placed == 4
    assert demo.load(url, large=True) == 0


# --- Review: locks and hidden items (AC6-AC8) -----------------------------------------------------------------------


def token(key: TestKey, user: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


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


def units(url: str, rack: str) -> str:
    """The units of a rack held in cmdb.rack_unit, as "1,2,3"."""
    with psycopg.connect(url) as conn:
        row = conn.execute(
            b"select coalesce(string_agg(unit::text, ',' order by unit), '') from cmdb.rack_unit where rack_id = %s",
            (rack,),
        ).fetchone()
        assert row is not None
        return str(row[0])


PLACE = (
    "insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id, attrs) "
    "select id, %s, %s, %s::jsonb from cmdb.rel_type where code = 'located_in'"
)
HEIGHT = "update cmdb.ci set attrs = attrs || jsonb_build_object('height_u', %s::int) where id = %s"


def test_ac6_placements_and_a_lower_rack_take_turns(database: str) -> None:
    async def scenario(api: Api) -> tuple[str, list[str]]:
        rack = await ci(api, "rack", "rack", attrs={"height_u": 42})
        return rack, [await ci(api, f"srv-{n}", "server") for n in range(4)]

    rack, srv = run(open_mode(database), scenario)
    # A rack made lower, then a placement above the new height before the first commits: it waits, reads the new
    # height and is refused.
    blocked, error = _second_while_first(database, HEIGHT, (20, rack), PLACE, (srv[0], rack, '{"position_u": 30}'))
    assert blocked, "the placement did not wait for the change of the height"
    assert error is not None and "outside the rack, which has 20 units" in str(error), error
    # Two placements in the same units: the second waits, then is refused.
    blocked, error = _second_while_first(
        database, PLACE, (srv[1], rack, '{"position_u": 10}'), PLACE, (srv[2], rack, '{"position_u": 10}')
    )
    assert blocked, "the second placement did not wait"
    assert error is not None and "units 10 to 10 of the rack are taken by srv-1" in str(error), error
    # A placement, then the rack made lower under it before the first commits: it waits, then is refused.
    blocked, error = _second_while_first(database, PLACE, (srv[3], rack, '{"position_u": 15}'), HEIGHT, (12, rack))
    assert blocked, "the change of the height did not wait for the placement"
    assert error is not None and "srv-3" in str(error), error
    assert units(database, rack) == "10,15"  # srv-1 and srv-3 are placed; the lower rack was refused


def test_ac7_a_scoped_caller_cannot_take_or_cut_off_the_units_of_a_hidden_item(database: str) -> None:
    e = build(database)
    key = TestKey.make("racks-key-1")
    admin = token(key, "ada", "admin")
    alma = token(key, "alma", "operator")  # racks are infrastructure (ADR 0066)

    async def scenario(api: Api) -> None:
        async def made(name: str, cls: str, org: str, attrs: dict[str, object], who: str) -> str:
            body = {"class": cls, "name": name, "organization_id": org, "lifecycle": "active", "attrs": attrs}
            return str(as_dict(ok(await api("POST", "/cis", body=body, headers=ACTOR, token=who), 201))["id"])

        async def place(source: str, target: str, who: str, **attrs: object) -> Answer:
            body = {"rel_type": "located_in", "source_id": source, "target_id": target, "attrs": attrs}
            return await api("POST", "/relationships", body=body, headers=ACTOR, token=who)

        rack = await made("alpha-rack", "rack", e.retail, {"height_u": 42}, admin)
        theirs = await made("zeta-srv", "server", e.health, {}, admin)
        ok(await place(theirs, rack, admin, position_u=30, height_units=2), 201)
        mine = await made("alpha-srv", "server", e.retail, {}, alma)
        reply = await place(mine, rack, alma, position_u=31)
        refused(reply, 422, "units 31 to 31 of the rack are taken")
        assert_no_leak(e, "a unit of a hidden item", reply)
        assert "zeta-srv" not in json.dumps(reply.body)
        lower = await api("PATCH", f"/cis/{rack}", body={"attrs": {"height_u": 20}}, headers=ACTOR, token=alma)
        refused(lower, 422, "units above unit 20 of the rack are taken")
        assert_no_leak(e, "a lower rack", lower)
        ok(await place(mine, rack, alma, position_u=32), 201)
        ok(await api("PATCH", f"/cis/{rack}", body={"attrs": {"height_u": 35}}, headers=ACTOR, token=alma))
        # The administrator reads every item: both are named.
        lower = await api("PATCH", f"/cis/{rack}", body={"attrs": {"height_u": 20}}, headers=ACTOR, token=admin)
        refused(lower, 422, "2 item(s)", "alpha-srv", "zeta-srv")

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select count(*) from cmdb.rack_unit") == 3
    assert scalar(database, "select count(*) from cmdb.rack_unit where rel_id is null") == 0


def test_ac8_the_keys_follow_moves_and_deletes(database: str) -> None:
    async def scenario(api: Api) -> None:
        rack = await ci(api, "rack", "rack", attrs={"height_u": 42})
        other = await ci(api, "rack-2", "rack", attrs={"height_u": 42})
        room = await ci(api, "room", "room")
        srv = await ci(api, "srv", "server")
        rel = as_dict(ok(await link(api, "located_in", srv, rack, position_u=5, height_units=3), 201))
        path = f"/relationships/{rel['id']}"
        rel = as_dict(ok(await api("PATCH", path, body={"attrs": {"position_u": 1}, "row_version": rel["row_version"]},
                                   headers=ACTOR)))  # fmt: skip
        assert units(database, rack) == "1,2,3"
        srv2 = await ci(api, "srv-2", "server")
        ok(await link(api, "located_in", srv2, rack, position_u=4), 201)  # the old units 4 and 5 are free
        ok(await api("DELETE", path, headers=ACTOR), 204)
        assert units(database, rack) == "4"
        ok(await link(api, "located_in", srv, other, position_u=1), 201)
        ok(await api("DELETE", f"/cis/{srv2}", headers=ACTOR), 204)
        assert units(database, rack) == "" and units(database, other) == "1"
        ok(await link(api, "located_in", rack, room), 201)  # no position: no key

    run(open_mode(database), scenario)
