"""Phase 6, step 2: links, contacts and identifiers in filters (roadmap 6.1, ADR 0053, migration 0057).

- A link test (`rel`, `direction`, `where`, `link`, `count`) finds items by their relationships, nested 3 levels deep:
  "servers that run an application owned by team X" on the demo estate; "applications with no instance" with `not`.
- A contact test (`contact`, `party`, `members`) and the fields `identifier:<kind>` (compared normalized).
- A scoped caller: a link, a contact or an identifier of another unit never matches, is never counted, and nothing
  about it is in the answer (items, totals, sort order, cells, errors).
- The hostile set of design section 2.8 for every new position: relationship type codes, directions, counts,
  contact roles, parties, identifier kinds, link filters and nested link groups.
- Cost guards for nested links, and plans on the large seed as the owner and as a scoped caller.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from cairn import demo, migrate
from cairn.config import Settings
from plan_work import blocks
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import assert_no_leak, build, token

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "filter links test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("filter-links-key-1")


def _fresh(postgres: Postgres, prefix: str) -> str:
    name = f"{prefix}_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    return url


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, reply.body
    return as_dict(reply.body)


def _ids(url: str, query: str) -> dict[str, str]:
    """Name (or external id) to id, from a query that returns both."""
    with psycopg.connect(url) as conn:
        return {str(n): str(i) for n, i in conn.execute(query.encode()).fetchall()}


async def search(api: Api, query: dict[str, object], token: str | None = None, **page: object) -> Answer:
    return await api("POST", "/search/cis", body={"query": query, **page}, token=token)


def _names(page: dict[str, object]) -> list[str]:
    return [str(as_dict(as_dict(i)["cells"])["name"]) for i in page["items"]]  # type: ignore[attr-defined]


async def found(api: Api, cls: str | None, where: dict[str, object], token: str | None = None) -> set[str]:
    query: dict[str, object] = {"where": where, "columns": ["name"]}
    if cls:
        query["class"] = cls
    reply = await search(api, query, token, limit=200)
    assert reply.status == 200, (where, reply.body)
    page = as_dict(reply.body)
    names = _names(page)
    assert page["total"] == len(names), page
    return set(names)


# --- The demo estate, with a few more facts ---------------------------------------------------------------------------


@dataclass
class Demo:
    url: str
    ci: dict[str, str]
    party: dict[str, str]


def _demo(url: str) -> Demo:
    assert demo.load(url) > 0
    ci = _ids(url, "select name, id from cmdb.ci where deleted_at is null")
    party = _ids(url, "select external_id, id from party.party where external_id is not null")

    async def scenario(api: Api) -> None:
        # An application with no instance.
        body = {"class": "application", "name": "demo-app-lonely", "organization_id": party["demo-org-finance"]}
        ci["demo-app-lonely"] = str(ok(await api("POST", "/cis", body=body, headers=ACTOR), 201)["id"])
        # Identifiers of the hosts (ADR 0024): host names as written, normalized by the kind.
        for name, kind, value in [
            ("demo-esx-01", "hostname", "Demo-ESX-01.Demo.Invalid."),
            ("demo-esx-01", "serial_number", "sn-0001-a"),
            ("demo-esx-02", "serial_number", "SN-0002-B"),
            ("demo-esx-02", "mac_address", "AA-BB-CC-00-11-22"),
            ("demo-esx-03", "serial_number", "SN-50%_X"),
        ]:
            reply = await api("POST", f"/cis/{ci[name]}/identifiers", body={"kind": kind, "value": value},
                              headers=ACTOR)  # fmt: skip
            ok(reply, 201)
        # Attributes of a relationship (ADR 0025) on depends_on, and two links that carry them.
        for attr in ({"code": "t_tier", "label": "Tier", "data_type": "enum", "enum_values": ["gold", "silver"]},
                     {"code": "t_weight", "label": "Weight", "data_type": "int"}):  # fmt: skip
            ok(await api("POST", "/metamodel/rel-types/depends_on/attributes", body=attr, headers=ACTOR), 201)
        for source, target, attrs in [
            ("demo-svc-customer-portal", "demo-app-portal-prod", {"t_tier": "gold", "t_weight": 5}),
            ("demo-svc-invoicing", "demo-app-billing-prod", {"t_tier": "silver", "t_weight": 1}),
        ]:
            body = {"rel_type": "depends_on", "source_id": ci[source], "target_id": ci[target], "attrs": attrs}
            ok(await api("POST", "/relationships", body=body, headers=ACTOR), 201)
        # A symmetric link between two hosts.
        body = {"rel_type": "connected_to", "source_id": ci["demo-esx-01"], "target_id": ci["demo-esx-02"]}
        ok(await api("POST", "/relationships", body=body, headers=ACTOR), 201)

    run(Settings(database_url=url), scenario)
    return Demo(url, ci, party)


@pytest.fixture(scope="module")
def estate(postgres: Postgres) -> Iterator[Demo]:
    yield _demo(_fresh(postgres, "filter_links"))


def _owned_by(party: str, members: bool = True) -> dict[str, object]:
    """Servers that run an application owned by `party`: server <- VM <- application instance <- application."""
    contact: dict[str, object] = {"contact": "owner", "party": party, "members": members}
    return {"rel": "runs_on", "direction": "in", "where":
            {"rel": "runs_on", "direction": "in", "where":
             {"rel": "contains", "direction": "in", "where": contact}}}  # fmt: skip


# --- AC1: servers that run an application owned by team X ------------------------------------------------------------


def test_ac1_servers_that_run_an_application_owned_by_team_x(estate: Demo) -> None:
    e = estate
    billing, portal, cleo = (
        e.party["demo-team-billing"],
        e.party["demo-team-portal"],
        e.party["demo-person-cleo.placeholder"],
    )

    async def scenario(api: Api) -> None:
        # demo-app-portal is owned by Finn, lead of the Portal team: its instance runs on the VMs portal-01 (on
        # esx-02) and portal-02 (on esx-04).
        assert await found(api, "server", _owned_by(portal)) == {"demo-esx-02", "demo-esx-04"}
        # Without `members`, the team itself must be the owner: it is not.
        assert await found(api, "server", _owned_by(portal, members=False)) == set()
        # demo-app-billing is owned by Cleo. Its instances run on the VMs billing-01 (on esx-01), billing-02 (on
        # esx-03) and crm-01 (on esx-01).
        assert await found(api, "server", _owned_by(cleo, members=False)) == {"demo-esx-01", "demo-esx-03"}
        # The Billing team has Cleo and Finn: the hosts of both applications.
        assert await found(api, "server", _owned_by(billing)) == {
            "demo-esx-01", "demo-esx-02", "demo-esx-03", "demo-esx-04"}  # fmt: skip
        # The query of the design, with a column filter, columns and a sort.
        query = {
            "v": 1, "class": "server",
            "where": {"and": [{"field": "lifecycle", "op": "eq", "value": "active"}, _owned_by(portal)]},
            "columns": ["name", "organization", "attr:os_family", "eol_status"],
            "sort": [{"field": "name", "dir": "desc"}],
        }  # fmt: skip
        page = ok(await search(api, query))
        assert _names(page) == ["demo-esx-04", "demo-esx-02"] and page["total"] == 2
        cells = as_dict(as_dict(page["items"][0])["cells"])  # type: ignore[index]
        assert cells["attr:os_family"] == "linux" and as_dict(cells["organization"])["name"] == "Demo Infrastructure"
        # Two levels: VMs that run an instance of an application owned by Cleo.
        vms = {"rel": "runs_on", "direction": "in", "where":
               {"rel": "contains", "direction": "in", "where": {"contact": "owner", "party": cleo}}}  # fmt: skip
        assert await found(api, "virtual_machine", vms) == {
            "demo-vm-billing-01", "demo-vm-billing-02", "demo-vm-crm-01"}  # fmt: skip
        # `out`: the instances that run on a host with the OS family windows (VMs of the CRM).
        on_windows = {"rel": "runs_on", "direction": "out",
                      "where": {"field": "attr:os_family", "op": "eq", "value": "windows"}}  # fmt: skip
        assert await found(api, "application_instance", on_windows) == {"demo-app-billing-test", "demo-app-crm-prod"}

    run(Settings(database_url=e.url), scenario)


# --- AC2: applications with no instance, and counts -------------------------------------------------------------------


def test_ac2_applications_with_no_instance_with_not_and_with_count(estate: Demo) -> None:
    async def scenario(api: Api) -> None:
        has_instance = {"rel": "contains", "direction": "out"}
        assert await found(api, "application", {"not": has_instance}) == {"demo-app-lonely"}
        assert await found(api, "application", has_instance) == {"demo-app-billing", "demo-app-portal", "demo-app-crm"}
        none = {"rel": "contains", "direction": "out", "count": {"op": "eq", "value": 0}}
        assert await found(api, "application", none) == {"demo-app-lonely"}
        two = {"rel": "contains", "direction": "out", "count": {"op": "ge", "value": 2}}
        assert await found(api, "application", two) == {"demo-app-billing"}
        # The count counts the relationships whose other end matches `where`.
        prod = {"rel": "contains", "direction": "out", "count": {"op": "eq", "value": 1},
                "where": {"field": "attr:environment", "op": "eq", "value": "production"}}  # fmt: skip
        assert await found(api, "application", prod) == {"demo-app-billing", "demo-app-portal", "demo-app-crm"}
        for op, value, expected in [("ne", 1, {"demo-app-billing", "demo-app-lonely"}), ("lt", 1, {"demo-app-lonely"}),
                                    ("le", 1, {"demo-app-portal", "demo-app-crm", "demo-app-lonely"}),
                                    ("gt", 1, {"demo-app-billing"})]:  # fmt: skip
            test = {"rel": "contains", "direction": "out", "count": {"op": op, "value": value}}
            assert await found(api, "application", test) == expected, op
        # Hosts with many guests: esx-01 and esx-03 host 2 VMs each.
        busy = {"rel": "runs_on", "direction": "in", "count": {"op": "ge", "value": 2}}
        assert await found(api, "server", busy) >= {"demo-esx-01", "demo-esx-03"}
        assert "demo-esx-02" not in await found(api, "server", busy)

    run(Settings(database_url=estate.url), scenario)


def test_link_attributes_symmetric_types_and_no_class(estate: Demo) -> None:
    async def scenario(api: Api) -> None:
        gold = {"rel": "depends_on", "direction": "out", "link": {"field": "attr:t_tier", "op": "eq", "value": "gold"}}
        assert await found(api, "business_service", gold) == {"demo-svc-customer-portal"}
        heavy = {"rel": "depends_on", "direction": "out", "link": {"or": [
            {"field": "attr:t_weight", "op": "ge", "value": 3}, {"not": {"field": "attr:t_tier", "op": "is_set"}}]},
            "where": {"field": "class", "op": "eq", "value": "application_instance"}}  # fmt: skip
        assert await found(api, "business_service", heavy) == {"demo-svc-customer-portal"}
        # Through the other end: the instances a gold link points to.
        gold_in = {"rel": "depends_on", "direction": "in", "link": {"field": "attr:t_tier", "op": "in",
                                                                    "value": ["gold"]}}  # fmt: skip
        assert await found(api, None, gold_in) == {"demo-app-portal-prod"}
        # A symmetric type needs no direction and looks at both ends.
        linked = {"rel": "connected_to"}
        assert await found(api, "server", linked) == {"demo-esx-01", "demo-esx-02"}
        both = {
            "rel": "connected_to",
            "direction": "in",
            "where": {"field": "name", "op": "eq", "value": "demo-esx-01"},
        }
        assert await found(api, "server", both) == {"demo-esx-02"}
        assert await found(api, "server", {"rel": "connected_to", "count": {"op": "eq", "value": 1}}) == {
            "demo-esx-01", "demo-esx-02"}  # fmt: skip
        # Without a class, the attributes of `where` are those of the classes the type allows at the other end.
        env = {"rel": "runs_on", "direction": "in", "where": {"field": "attr:environment", "op": "eq", "value": "test"}}
        assert await found(api, None, env) == {"demo-vm-crm-01"}

    run(Settings(database_url=estate.url), scenario)


def test_contact_tests(estate: Demo) -> None:
    e = estate
    linux, dan = e.party["demo-team-linux"], e.party["demo-person-dan.testcase"]

    async def scenario(api: Api) -> None:
        assert await found(api, "application", {"contact": "owner"}) == {"demo-app-billing", "demo-app-portal"}
        assert await found(api, None, {"contact": "support_team", "party": linux}) == {"demo-esx-01", "demo-esx-02"}
        # `members` finds the items of a person of the team; Dan himself is no contact of anything.
        assert await found(api, None, {"contact": "support_team", "party": dan}) == set()
        assert await found(api, None, {"contact": "support_team", "party": linux, "members": True}) == {
            "demo-esx-01", "demo-esx-02"}  # fmt: skip
        no_owner = await found(api, "application", {"not": {"contact": "owner"}})
        assert no_owner == {"demo-app-crm", "demo-app-lonely"}
        assert await found(api, "application", {"contact": "security_contact"}) == set()

    run(Settings(database_url=e.url), scenario)


def test_identifier_fields_compare_the_normalized_value(estate: Demo) -> None:
    async def scenario(api: Api) -> None:
        def test(kind: str, op: str, value: object) -> dict[str, object]:
            return {"field": f"identifier:{kind}", "op": op, "value": value}

        assert await found(api, "server", test("hostname", "eq", "demo-esx-01.demo.invalid")) == {"demo-esx-01"}
        assert await found(api, "server", test("hostname", "eq", "DEMO-ESX-01.demo.invalid.")) == {"demo-esx-01"}
        assert await found(api, "server", test("serial_number", "eq", "SN-0001-A")) == {"demo-esx-01"}
        assert await found(api, "server", test("serial_number", "in", ["sn-0002-b", "x"])) == {"demo-esx-02"}
        assert await found(api, "server", test("mac_address", "eq", "aa:bb:cc:00:11:22")) == {"demo-esx-02"}
        assert await found(api, "server", test("serial_number", "contains", "000")) == {"demo-esx-01", "demo-esx-02"}
        assert await found(api, "server", test("serial_number", "starts_with", "sn-0002")) == {"demo-esx-02"}
        assert await found(api, "server", test("serial_number", "ends_with", "1-a")) == {"demo-esx-01"}
        # `%` and `_` are plain characters.
        assert await found(api, "server", test("serial_number", "contains", "%_")) == {"demo-esx-03"}
        assert await found(api, "server", test("serial_number", "contains", "_")) == {"demo-esx-03"}
        is_set = await found(api, "server", test("serial_number", "is_set", True))
        assert is_set == {"demo-esx-01", "demo-esx-02", "demo-esx-03"}
        assert "demo-esx-04" in await found(api, "server", test("serial_number", "is_set", False))
        # `ne`: no identifier of the kind equals the value (an item without one too).
        ne = await found(api, "server", test("serial_number", "ne", "SN-0001-A"))
        assert "demo-esx-01" not in ne and {"demo-esx-02", "demo-esx-04"} <= ne
        assert "demo-esx-01" in await found(api, "server", {"not": test("serial_number", "eq", "SN-0002-B")})
        # A column (the values as written) and a sort key (the smallest normalized value, empty values last).
        query = {"class": "server", "columns": ["name", "identifier:serial_number"],
                 "sort": [{"field": "identifier:serial_number", "dir": "desc"}]}  # fmt: skip
        page = ok(await search(api, query, limit=200))
        assert page["columns"] == ["name", "identifier:serial_number"]
        names = _names(page)
        assert names[:3] == ["demo-esx-03", "demo-esx-02", "demo-esx-01"], names
        first = as_dict(as_dict(page["items"][0])["cells"])  # type: ignore[index]
        assert first["identifier:serial_number"] == ["SN-50%_X"]
        last = as_dict(as_dict(page["items"][-1])["cells"])  # type: ignore[index]
        assert last["identifier:serial_number"] is None
        # Inside a link test: applications whose instances run on a VM on a host with this serial number.
        deep = {"rel": "contains", "direction": "out", "where": {"rel": "runs_on", "direction": "out", "where":
                {"rel": "runs_on", "direction": "out", "where": test("serial_number", "eq", "sn-0002-b")}}}  # fmt: skip
        assert await found(api, "application", deep) == {"demo-app-portal"}
        # The fields of a class list the kinds of identifier, with their operators.
        fields = (await api("GET", "/classes/server/filter-fields")).body
        assert isinstance(fields, list)
        serial = next(as_dict(f) for f in fields if as_dict(f)["field"] == "identifier:serial_number")
        assert serial["kind"] == "identifier" and "contains" in serial["operators"] and serial["sortable"] is True  # type: ignore[operator]

    run(Settings(database_url=estate.url), scenario)


def test_wrong_link_contact_and_identifier_tests_are_422_with_a_plain_message(estate: Demo) -> None:
    e = estate
    runs_in = {"rel": "runs_on", "direction": "in"}

    async def scenario(api: Api) -> None:
        cases: list[tuple[dict[str, object], str]] = [
            ({"rel": "runs_onn", "direction": "in"}, "where.rel: there is no relationship type runs_onn"),
            ({"rel": "runs_on"}, "where: a link test needs a direction"),
            ({"and": [{"field": "name", "op": "is_set"}, {**runs_in, "where": {"field": "attr:nope", "op": "is_set"}}]},
             "where.and[1].where.field: there is no attribute nope"),
            ({**runs_in, "link": {"field": "name", "op": "eq", "value": "x"}},
             "where.link.field: a filter on the link"),
            ({"rel": "depends_on", "direction": "out", "link": {"field": "attr:nope", "op": "is_set"}},
             "where.link.field: the relationship type has no attribute nope"),
            ({"rel": "depends_on", "direction": "out", "link": {"field": "attr:t_tier", "op": "eq", "value": "bronze"}},
             "where.link.value: the value must be one of: gold, silver"),
            ({**runs_in, "link": {"and": [runs_in]}}, "where.link.and[0]: a filter on the link"),
            ({**runs_in, "link": {"contact": "owner"}}, "where.link: a filter on the link"),
            ({**runs_in, "count": {"op": "ge", "value": 10_001}}, "count"),
            ({"contact": "ownr"}, "where.contact: there is no contact role ownr"),
            ({"field": "identifier:serial", "op": "eq", "value": "x"}, "where.field: there is no kind of identifier"),
            ({"field": "identifier:serial_number", "op": "lt", "value": "x"}, "where.op: the operator of"),
            ({"field": "identifier:serial_number", "op": "eq", "value": ""}, "1 to 500 characters"),
            ({**runs_in, "where": {**runs_in, "where": {**runs_in, "where": runs_in}}},
             "link tests may be nested 3 levels deep at most"),
        ]  # fmt: skip
        for where, words in cases:
            # The API model refuses the shape first (nested too deep, a link test inside `link`); the database
            # refuses the rest, with the place in the query.
            reply = await search(api, {"class": "server", "where": where})
            assert reply.status == 422, (where, reply.body)
            assert words in json.dumps(reply.body) or "link" in json.dumps(reply.body), (where, reply.body)
        # The database refuses each one by itself, with the place in the query (a stored query does not pass the API
        # model).
        with psycopg.connect(e.url) as conn:
            for where, words in cases:
                with pytest.raises(psycopg.Error) as caught, conn.transaction():
                    conn.execute(b"select cmdb.search_json(%s)", (Jsonb({"class": "server", "where": where}),))
                assert caught.value.sqlstate == "CMD01", where
                assert words in str(caught.value), (where, str(caught.value))
            for where in (
                {"rel": "runs_on", "direction": "up"},
                {**runs_in, "count": {"op": "like", "value": 1}},
                {**runs_in, "count": {"op": "ge", "value": 1.5}},
                {**runs_in, "count": {"op": "ge", "value": -1}},
                {**runs_in, "count": {"op": "ge", "value": "1"}},
                {**runs_in, "count": {"op": "ge"}},
                {**runs_in, "count": 1},
                {**runs_in, "count": {"op": "ge", "value": 1, "x": 1}},
                {**runs_in, "extra": 1},
                {"rel": 1, "direction": "in"},
                {"contact": "owner", "party": "not-a-uuid"},
                {"contact": "owner", "members": True},
                {"contact": "owner", "party": e.party["demo-team-billing"], "members": "yes"},
                {"contact": "owner", "role": "x"},
                {"contact": ["owner"]},
                {"rel": "runs_on", "contact": "owner", "direction": "in"},
            ):
                with pytest.raises(psycopg.Error) as caught, conn.transaction():
                    conn.execute(b"select cmdb.search_json(%s)", (Jsonb({"class": "server", "where": where}),))
                assert caught.value.sqlstate == "CMD01", where
                assert (await search(api, {"class": "server", "where": where})).status == 422, where

    run(Settings(database_url=e.url), scenario)


# --- The hostile set (design section 2.8) for the new positions -------------------------------------------------------

MARK = "zqx"
HOSTILE = [
    f"{MARK}'",
    f'{MARK}"',
    f"{MARK}';--",
    f"') or true -- {MARK}",
    f"$1 {MARK}",
    f"$2) or ($3 {MARK}",
    f"{MARK}\\",
    f"{MARK}%",
    f"/* {MARK} */",
    f"{MARK}; drop table cmdb.ci",
    f"x' || pg_sleep(1) || '{MARK}",
    f"{MARK}$$; select 1; $$",
    f"runs_on') or ('{MARK}",
    f"owner' or '1'='1 {MARK}",
    f"r1.id {MARK}",
    f"c(attrs) {MARK}",
    f"attr:t_tier') or ('{MARK}",
    f"identifier:{MARK}'",
    f"identifier:serial_number') or ('{MARK}",
    MARK + "a" * 5000,
]
WRONG_TYPES: list[object] = [1, 2.5, True, None, [], {}, [[MARK]], {"k": MARK}, [MARK] * 3]


def _hostile_queries(e: Demo) -> list[object]:
    team = e.party["demo-team-billing"]
    runs_in: dict[str, object] = {"rel": "runs_on", "direction": "in"}
    queries: list[object] = []
    for h in [*HOSTILE, *WRONG_TYPES]:
        deep = {
            "rel": "runs_on",
            "direction": "in",
            "where": {
                "and": [
                    {
                        "or": [
                            {
                                "not": {
                                    "rel": "contains",
                                    "direction": "in",
                                    "where": {"field": "name", "op": "eq", "value": h},
                                }
                            }
                        ]
                    }
                ]
            },
        }
        queries += [
            {"class": "server", "where": {"rel": h, "direction": "in"}},
            {"class": "server", "where": {"rel": "runs_on", "direction": h}},
            {"class": "server", "where": {**runs_in, "where": h}},
            {"class": "server", "where": {**runs_in, "link": h}},
            {"class": "server", "where": {**runs_in, "count": h}},
            {"class": "server", "where": {**runs_in, "count": {"op": h, "value": 1}}},
            {"class": "server", "where": {**runs_in, "count": {"op": "ge", "value": h}}},
            {"class": "server", "where": {**runs_in, "where": {"field": "name", "op": "eq", "value": h}}},
            {"class": "server", "where": {**runs_in, "where": {"field": h, "op": "eq", "value": "x"}}},
            {"class": "server", "where": {**runs_in, "where": {**runs_in, "where": {"rel": h, "direction": "in"}}}},
            {"class": "server", "where": deep},
            {"class": "server", "where": {"rel": "depends_on", "direction": "out",
                                          "link": {"field": "attr:t_tier", "op": "eq", "value": h}}},
            {"class": "server", "where": {"rel": "depends_on", "direction": "out",
                                          "link": {"field": h, "op": "eq", "value": 1}}},
            {"class": "server", "where": {"rel": "depends_on", "direction": "out", "link": {
                "or": [{"not": {"field": "attr:t_weight", "op": "ge", "value": h}}]}}},
            {"class": "server", "where": {"contact": h}},
            {"class": "server", "where": {"contact": "owner", "party": h}},
            {"class": "server", "where": {"contact": "owner", "party": team, "members": h}},
            {"class": "server", "where": {"field": h, "op": "eq", "value": "x"}},
            {"class": "server", "where": {"field": "identifier:serial_number", "op": "eq", "value": h}},
            {"class": "server", "where": {"field": "identifier:serial_number", "op": "in", "value": [h, "x"]}},
            {"class": "server", "where": {"field": "identifier:hostname", "op": "contains", "value": h}},
            {"class": "server", "where": {"field": "identifier:mac_address", "op": h, "value": "x"}},
            {"class": "server", "columns": ["name", h], "sort": [{"field": h}]},
        ]  # fmt: skip
        if isinstance(h, str):
            queries += [
                {"class": "server", "where": {**runs_in, h: 1}},
                {"class": "server", "where": {"contact": "owner", h: 1}},
                {"class": "server", "where": {**runs_in, "count": {"op": "ge", "value": 1, h: 1}}},
                {"class": "server", "where": {**runs_in, "where": {**runs_in, "where": {h: [runs_in]}}}},
                {"class": "server", "columns": ["name", f"identifier:{h}"]},
            ]
    return queries


def test_hostile_set_gives_an_error_or_a_normal_answer_and_never_reaches_the_sql_text(estate: Demo) -> None:
    """Against the database functions directly (a stored query does not pass the API model), as the owner."""
    e = estate
    with psycopg.connect(e.url) as conn:
        before = conn.execute(b"select count(*), (select count(*) from cmdb.ci_rel) from cmdb.ci").fetchone()
    answered = refused = 0
    with psycopg.connect(e.url) as conn:
        for query in _hostile_queries(e):
            try:
                with conn.transaction():
                    row = conn.execute(b"select cmdb.search_json(%s, 50, 0)", (Jsonb(query),)).fetchone()
                    text = conn.execute(b"select cmdb.filter_sql(%s)", (Jsonb(query),)).fetchone()
                assert row is not None and text is not None
                assert MARK not in str(text[0]), (query, text[0])
                assert 0 <= as_dict(row[0])["total"] <= 6, query  # type: ignore[operator]
                answered += 1
            except psycopg.Error as exc:
                assert exc.sqlstate == "CMD01", (query, exc.sqlstate, str(exc))
                refused += 1
            check = conn.execute(b"select cmdb.filter_check(%s)", (Jsonb(query),)).fetchone()
            assert check is not None and isinstance(check[0], list)
    assert answered > 10 and refused > 500, (answered, refused)
    with psycopg.connect(e.url) as conn:
        after = conn.execute(b"select count(*), (select count(*) from cmdb.ci_rel) from cmdb.ci").fetchone()
    assert after == before


def test_hostile_set_through_the_api_is_422_or_200_never_500(estate: Demo) -> None:
    e = estate

    async def scenario(api: Api) -> None:
        for query in _hostile_queries(e)[::2]:
            reply = await api("POST", "/search/cis", body={"query": query})
            assert reply.status in (200, 422), (query, reply.status, reply.body)
            assert reply.status == 422 or MARK not in json.dumps(reply.body), (query, reply.body)

    run(Settings(database_url=e.url), scenario)


def test_the_new_functions_run_as_the_caller() -> None:
    """No SECURITY DEFINER function in the migration (rule 4 of ADR 0052); the search function stays STABLE."""
    text = (Path(__file__).parents[1] / "src/cairn/migrations/0057_filter_links.sql").read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
    assert "security definer" not in code.lower()
    assert "execute " not in code.lower()  # the functions build text; only cmdb.search_json runs it


# --- Cost guards for nested links -------------------------------------------------------------------------------------


def test_cost_guards_hold_for_nested_links(estate: Demo) -> None:
    e = estate
    team = e.party["demo-team-portal"]
    level3 = {"class": "server", "where": _owned_by(team)}
    level4 = {"class": "server", "where": {"rel": "located_in", "direction": "out", "where": {
        "rel": "member_of", "direction": "in", "where": _owned_by(team)}}}  # fmt: skip
    wide = {"class": "server", "where": {"and": [_owned_by(team)] * 13}}  # 1 + 13 x 4 objects: over 50 conditions
    in_link = {"class": "server", "where": {"rel": "runs_on", "direction": "in", "link": {"not": {
        "rel": "runs_on", "direction": "in"}}}}  # fmt: skip
    groups: dict[str, object] = {"field": "name", "op": "is_set"}
    for _ in range(3):
        groups = {"not": {"rel": "runs_on", "direction": "in", "where": {"and": [groups]}}}
    too_many_groups = {"class": "server", "where": groups}  # 6 groups along the path
    refused = [level4, wide, in_link, too_many_groups]
    with psycopg.connect(e.url) as conn:
        for query in refused:
            with pytest.raises(psycopg.Error) as caught, conn.transaction():
                conn.execute(b"select cmdb.search_json(%s)", (Jsonb(query),))
            assert caught.value.sqlstate == "CMD01", query
        assert as_dict(conn.execute(b"select cmdb.search_json(%s)", (Jsonb(level3),)).fetchone()[0])["total"] == 2  # type: ignore[index]

    async def scenario(api: Api) -> None:
        for query in refused:
            reply = await search(api, query)
            assert reply.status == 422, (query, reply.body)
        assert ok(await search(api, level3))["total"] == 2

    run(Settings(database_url=e.url), scenario)

    # The time limit holds for a link test too.
    async def slow(api: Api) -> None:
        reply = await search(api, level3)
        assert reply.status == 503, reply.body

    run(Settings(database_url=e.url, search_timeout_ms=1), slow)


# --- Tenancy: a link, contact or identifier of another unit -----------------------------------------------------------


def test_a_link_to_an_item_of_another_unit_never_matches_for_a_scoped_caller(postgres: Postgres, key: TestKey) -> None:
    url = _fresh(postgres, "filter_links_rls")
    e = build(url)
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        conn.execute(b"insert into party.ci_contact (ci_id, party_id, role) values (%s, %s, 'owner')",
                     (e.alpha_app, e.zeta_team))  # fmt: skip
        conn.execute(b"insert into party.ci_contact (ci_id, party_id, role) values (%s, %s, 'support_team')",
                     (e.alpha_app2, e.zelda))  # fmt: skip
        for ci, value in ((e.zeta_inst, "zeta-host.example"), (e.alpha_inst, "alpha-host.example")):
            conn.execute(
                b"insert into cmdb.ci_identifier (ci_id, kind, value, normalized) "
                b"values (%s, 'hostname', %s, cmdb.normalize_identifier('fqdn', %s))",
                (ci, value, value),
            )
    alma = token(key, "alma", "product-owner")
    admin = token(key, "root", "admin")
    zeta_in = {"rel": "runs_on", "direction": "in", "where": {"field": "name", "op": "contains", "value": "zeta"}}
    # (class, where, what the administrator finds, what Alma finds)
    cases: list[tuple[str | None, dict[str, object], set[str], set[str]]] = [
        ("server", zeta_in, {"it-esx"}, set()),
        ("server", {"rel": "runs_on", "direction": "in", "count": {"op": "ge", "value": 2}}, {"it-esx"}, set()),
        ("server", {"rel": "runs_on", "direction": "in", "count": {"op": "eq", "value": 1}}, set(), {"it-esx"}),
        ("server", {"rel": "runs_on", "direction": "in", "where": {"rel": "contains", "direction": "in", "where": {
            "field": "organization", "op": "eq", "value": e.health}}}, {"it-esx"}, set()),
        ("application", {"rel": "depends_on", "direction": "out"}, {"alpha-app2"}, set()),
        ("application", {"rel": "depends_on", "direction": "out", "where": {
            "field": "id", "op": "eq", "value": e.zeta_app}}, {"alpha-app2"}, set()),
        ("application", {"contact": "owner", "party": e.zeta_team}, {"alpha-app"}, set()),
        ("application", {"contact": "owner"}, {"alpha-app"}, set()),
        ("application", {"contact": "support_team", "party": e.alpha_team, "members": True}, {"alpha-app2"}, set()),
        (None, {"field": "identifier:hostname", "op": "contains", "value": "zeta"}, {"zeta-inst"}, set()),
        (None, {"field": "identifier:hostname", "op": "eq", "value": "alpha-host.example"}, {"alpha-inst"},
         {"alpha-inst"}),
        ("application_instance", {"rel": "runs_on", "direction": "out", "where": {"rel": "runs_on", "direction": "in",
            "where": {"field": "identifier:hostname", "op": "starts_with", "value": "zeta"}}},
         {"alpha-inst", "zeta-inst"}, set()),
    ]  # fmt: skip

    async def scenario(api: Api) -> None:
        listed = ok(await api("GET", "/cis?limit=200", token=alma))
        visible = {str(as_dict(i)["name"]) for i in listed["items"]}  # type: ignore[attr-defined]
        for cls, where, for_admin, for_alma in cases:
            assert await found(api, cls, where, admin) >= for_admin, where
            query: dict[str, object] = {"where": where, "columns": ["name"]}
            if cls:
                query["class"] = cls
            reply = await search(api, query, alma, limit=200)
            assert_no_leak(e, f"POST /search/cis {where}", reply)
            got = set(_names(ok(reply)))
            assert got == for_alma and got <= visible, (where, got)
            # `not` of the test: "as you see it" (design section 2.5), and still nothing of unit B.
            reply = await search(api, {**query, "where": {"not": where}}, alma, limit=200)
            assert_no_leak(e, f"POST /search/cis not {where}", reply)
            assert set(_names(ok(reply))) <= visible
        # Columns and sort keys of identifiers and links: totals, order and cells hold nothing of unit B.
        page_query: dict[str, object] = {
            "columns": ["name", "identifier:hostname", "organization"],
            "sort": [{"field": "identifier:hostname", "dir": "desc"}, {"field": "name"}],
            "where": {"or": [{"field": "identifier:hostname", "op": "is_set"}, zeta_in,
                             {"contact": "owner", "party": e.zeta_team}]},
        }  # fmt: skip
        everything = await search(api, page_query, alma, limit=200)
        assert_no_leak(e, "sort by identifier", everything)
        order = _names(ok(everything))
        assert order == ["alpha-inst"], order
        for n, name in enumerate(order):
            one = await search(api, page_query, alma, limit=1, offset=n)
            assert_no_leak(e, "page of one", one)
            assert ok(one)["total"] == len(order) and _names(ok(one)) == [name]
        # Errors name no item: a test on an id of unit B is a normal answer with nothing.
        check = await api("POST", "/search/check", body={"query": {"where": cases[5][1]}}, token=alma)
        assert_no_leak(e, "POST /search/check", check)
        assert ok(check)["valid"] is True

    run(oidc(url), scenario, FakeIssuer([key]))


# --- Plans on the large seed (docs/data-access.md rule 7) -------------------------------------------------------------

PAGE_MS = 5_000  # well under the time limit of a search (10 s)


def _large_queries(team: str, serial: str) -> dict[str, dict[str, object]]:
    return {
        "3 levels: servers that run an application owned by a team": {"class": "server", "where": _owned_by(team)},
        "3 levels: servers that run an application with an owner": {"class": "server", "where": {
            "rel": "runs_on", "direction": "in", "where": {"rel": "runs_on", "direction": "in", "where": {
                "rel": "contains", "direction": "in", "where": {"contact": "owner"}}}}},
        "2 levels, sorted by organization": {
            "class": "virtual_machine",
            "where": {"rel": "runs_on", "direction": "in", "where": {"rel": "contains", "direction": "in", "where": {
                "field": "criticality", "op": "in", "value": ["critical", "high"]}}},
            "sort": [{"field": "organization"}, {"field": "name"}]},
        "applications with no test instance": {"class": "application", "where": {"not": {
            "rel": "contains", "direction": "out", "where": {
                "field": "attr:environment", "op": "eq", "value": "test"}}}},
        "count of guests": {"class": "server", "where": {"rel": "runs_on", "direction": "in",
                                                         "count": {"op": "ge", "value": 9}}},
        "link attribute": {"where": {"rel": "consumes", "direction": "out", "link": {
            "field": "attr:criticality", "op": "eq", "value": "optional"}}},
        "identifier": {"where": {"field": "identifier:serial_number", "op": "eq", "value": serial},
                       "columns": ["name", "identifier:serial_number"]},
        "identifier part, sorted": {"where": {"field": "identifier:hostname", "op": "contains", "value": "vm-01"},
                                    "sort": [{"field": "identifier:hostname"}]},
    }  # fmt: skip


def test_nested_links_on_the_large_seed_as_the_owner_and_as_a_scoped_caller(postgres: Postgres) -> None:
    """Set CAIRN_SEARCH_EXPLAIN to a file name to keep the times and plans."""
    url = _fresh(postgres, "filter_links_large")
    assert demo.load(url, large=True) >= 5_000
    plans: list[str] = []
    with psycopg.connect(url) as conn:
        # Owners of the large estate: the Billing team for some applications (the large seed has no contacts).
        conn.execute(b"select cmdb.begin_change('setup')")
        conn.execute(
            b"insert into party.ci_contact (ci_id, party_id, role) "
            b"select c.id, p.id, 'owner' from cmdb.ci c, party.party p "
            b"where c.name ~ '^demo-big-app-[0-9]+$' and right(c.name, 1) in ('0', '4', '8') "
            b"and p.external_id = 'demo-team-billing'"
        )
        # And Gus, a person of Demo Finance whom a scoped caller of Demo Finance may read, for the applications of
        # Demo Finance (number mod 4 = 2).
        conn.execute(
            b"insert into party.ci_contact (ci_id, party_id, role) "
            b"select c.id, p.id, 'owner' from cmdb.ci c, party.party p "
            b"where c.name ~ '^demo-big-app-[0-9]+$' and substring(c.name from '[0-9]+$')::int % 4 = 2 "
            b"and p.external_id = 'demo-person-gus.dummy'"
        )
        conn.commit()
        row = conn.execute(
            b"select (select id from party.party where external_id = 'demo-team-billing')::text, "
            b"(select array_agg(id)::text from party.party where kind = 'organization' "
            b" and (external_id = 'demo-org-finance' or shared_read)), "
            b"(select min(i.value) from cmdb.ci_identifier i where i.kind = 'serial_number')"
        ).fetchone()
        assert row is not None and row[2] is not None
        team, orgs, serial = row
        totals: dict[str, int] = {}
        scoped_any = 0
        for who in ("owner", "scoped"):
            with conn.transaction():
                if who == "scoped":
                    conn.execute(b"select set_config('cairn.read_orgs', %s, true)", (orgs,))
                    conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
                    conn.execute(b"set local role cairn_scoped")
                for label, query in _large_queries(team, serial).items():
                    run_sql = b"select cmdb.search_json(%s, 50, 0)"
                    conn.execute(run_sql, (Jsonb(query),)).fetchone()  # warm
                    start = time.perf_counter()
                    result = conn.execute(run_sql, (Jsonb(query),)).fetchone()
                    elapsed_ms = (time.perf_counter() - start) * 1000
                    assert result is not None and elapsed_ms < PAGE_MS, (who, label, elapsed_ms)
                    total = int(as_dict(result[0])["total"])  # type: ignore[call-overload]
                    if who == "owner":
                        totals[label] = total
                    else:
                        assert total <= totals[label], (label, total, totals[label])
                        if label.startswith("3 levels: servers that run an application with an owner"):
                            scoped_any = total
                    text = conn.execute(b"select cmdb.filter_sql(%s)", (Jsonb(query),)).fetchone()
                    assert text is not None
                    conn.execute(b"set local jit = off")
                    conn.execute(f"prepare q(jsonb, int, int) as {text[0]}".encode())
                    explain = sql.SQL("explain (analyze, buffers) execute q({}::jsonb, 50, 0)").format(
                        sql.Literal(json.dumps(query))
                    )
                    plan = "\n".join(r[0] for r in conn.execute(explain).fetchall())
                    conn.execute(b"deallocate q")
                    plans.append(f"-- {label}, as {who} ({elapsed_ms:.1f} ms, total {total})\n{plan}\n")
        # The queries find something as the owner, so the times mean something.
        assert totals["3 levels: servers that run an application owned by a team"] > 0, totals
        assert scoped_any > 0
        assert totals["identifier"] == 1 and totals["count of guests"] > 0, totals
    out = os.environ.get("CAIRN_SEARCH_EXPLAIN")
    if out:
        Path(out).write_text("\n".join(plans), encoding="utf-8")


# --- Review fixes: capped counts, identifier values the kind cannot normalize, the mode git_url -----------------------


def test_a_count_gives_the_same_answer_for_every_operator_around_the_real_number(estate: Demo) -> None:
    """Each side counts up to the number + 1 only: every operator must still decide right, also across both sides of
    a symmetric type."""
    with psycopg.connect(estate.url) as conn:
        row = conn.execute(
            b"select count(*) from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id "
            b"where t.code = 'runs_on' and r.deleted_at is null and r.target_ci_id = %s",
            (estate.ci["demo-esx-01"],),
        ).fetchone()
        assert row is not None
        guests = int(row[0])
        assert guests >= 2
        text = conn.execute(
            b"select cmdb.filter_sql(%s)",
            (Jsonb({"where": {"rel": "runs_on", "direction": "in", "count": {"op": "ge", "value": 1}}}),),
        ).fetchone()
        assert text is not None and "limit" in str(text[0]).split("page as")[0]

    def by_count(rel: str, op: str, value: int, direction: str | None = "in") -> dict[str, object]:
        test: dict[str, object] = {"rel": rel, "count": {"op": op, "value": value}}
        if direction:
            test["direction"] = direction
        return {"and": [{"field": "name", "op": "eq", "value": "demo-esx-01"}, test]}

    async def scenario(api: Api) -> None:
        for op, value, expected in [
            ("eq", guests, True), ("eq", guests - 1, False), ("eq", guests + 1, False),
            ("ne", guests, False), ("ne", guests - 1, True), ("ne", guests + 1, True),
            ("ge", guests, True), ("ge", guests + 1, False), ("gt", guests - 1, True), ("gt", guests, False),
            ("le", guests, True), ("le", guests - 1, False), ("lt", guests + 1, True), ("lt", guests, False),
            ("ge", 0, True), ("eq", 0, False),
        ]:  # fmt: skip
            got = await found(api, "server", by_count("runs_on", op, value))
            assert (got == {"demo-esx-01"}) is expected, (op, value, guests, got)
        # The symmetric type connected_to: one link, found from either end, counted once.
        for op, value, expected in [("eq", 1, True), ("ge", 2, False), ("lt", 2, True), ("ne", 0, True),
                                    ("gt", 0, True), ("le", 0, False)]:  # fmt: skip
            got = await found(api, "server", by_count("connected_to", op, value, None))
            assert (got == {"demo-esx-01"}) is expected, (op, value, got)

    run(Settings(database_url=estate.url), scenario)


def test_an_identifier_value_the_kind_cannot_normalize_is_422_and_git_urls_compare_normalized(estate: Demo) -> None:
    e = estate

    async def scenario(api: Api) -> None:
        # Migration 0053: the mode git_url drops the scheme, the user, the port, `.git` and the last `/`.
        body = {"kind": "git_url", "value": "https://ci-bot@GIT.corp.invalid:8443/pay/Payments-API.git/"}
        ok(await api("POST", f"/cis/{e.ci['demo-app-lonely']}/identifiers", body=body, headers=ACTOR), 201)

        def test(kind: str, op: str, value: object) -> dict[str, object]:
            return {"field": f"identifier:{kind}", "op": op, "value": value}

        for value in ("git@git.corp.invalid:pay/Payments-API.git", "ssh://git.corp.invalid/pay/Payments-API",
                      "https://git.corp.invalid/pay/Payments-API"):  # fmt: skip
            assert await found(api, "application", test("git_url", "eq", value)) == {"demo-app-lonely"}, value
        # The path keeps its case.
        assert await found(api, "application", test("git_url", "eq", "git.corp.invalid/pay/payments-api/x")) == set()
        either = test("git_url", "in", ["x.invalid/a", "GIT.corp.invalid/pay/Payments-API"])
        assert await found(api, "application", either) == {"demo-app-lonely"}
        assert "demo-app-lonely" not in await found(
            api, "application", test("git_url", "ne", "git@git.corp.invalid:pay/Payments-API")
        )
        # Parts compare on the normalized value, case ignored.
        assert await found(api, "application", test("git_url", "starts_with", "git.corp.invalid/pay/")) == {
            "demo-app-lonely"}  # fmt: skip
        # A value the kind cannot normalize: 422 that names the kind, never the value. `contains` takes any text.
        for where in (
            test("mac_address", "eq", "zz-not-a-mac"),
            test("mac_address", "ne", "zz-not-a-mac"),
            test("mac_address", "in", ["aa:bb:cc:00:11:22", "zz-not-a-mac"]),
            test("git_url", "eq", "zz-not-a-mac"),
            test("hostname", "eq", "two words"),
            {"rel": "runs_on", "direction": "in", "where": test("mac_address", "eq", "zz-not-a-mac")},
        ):
            reply = await search(api, {"class": "server", "where": where})
            assert reply.status == 422, (where, reply.body)
            assert "must be a valid" in json.dumps(reply.body) and "zz-not" not in json.dumps(reply.body), reply.body
        assert await found(api, "server", test("mac_address", "contains", "zz-not-a-mac")) == set()
        assert await found(api, "server", test("mac_address", "eq", "AABB.CC00.1122")) == {"demo-esx-02"}

    run(Settings(database_url=e.url), scenario)
    with psycopg.connect(e.url) as conn:
        with pytest.raises(psycopg.Error) as caught:
            bad = {"where": {"field": "identifier:mac_address", "op": "eq", "value": "zz"}}
            conn.execute(b"select cmdb.search_json(%s)", (Jsonb(bad),))
        assert caught.value.sqlstate == "CMD01" and "where.value: the value must be a valid MAC address" in str(
            caught.value
        )


# Pages read by the nested count (tests/plan_work.py), measured on 2026-12-11: about 76,000 as the owner and 149,000 as
# a scoped caller. Without the cap on each count (`limit n + 1`, migration 0057) it reads 25 and 58 million pages, and
# took 9 s and 20 s.
FANOUT_BLOCKS = 500_000


def test_nested_counts_on_a_large_fan_out_stop_early(postgres: Postgres) -> None:
    """Items in a site: the site holds thousands of them, and each level of the test counts the links again."""
    url = _fresh(postgres, "filter_links_fanout")
    assert demo.load(url, large=True) >= 5_000
    query = {"where": {"rel": "located_in", "direction": "out", "count": {"op": "ge", "value": 1}, "where": {
        "rel": "located_in", "direction": "in", "count": {"op": "ge", "value": 1}, "where": {
            "rel": "located_in", "direction": "out", "count": {"op": "ge", "value": 0}}}}}  # fmt: skip
    exists = {"where": {"rel": "located_in", "direction": "out", "where": {
        "rel": "located_in", "direction": "in", "where": {"rel": "located_in", "direction": "out"}}}}  # fmt: skip
    with psycopg.connect(url) as conn:
        row = conn.execute(
            b"select (select array_agg(id)::text from party.party where kind = 'organization' "
            b" and (external_id = 'demo-org-finance' or shared_read)), "
            b"(select max(n) from (select count(*) n from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id "
            b" where t.code = 'located_in' and r.deleted_at is null group by r.target_ci_id) x)"
        ).fetchone()
        assert row is not None and int(row[1]) >= 500, row  # a real fan-out
        orgs = row[0]
        for who in ("owner", "scoped"):
            with conn.transaction():
                if who == "scoped":
                    conn.execute(b"select set_config('cairn.read_orgs', %s, true)", (orgs,))
                    conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
                    conn.execute(b"set local role cairn_scoped")
                counted = conn.execute(b"select cmdb.search_json(%s, 50, 0)", (Jsonb(query),)).fetchone()
                work = blocks(conn, b"select cmdb.search_json(%s, 50, 0)", (Jsonb(query),))
                plain = conn.execute(b"select cmdb.search_json(%s, 50, 0)", (Jsonb(exists),)).fetchone()
                assert counted is not None and plain is not None
                assert work < FANOUT_BLOCKS, (who, work)
                # "At least one" with a count and without one are the same items.
                assert as_dict(counted[0])["total"] == as_dict(plain[0])["total"] > 0, who
