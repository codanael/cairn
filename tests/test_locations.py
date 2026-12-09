"""Locations (roadmap 2.6, ADR 0020, migration 0019): sites, buildings, floors and rooms as CI classes.

Locations stay CIs (ADR 0015): a place that fails impacts what is located in it, at every level. The datacenter is a
kind of location. The tree of places and the location path of a CI are read as the caller, so read isolation
(ADR 0017) hides the places of other organizations.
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

from cairn import migrate
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run
from test_tenancy_rls import CANARY_WORDS, build

ACTOR = {"X-Actor": "lena", "X-Change-Reason": "locations test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("locations-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"locations_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def token(key: TestKey, user: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


def scalar(url: str, statement: str) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(statement.encode()).fetchone()
        assert row is not None
        return row[0]


def ok(reply: Answer, code: int = 200) -> object:
    assert reply.status == code, (reply.status, reply.body)
    return reply.body


def rows(reply: Answer) -> list[dict[str, object]]:
    body = ok(reply)
    assert isinstance(body, list), body
    return [as_dict(x) for x in body]


async def ci(api: Api, name: str, cls: str, **fields: object) -> str:
    body = {"class": cls, "name": name, "lifecycle": "active", **fields}
    return str(as_dict(ok(await api("POST", "/cis", body=body, headers=ACTOR), 201))["id"])


async def link(api: Api, rel: str, source: str, target: str) -> Answer:
    body = {"rel_type": rel, "source_id": source, "target_id": target}
    return await api("POST", "/relationships", body=body, headers=ACTOR)


async def place(api: Api, name: str, cls: str, inside: str | None = None, **fields: object) -> str:
    """A location CI, located in `inside` when given."""
    new = await ci(api, name, cls, **fields)
    if inside is not None:
        ok(await link(api, "located_in", new, inside), 201)
    return new


def path_names(body: object) -> list[object]:
    return [as_dict(p)["name"] for p in as_dict(body)["location_path"]]  # type: ignore[attr-defined]


# --- Classes and attributes ------------------------------------------------------------------------------------------


def test_location_classes_are_data_under_an_abstract_location_and_the_datacenter_is_one(database: str) -> None:
    paths = scalar(
        database,
        "select string_agg(code || '=' || path::text || '=' || is_abstract, ',' order by code) from cmdb.ci_class "
        "where path <@ 'ci.location'::ltree",
    )
    assert isinstance(paths, str)
    found = set(paths.split(","))
    assert {
        "location=ci.location=true",
        "site=ci.location.site=false",
        "building=ci.location.building=false",
        "floor=ci.location.floor=false",
        "room=ci.location.room=false",
        "datacenter=ci.location.datacenter=false",
    } <= found

    async def scenario(api: Api) -> None:
        classes = {str(c["code"]): c for c in rows(await api("GET", "/classes"))}
        assert classes["datacenter"]["parent"] == "location" and classes["location"]["is_abstract"] is True
        attrs = {str(a["code"]): a for a in rows(await api("GET", "/classes/site/attributes"))}
        assert {"address", "postal_code", "city", "country", "latitude", "longitude"} <= set(attrs)
        assert attrs["latitude"]["data_type"] == "decimal"
        assert {"address", "city", "country"} <= {
            str(a["code"]) for a in rows(await api("GET", "/classes/datacenter/attributes"))
        }
        site = await ci(api, "paris", "site", attrs={"city": "Paris", "country": "FR", "latitude": 48.85})
        assert as_dict(ok(await api("GET", f"/cis/{site}")))["attrs"] == {
            "city": "Paris",
            "country": "FR",
            "latitude": 48.85,
        }
        abstract = await api("POST", "/cis", body={"class": "location", "name": "x"}, headers=ACTOR)
        assert abstract.status == 422 and "abstract" in json.dumps(abstract.body)
        wrong = await api(
            "POST", "/cis", body={"class": "room", "name": "r", "attrs": {"city": "Paris"}}, headers=ACTOR
        )
        assert wrong.status == 422  # a room has no address

    run(open_mode(database), scenario)


# --- Relationship rules ----------------------------------------------------------------------------------------------


def test_places_nest_with_located_in_and_a_ci_is_in_one_place_only(database: str) -> None:
    async def scenario(api: Api) -> None:
        site = await place(api, "site-1", "site")
        building = await place(api, "bldg-1", "building", site)
        floor = await place(api, "floor-1", "floor", building, attrs={"level": 2})
        room = await place(api, "room-1", "room", floor)
        dc = await place(api, "dc-1", "datacenter", building)
        hall = await place(api, "hall-1", "room", dc)
        other_room = await place(api, "room-2", "room", building)
        server = await ci(api, "srv-1", "server")
        vm = await ci(api, "vm-1", "virtual_machine")
        ok(await link(api, "located_in", server, room), 201)
        ok(await link(api, "located_in", vm, site), 201)  # a host may be in a place of any level
        ok(await link(api, "located_in", await ci(api, "srv-2", "server"), dc), 201)  # as before migration 0019
        assert (await link(api, "located_in", server, hall)).status == 422  # one place only
        assert (await link(api, "located_in", room, other_room)).status == 422  # one place only, and no rule
        assert (await link(api, "located_in", site, room)).status == 422  # no rule: a site is in nothing
        assert (await link(api, "located_in", building, room)).status == 422
        app = await ci(api, "app-1", "application")
        assert (await link(api, "located_in", app, room)).status == 422  # only hosts and places

        rules = rows(await api("GET", "/classes/server/relationship-rules"))
        found = {(r["rel_type"], r["direction"], r["other_class"]) for r in rules}
        assert {("located_in", "outgoing", "location"), ("located_in", "outgoing", "datacenter")} <= found
        rules = rows(await api("GET", "/classes/room/relationship-rules"))
        found = {(r["rel_type"], r["direction"], r["other_class"]) for r in rules}
        assert {
            ("located_in", "outgoing", "building"),
            ("located_in", "outgoing", "floor"),
            ("located_in", "outgoing", "datacenter"),
            ("located_in", "incoming", "host"),
        } <= found

    run(open_mode(database), scenario)


# --- Impact ----------------------------------------------------------------------------------------------------------


def test_a_failing_site_impacts_the_hosts_in_its_rooms_and_what_runs_on_them(database: str) -> None:
    async def scenario(api: Api) -> None:
        north = await place(api, "north", "site")
        south = await place(api, "south", "site")
        north_room = await place(api, "north-room", "room", await place(api, "north-bldg", "building", north))
        south_dc = await place(api, "south-dc", "datacenter", await place(api, "south-bldg", "building", south))
        south_room = await place(api, "south-room", "room", south_dc)
        n_srv, s_srv = await ci(api, "n-srv", "server"), await ci(api, "s-srv", "server")
        ok(await link(api, "located_in", n_srv, north_room), 201)
        ok(await link(api, "located_in", s_srv, south_room), 201)
        lone = await ci(api, "lone-inst", "application_instance", attrs={"ha_mode": "none"})
        ok(await link(api, "runs_on", lone, n_srv), 201)
        pair = await ci(api, "pair-inst", "application_instance", attrs={"ha_mode": "active_active"})
        ok(await link(api, "runs_on", pair, n_srv), 201)
        ok(await link(api, "runs_on", pair, s_srv), 201)

        impact = as_dict(ok(await api("GET", f"/cis/{north}/impact")))
        hit = {str(as_dict(x)["name"]): as_dict(x) for x in impact["impacted"]}  # type: ignore[attr-defined]
        assert {"north-bldg", "north-room", "n-srv", "lone-inst", "pair-inst"} <= set(hit)
        assert "s-srv" not in hit and "south-room" not in hit
        assert hit["n-srv"]["via"] == ["located_in", "located_in", "located_in"] and hit["n-srv"]["depth"] == 3
        assert hit["n-srv"]["severity"] == "down"
        # The HA outcome knows that the host is lost through the building and the room.
        assert hit["lone-inst"]["outcome"] == "stops"
        assert hit["pair-inst"]["outcome"] == "keeps_working"

        both = as_dict(ok(await api("GET", f"/cis/{north}/impact?also_failing={south}")))
        hit = {str(as_dict(x)["name"]): as_dict(x) for x in both["impacted"]}  # type: ignore[attr-defined]
        assert {"south-dc", "s-srv"} <= set(hit)
        assert hit["pair-inst"]["outcome"] == "stops"

        # A planned room carries no impact, as any non-operational CI.
        ok(await api("PATCH", f"/cis/{north_room}", body={"lifecycle": "planned"}, headers=ACTOR))
        impact = as_dict(ok(await api("GET", f"/cis/{north}/impact")))
        assert "n-srv" not in {as_dict(x)["name"] for x in impact["impacted"]}  # type: ignore[attr-defined]

    run(open_mode(database), scenario)


# --- The tree and the location path ----------------------------------------------------------------------------------


def test_the_location_tree_and_the_location_path_of_a_ci(database: str) -> None:
    async def scenario(api: Api) -> None:
        assert rows(await api("GET", "/locations/tree")) == []
        site = await place(api, "Lyon", "site")
        b = await place(api, "Building B", "building", site)
        a = await place(api, "building a", "building", site)
        room = await place(api, "Room 1", "room", a)
        lone = await place(api, "Annex", "site")
        server = await ci(api, "srv-1", "server")
        ok(await link(api, "located_in", server, room), 201)
        vm = await ci(api, "vm-1", "virtual_machine")
        ok(await link(api, "located_in", vm, room), 201)
        await ci(api, "srv-nowhere", "server")

        tree = rows(await api("GET", "/locations/tree"))
        assert [n["name"] for n in tree] == ["Annex", "Lyon", "building a", "Room 1", "Building B"]  # depth first
        by = {str(n["name"]): n for n in tree}
        assert by["Lyon"] == {
            "id": site, "name": "Lyon", "class": "site", "lifecycle": "active", "parent_id": None, "depth": 0,
            "children": 2, "items": 0,
        }  # fmt: skip
        assert by["Room 1"]["parent_id"] == a and by["Room 1"]["depth"] == 2 and by["Room 1"]["items"] == 2
        assert by["building a"]["children"] == 1 and by["Building B"]["parent_id"] == site
        assert by["Annex"]["children"] == 0 and by["Annex"]["id"] == lone

        got = as_dict(ok(await api("GET", f"/cis/{server}")))
        assert path_names(got) == ["Lyon", "building a", "Room 1"]
        assert as_dict(got["location_path"][0])["class"] == "site"  # type: ignore[index]
        assert path_names(ok(await api("GET", f"/cis/{room}"))) == ["Lyon", "building a"]
        assert path_names(ok(await api("GET", f"/cis/{site}"))) == []
        nowhere = await api("GET", "/cis?q=srv-nowhere")
        nid = str(as_dict(as_dict(ok(nowhere))["items"][0])["id"])  # type: ignore[index]
        assert path_names(ok(await api("GET", f"/cis/{nid}"))) == []
        # Writes answer with the path too.
        patched = ok(await api("PATCH", f"/cis/{server}", body={"name": "srv-1b"}, headers=ACTOR))
        assert path_names(patched) == ["Lyon", "building a", "Room 1"]

        # A deleted place leaves the tree, and its relationships with it.
        ok(await api("DELETE", f"/cis/{b}", headers=ACTOR), 204)
        assert "Building B" not in [n["name"] for n in rows(await api("GET", "/locations/tree"))]
        ok(await api("DELETE", f"/cis/{a}", headers=ACTOR), 204)
        tree = {str(n["name"]): n for n in rows(await api("GET", "/locations/tree"))}
        assert tree["Room 1"]["parent_id"] is None and tree["Room 1"]["depth"] == 0
        assert path_names(ok(await api("GET", f"/cis/{server}"))) == ["Room 1"]

    run(open_mode(database), scenario)


# --- Read isolation --------------------------------------------------------------------------------------------------


def test_locations_follow_read_isolation(database: str, key: TestKey) -> None:
    e = build(database, isolated=False)

    async def setup(api: Api) -> dict[str, str]:
        # Shared places belong to the IT department (shared_read); unit B has a room of its own in the same building,
        # and a building of its own with a shared room in it.
        site = await place(api, "Shared Campus", "site", organization_id=e.it)
        building = await place(api, "Shared Hall", "building", site, organization_id=e.it)
        room = await place(api, "Shared Room", "room", building, organization_id=e.it)
        zeta_room = await place(api, "zeta-room", "room", building, organization_id=e.health)
        zeta_building = await place(api, "zeta-building", "building", site, organization_id=e.health)
        orphan = await place(api, "Shared Annex Room", "room", zeta_building, organization_id=e.it)
        ok(await link(api, "located_in", e.it_esx, room), 201)
        zeta_srv = await ci(api, "zeta-srv", "server", organization_id=e.health)
        ok(await link(api, "located_in", zeta_srv, room), 201)
        zeta_srv2 = await ci(api, "zeta-srv2", "server", organization_id=e.health)
        ok(await link(api, "located_in", zeta_srv2, zeta_room), 201)
        ok(await api("PUT", "/write-scope", body={"checked": True}, headers=ACTOR))
        ok(await api("PUT", "/read-scope", body={"checked": True}, headers=ACTOR))
        return {
            "site": site, "building": building, "room": room, "zeta_room": zeta_room,
            "zeta_building": zeta_building, "orphan": orphan, "zeta_srv": zeta_srv, "zeta_srv2": zeta_srv2,
        }  # fmt: skip

    ids = run(open_mode(database), setup)
    alma = token(key, "alma", "product-owner")
    admin = token(key, "root", "admin")

    async def scenario(api: Api) -> None:
        reply = await api("GET", "/locations/tree", token=alma)
        text = json.dumps(reply.body).lower()
        for word in [*CANARY_WORDS, ids["zeta_room"], ids["zeta_building"], ids["zeta_srv"], ids["zeta_srv2"]]:
            assert word not in text, word
        tree = {str(n["name"]): n for n in rows(reply)}
        assert {"Shared Campus", "Shared Hall", "Shared Room", "Shared Annex Room"} <= set(tree)
        assert tree["Shared Hall"]["children"] == 1  # the room of unit B is not counted
        assert tree["Shared Room"]["items"] == 1  # it-esx, not the server of unit B
        assert tree["Shared Annex Room"]["parent_id"] is None  # its building is hidden: a root

        host = as_dict(ok(await api("GET", f"/cis/{e.it_esx}", token=alma)))
        assert path_names(host) == ["Shared Campus", "Shared Hall", "Shared Room"]
        annex = as_dict(ok(await api("GET", f"/cis/{ids['orphan']}", token=alma)))
        assert path_names(annex) == []  # the path stops below a hidden place
        assert (await api("GET", f"/cis/{ids['zeta_room']}", token=alma)).status == 404

        # The impact of the shared site counts what it hides.
        impact = as_dict(ok(await api("GET", f"/cis/{ids['site']}/impact", token=alma)))
        names = {as_dict(x)["name"] for x in impact["impacted"]}  # type: ignore[attr-defined]
        assert {"Shared Hall", "Shared Room", "it-esx"} <= names
        assert not any("zeta" in str(n) for n in names) and int(str(impact["hidden"])) >= 4

        everything = {str(n["name"]): n for n in rows(await api("GET", "/locations/tree", token=admin))}
        assert {"zeta-room", "zeta-building"} <= set(everything)
        assert everything["Shared Hall"]["children"] == 2 and everything["Shared Room"]["items"] == 2
        assert everything["Shared Annex Room"]["parent_id"] == ids["zeta_building"]

    run(oidc(database), scenario, FakeIssuer([key]))
