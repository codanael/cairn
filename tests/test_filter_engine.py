"""Phase 6, step 1: the filter engine (roadmap 6.1, ADR 0052, migration 0056).

- `POST /search/cis` runs a query (class, filter of field tests in groups, columns, sort, page) as the caller.
- Every field and operator of design section 2.4 has a test with a right and a wrong value; a wrong query is 422 with
  a plain message that names the place in the query.
- The hostile set (design section 2.8): quotes, comment signs, `$1`, long strings and wrong types in every position
  give an error (CMD01) or a normal answer, and the statement holds nothing of the input but metamodel codes.
- A scoped caller never gets an item, a total or a sort position of another unit.
- Cost guards: size, conditions, depth, values, columns, sort keys, page, and the time limit (503).
- `POST /search/check`, `GET /classes/{code}/filter-fields` and `GET /search/sql` (administrators).
- Searches are reads: every role may run them and the log of API calls leaves them out.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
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
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import assert_no_leak, build, token

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "filter engine test"}
TODAY = date.today()
NOW = datetime.now(UTC)


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("filter-key-1")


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


def scalar(url: str, query: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(query.encode(), params).fetchone()
    assert row is not None
    return row[0]


# --- The estate: three servers with a value of every data type, a VM and a retired server ---------------------------

ATTRIBUTES: list[dict[str, object]] = [
    {"code": "t_str", "data_type": "string"},
    {"code": "t_text", "data_type": "text"},
    {"code": "t_int", "data_type": "int"},
    {"code": "t_dec", "data_type": "decimal"},
    {"code": "t_bool", "data_type": "bool"},
    {"code": "t_date", "data_type": "date"},
    {"code": "t_ts", "data_type": "timestamp"},
    {"code": "t_enum", "data_type": "enum", "enum_values": ["red", "blue", "green"]},
    {"code": "t_ip", "data_type": "ip"},
    {"code": "t_cidr", "data_type": "cidr"},
    {"code": "t_mac", "data_type": "mac"},
    {"code": "t_ref", "data_type": "ci_ref"},
    {"code": "t_json", "data_type": "json"},
    {"code": "t_url", "data_type": "url"},
    {"code": "t_email", "data_type": "email"},
    {"code": "t_phone", "data_type": "phone"},
    {"code": "t_dur", "data_type": "duration"},
    {"code": "t_md", "data_type": "markdown"},
    {"code": "t_lookup", "data_type": "lookup", "lookup_list": "protocol"},
]


@dataclass
class Estate:
    url: str
    root: str
    child: str
    a: str
    b: str
    c: str
    m_old: str
    m_new: str
    os_soon: str

    def name(self, ci: str) -> str:
        return {self.a: "fe-a", self.b: "fe-b", self.c: "fe-c"}[ci]


async def _post(api: Api, path: str, body: dict[str, object]) -> dict[str, object]:
    return ok(await api("POST", path, body=body, headers=ACTOR), 201)


def _estate(url: str) -> Estate:
    async def scenario(api: Api) -> Estate:
        root = str((await _post(api, "/organizations", {"name": "Filter Root"}))["id"])
        child = str((await _post(api, "/organizations", {"name": "Filter Child", "parent_id": root}))["id"])
        for attr in ATTRIBUTES:
            await _post(api, "/metamodel/classes/server/attributes", {"label": str(attr["code"]), **attr})
        maker = str((await _post(api, "/manufacturers", {"name": "Filter Maker"}))["id"])

        async def model(name: str, kind: str, end: date) -> str:
            body = {"manufacturer_id": maker, "name": name, "kind": kind, "end_of_support": end.isoformat()}
            return str((await _post(api, "/product-models", body))["id"])

        m_old = await model("Old box", "hardware", date(2020, 1, 1))
        m_new = await model("New box", "hardware", date(2099, 1, 1))
        os_soon = await model("Some OS", "os", TODAY + timedelta(days=30))

        async def ci(name: str, org: str, **fields: object) -> str:
            body = {"class": "server", "name": name, "organization_id": org, "lifecycle": "active", **fields}
            return str((await _post(api, "/cis", body))["id"])

        c = await ci("fe-c", root)
        a = await ci(
            "fe-a",
            root,
            criticality="high",
            product_model_id=m_old,
            os_model_id=os_soon,
            attrs={
                "t_str": "Alpha-One",
                "t_text": "the Oracle db",
                "t_int": 10,
                "t_dec": 2.5,
                "t_bool": True,
                "t_date": (TODAY - timedelta(days=400)).isoformat(),
                "t_ts": (NOW - timedelta(days=400)).isoformat(),
                "t_enum": "red",
                "t_ip": "10.1.2.3",
                "t_cidr": "10.1.0.0/16",
                "t_mac": "00:11:22:33:44:55",
                "t_ref": c,
                "t_json": {"k": 1},
                "t_url": "https://a.example/x",
                "t_email": "a@example.org",
                "t_phone": "+33 1 23 45 67 89",
                "t_dur": "PT4H",
                "t_md": "# Alpha notes",
                "t_lookup": "https",
            },
        )
        b = await ci(
            "fe-b",
            child,
            lifecycle="maintenance",
            criticality="low",
            product_model_id=m_new,
            attrs={
                "t_str": "beta_two",
                "t_text": "plain",
                "t_int": 20,
                "t_dec": 7,
                "t_bool": False,
                "t_date": (TODAY + timedelta(days=10)).isoformat(),
                "t_ts": (NOW + timedelta(days=10)).isoformat(),
                "t_enum": "blue",
                "t_ip": "192.168.1.5",
                "t_cidr": "192.168.0.0/16",
                "t_mac": "aa:bb:cc:dd:ee:ff",
                "t_ref": a,
                "t_url": "https://b.example",
                "t_email": "b@example.org",
                "t_phone": "+1 555 0100 200",
                "t_dur": "P2D",
                "t_md": "beta",
                "t_lookup": "ssh",
            },
        )
        await _post(api, "/cis", {"class": "virtual_machine", "name": "fe-vm", "organization_id": root})
        await ci("fe-old", root, lifecycle="retired")
        return Estate(url, root, child, a, b, c, m_old, m_new, os_soon)

    return run(Settings(database_url=url), scenario)


@pytest.fixture(scope="module")
def estate(postgres: Postgres) -> Iterator[Estate]:
    url = _fresh(postgres, "filter")
    yield _estate(url)


async def search(api: Api, query: dict[str, object], token: str | None = None, **page: object) -> Answer:
    return await api("POST", "/search/cis", body={"query": query, **page}, token=token)


async def found(api: Api, where: dict[str, object], cls: str = "server") -> set[str]:
    reply = await search(api, {"class": cls, "where": where, "columns": ["name"]}, limit=200)
    assert reply.status == 200, (where, reply.body)
    return {str(as_dict(i["cells"])["name"]) for i in as_dict(reply.body)["items"]}  # type: ignore[attr-defined]


# --- AC1: every field and operator, with a right and a wrong value ---------------------------------------------------


def _cases(e: Estate) -> list[tuple[str, str, object, str]]:
    """(field, operator, value, the servers it finds among a, b and c)."""
    past = (TODAY - timedelta(days=400)).isoformat()
    soon = (TODAY + timedelta(days=10)).isoformat()
    return [
        ("name", "eq", "FE-A", "a"),
        ("name", "ne", "fe-a", "bc"),
        ("name", "in", ["FE-A", "fe-c"], "ac"),
        ("name", "contains", "E-", "abc"),
        ("name", "contains", "%", ""),
        ("name", "starts_with", "fe-b", "b"),
        ("name", "ends_with", "-c", "c"),
        ("name", "is_set", True, "abc"),
        ("name", "is_set", False, ""),
        ("class", "eq", "server", "abc"),
        ("class", "eq", "host", "abc"),
        ("class", "in", ["virtual_machine"], ""),
        ("lifecycle", "eq", "active", "ac"),
        ("lifecycle", "ne", "active", "b"),
        ("lifecycle", "in", ["maintenance"], "b"),
        ("lifecycle", "is_set", True, "abc"),
        ("organization", "eq", e.root, "ac"),
        ("organization", "in", [e.child], "b"),
        ("organization", "is_set", True, "abc"),
        ("criticality", "eq", "high", "a"),
        ("criticality", "ne", "high", "bc"),
        ("criticality", "in", ["low"], "b"),
        ("criticality", "is_set", True, "ab"),
        ("criticality", "ge", "medium", "a"),
        ("criticality", "gt", "low", "a"),
        ("criticality", "lt", "high", "b"),
        ("criticality", "le", "low", "b"),
        ("product_model", "eq", e.m_old, "a"),
        ("product_model", "in", [e.m_old, e.m_new], "ab"),
        ("product_model", "is_set", True, "ab"),
        ("os_model", "eq", e.os_soon, "a"),
        ("os_model", "is_set", False, "bc"),
        ("end_of_support", "eq", "2020-01-01", "a"),
        ("end_of_support", "lt", "2030-01-01", "a"),
        ("end_of_support", "le", "2020-01-01", "a"),
        ("end_of_support", "gt", "2030-01-01", "b"),
        ("end_of_support", "ge", "2099-01-01", "b"),
        ("end_of_support", "between", ["2019-01-01", "2021-01-01"], "a"),
        ("end_of_support", "is_set", True, "ab"),
        ("end_of_support", "older_than", "P30D", "a"),
        ("end_of_support", "within_next", "P30000D", "b"),
        ("eol_status", "eq", "ended", "a"),
        ("eol_status", "ne", "ended", "bc"),
        ("eol_status", "in", ["supported", "unknown"], "bc"),
        ("eol_status", "is_set", True, "abc"),
        ("created_at", "gt", "2000-01-01", "abc"),
        ("created_at", "lt", "2000-01-01T00:00:00Z", ""),
        ("created_at", "le", "2100-01-01T00:00:00+01:00", "abc"),
        ("created_at", "ge", "2100-01-01", ""),
        ("created_at", "eq", "2000-01-01", ""),
        ("created_at", "between", ["2000-01-01", "2100-01-01"], "abc"),
        ("created_at", "older_than", "P1D", ""),
        ("created_at", "within_next", "P1D", ""),
        ("created_at", "is_set", True, "abc"),
        ("updated_at", "ge", "2000-01-01", "abc"),
        ("last_seen_at", "is_set", True, ""),
        ("last_seen_at", "is_set", False, "abc"),
        ("id", "eq", e.a, "a"),
        ("id", "in", [e.a, e.b], "ab"),
        ("attr:t_str", "eq", "alpha-one", "a"),
        ("attr:t_str", "ne", "alpha-one", "bc"),
        ("attr:t_str", "in", ["BETA_TWO"], "b"),
        ("attr:t_str", "contains", "_", "b"),
        ("attr:t_str", "starts_with", "ALPHA", "a"),
        ("attr:t_str", "ends_with", "two", "b"),
        ("attr:t_str", "is_set", True, "ab"),
        ("attr:t_text", "contains", "oracle", "a"),
        ("attr:t_url", "contains", "b.example", "b"),
        ("attr:t_email", "eq", "A@example.org", "a"),
        ("attr:t_phone", "starts_with", "+33", "a"),
        ("attr:t_mac", "eq", "AA:BB:CC:DD:EE:FF", "b"),
        ("attr:t_md", "contains", "alpha", "a"),
        ("attr:t_int", "eq", 10, "a"),
        ("attr:t_int", "ne", 10, "bc"),
        ("attr:t_int", "lt", 15, "a"),
        ("attr:t_int", "le", 20, "ab"),
        ("attr:t_int", "gt", 10, "b"),
        ("attr:t_int", "ge", 10, "ab"),
        ("attr:t_int", "between", [5, 15], "a"),
        ("attr:t_int", "in", [20, 30], "b"),
        ("attr:t_int", "is_set", False, "c"),
        ("attr:t_dec", "eq", 2.5, "a"),
        ("attr:t_dec", "gt", 2.5, "b"),
        ("attr:t_bool", "eq", True, "a"),
        ("attr:t_bool", "eq", False, "b"),
        ("attr:t_bool", "is_set", True, "ab"),
        ("attr:t_date", "eq", past, "a"),
        ("attr:t_date", "lt", TODAY.isoformat(), "a"),
        ("attr:t_date", "gt", TODAY.isoformat(), "b"),
        ("attr:t_date", "between", [past, soon], "ab"),
        ("attr:t_date", "older_than", "P30D", "a"),
        ("attr:t_date", "within_next", "P30D", "b"),
        ("attr:t_date", "is_set", False, "c"),
        ("attr:t_ts", "lt", NOW.isoformat(), "a"),
        ("attr:t_ts", "ge", NOW.isoformat(), "b"),
        ("attr:t_ts", "older_than", "P30D", "a"),
        ("attr:t_ts", "within_next", "P30D", "b"),
        ("attr:t_dur", "lt", "PT5H", "a"),
        ("attr:t_dur", "le", "PT4H", "a"),
        ("attr:t_dur", "gt", "PT1H", "ab"),
        ("attr:t_dur", "ge", "P1D", "b"),
        ("attr:t_dur", "is_set", True, "ab"),
        ("attr:t_enum", "eq", "red", "a"),
        ("attr:t_enum", "ne", "red", "bc"),
        ("attr:t_enum", "in", ["blue"], "b"),
        ("attr:t_enum", "is_set", True, "ab"),
        ("attr:t_lookup", "eq", "https", "a"),
        ("attr:t_lookup", "in", ["ssh"], "b"),
        ("attr:t_ip", "eq", "10.1.2.3", "a"),
        ("attr:t_ip", "in_subnet", "192.168.0.0/16", "b"),
        ("attr:t_ip", "is_set", True, "ab"),
        ("attr:t_cidr", "in_subnet", "10.0.0.0/8", "a"),
        ("attr:t_cidr", "eq", "10.1.0.0/16", "a"),
        ("attr:t_ref", "eq", e.c, "a"),
        ("attr:t_ref", "in", [e.a], "b"),
        ("attr:t_ref", "is_set", True, "ab"),
        ("attr:t_json", "is_set", True, "a"),
        ("attr:t_json", "is_set", False, "bc"),
    ]


WRONG: list[tuple[str, str, object]] = [
    ("name", "eq", 5),
    ("name", "in", []),
    ("name", "in", "fe-a"),
    ("name", "contains", "x" * 1001),
    ("name", "lt", "x"),
    ("class", "eq", "no_such_class"),
    ("lifecycle", "eq", "nonsense"),
    ("organization", "eq", "not-a-uuid"),
    ("criticality", "eq", "urgent"),
    ("criticality", "ge", 3),
    ("product_model", "eq", "x"),
    ("end_of_support", "eq", "2026-02-31"),
    ("end_of_support", "older_than", "30 days"),
    ("eol_status", "eq", "dead"),
    ("created_at", "gt", "yesterday"),
    ("last_seen_at", "is_set", "yes"),
    ("id", "eq", "nope"),
    ("attr:t_int", "eq", "10"),
    ("attr:t_int", "between", [1]),
    ("attr:t_dec", "lt", True),
    ("attr:t_bool", "eq", "true"),
    ("attr:t_bool", "gt", True),
    ("attr:t_date", "eq", "15/01/2026"),
    ("attr:t_ts", "eq", "now"),
    ("attr:t_dur", "lt", "4 hours"),
    ("attr:t_dur", "eq", "PT4H"),
    ("attr:t_enum", "eq", "purple"),
    ("attr:t_lookup", "eq", "ftp"),
    ("attr:t_ip", "eq", "10.1.2.300"),
    ("attr:t_ip", "in_subnet", "not a network"),
    ("attr:t_ref", "eq", "abc"),
    ("attr:t_json", "eq", {"k": 1}),
    ("attr:t_text", "in", ["x"] * 201),
]


def test_ac1_every_field_and_operator_with_a_right_and_a_wrong_value(estate: Estate) -> None:
    e = estate
    names = {"a": "fe-a", "b": "fe-b", "c": "fe-c"}

    async def scenario(api: Api) -> None:
        for field, op, value, expected in _cases(e):
            got = await found(api, {"field": field, "op": op, "value": value})
            assert got == {names[x] for x in expected}, (field, op, value, got)
        for field, op, value in WRONG:
            reply = await search(api, {"class": "server", "where": {"field": field, "op": op, "value": value}})
            assert reply.status == 422, (field, op, value, reply.status, reply.body)
        # Every operator of the format is covered, on every kind of field it applies to.
        covered = {(f, o) for f, o, _, _ in _cases(e)}
        assert {o for _, o in covered} >= {
            "eq", "ne", "lt", "le", "gt", "ge", "between", "in", "contains", "starts_with", "ends_with",
            "is_set", "older_than", "within_next", "in_subnet",
        }  # fmt: skip
        assert {f for f, _ in covered} >= {"attr:" + str(a["code"]) for a in ATTRIBUTES}
        # The subtree of an organization, and a class with its subclasses.
        sub = {"field": "organization", "op": "eq", "value": e.root, "subtree": True}
        assert await found(api, sub) == {"fe-a", "fe-b", "fe-c"}
        sub_in = {"field": "organization", "op": "in", "value": [e.child], "subtree": True}
        assert await found(api, sub_in) == {"fe-b"}
        assert "fe-vm" in await found(api, {"field": "class", "op": "eq", "value": "host"}, cls="host")
        assert await found(api, {"field": "class", "op": "eq", "value": "virtual_machine"}, cls="host") == {"fe-vm"}

    run(Settings(database_url=e.url), scenario)


def test_ac1_wrong_queries_are_422_with_a_plain_message_that_names_the_place(estate: Estate) -> None:
    async def scenario(api: Api) -> None:
        cases: list[tuple[dict[str, object], str]] = [
            ({"class": "server", "where": {"field": "nope", "op": "eq", "value": "x"}}, "where.field: there is no "),
            (
                {"class": "server", "where": {"and": [{"field": "name", "op": "eq", "value": "x"},
                                                      {"field": "attr:os_famly", "op": "eq", "value": "x"}]}},
                "where.and[1].field: there is no attribute os_famly",
            ),
            ({"where": {"field": "attr:address", "op": "is_set"}}, "choose a class"),
            ({"class": "nope"}, "class: there is no class"),
            ({"class": "server", "where": {"field": "attr:t_int", "op": "eq", "value": "x"}}, "must be a number"),
            ({"class": "server", "where": {"field": "name", "op": "between", "value": ["a", "b"]}}, "where.op"),
            ({"class": "server", "where": {"field": "identifier:serial", "op": "eq", "value": "x"}}, "later"),
            ({"class": "server", "sort": [{"field": "attr:t_json"}]}, "cannot be sorted"),
            ({"class": "server", "columns": ["name", "name"]}, "twice"),
            ({"class": "server", "columns": ["name", "attr:nope"]}, "columns[1]"),
        ]  # fmt: skip
        for query, words in cases:
            reply = await search(api, query)
            assert reply.status == 422, (query, reply.body)
            assert words in json.dumps(reply.body), (query, reply.body)
        # The shape is checked before the database: unknown keys, keys of later steps, wrong types.
        for query in (
            {"class": "server", "text": "db"},
            {"at": "2026-01-01"},
            {"nope": 1},
            {"v": 2},
            {"where": {"rel": "runs_on", "direction": "in"}},
            {"where": {"field": "name", "op": "like", "value": "x"}},
            {"where": {"and": []}},
            {"where": {"field": "name", "op": "eq", "value": "x", "extra": 1}},
            {"include_obsolete": "yes"},
        ):
            assert (await search(api, query)).status == 422, query
        assert (await api("POST", "/search/cis", body={"query": {}, "limit": 201})).status == 422
        assert (await api("POST", "/search/cis", body={"query": {}, "offset": 10_001})).status == 422
        assert (await api("POST", "/search/cis", body={"query": {}, "limit": 0})).status == 422

    run(Settings(database_url=estate.url), scenario)


# --- Groups, sort, columns and paging --------------------------------------------------------------------------------


def test_groups_and_or_not_nest_and_not_is_true_when_a_field_is_not_set(estate: Estate) -> None:
    async def scenario(api: Api) -> None:
        red = {"field": "attr:t_enum", "op": "eq", "value": "red"}
        assert await found(api, {"not": red}) == {"fe-b", "fe-c"}
        either = {"or": [red, {"field": "attr:t_int", "op": "ge", "value": 20}]}
        assert await found(api, either) == {"fe-a", "fe-b"}
        both = {"and": [either, {"not": {"field": "lifecycle", "op": "eq", "value": "maintenance"}}]}
        assert await found(api, both) == {"fe-a"}
        deep: dict[str, object] = {"field": "name", "op": "eq", "value": "fe-c"}
        for _ in range(5):
            deep = {"and": [deep]}
        assert await found(api, deep) == {"fe-c"}
        too_deep = {"and": [deep]}
        assert (await search(api, {"class": "server", "where": too_deep})).status == 422

    run(Settings(database_url=estate.url), scenario)


def test_sort_columns_paging_and_obsolete_items(estate: Estate) -> None:
    e = estate

    async def scenario(api: Api) -> None:
        # Default: name, the default columns, obsolete items left out.
        body = ok(await search(api, {"class": "server"}))
        assert body["total"] == 3 and body["limit"] == 50 and body["offset"] == 0
        assert body["columns"] == ["name", "class", "lifecycle", "organization", "criticality", "eol_status"]
        items = [as_dict(i) for i in body["items"]]  # type: ignore[attr-defined]
        assert [as_dict(i["cells"])["name"] for i in items] == ["fe-a", "fe-b", "fe-c"]
        first = as_dict(items[0]["cells"])
        assert first["class"] == "server" and first["lifecycle"] == "active" and first["criticality"] == "high"
        assert first["organization"] == {"id": e.root, "name": "Filter Root"} and first["eol_status"] == "ended"
        # Sort on an attribute (numbers as numbers), empty values last in both directions, then the id.
        for direction, expected in (("asc", ["fe-a", "fe-b", "fe-c"]), ("desc", ["fe-b", "fe-a", "fe-c"])):
            query = {"class": "server", "columns": ["name"], "sort": [{"field": "attr:t_int", "dir": direction}]}
            got = [as_dict(as_dict(i)["cells"])["name"] for i in ok(await search(api, query))["items"]]  # type: ignore[attr-defined]
            assert got == expected, direction
        sort = [{"field": "organization", "dir": "desc"}, {"field": "criticality", "dir": "desc"}]
        query = {"class": "server", "columns": ["name"], "sort": sort}
        got = [as_dict(as_dict(i)["cells"])["name"] for i in ok(await search(api, query))["items"]]  # type: ignore[attr-defined]
        assert got == ["fe-a", "fe-c", "fe-b"]
        # Columns: their values, in their order.
        cols = ["attr:t_int", "product_model", "os_model", "end_of_support", "id", "attr:t_json", "created_at"]
        query = {"class": "server", "columns": cols, "where": {"field": "id", "op": "eq", "value": e.a}}
        page = ok(await search(api, query))
        assert page["columns"] == cols
        cells = as_dict(as_dict(page["items"][0])["cells"])  # type: ignore[index]
        assert cells["attr:t_int"] == 10 and cells["attr:t_json"] == {"k": 1} and cells["id"] == e.a
        assert as_dict(cells["product_model"])["name"] == "Old box" and cells["end_of_support"] == "2020-01-01"
        # Paging with the total of the whole set.
        page = ok(await search(api, {"class": "server", "columns": ["name"]}, limit=1, offset=1))
        assert page["total"] == 3 and [as_dict(as_dict(i)["cells"])["name"] for i in page["items"]] == ["fe-b"]  # type: ignore[attr-defined]
        assert ok(await search(api, {"class": "server"}, offset=10_000))["items"] == []
        # Obsolete items only when asked; every class without a class.
        assert ok(await search(api, {"class": "server", "include_obsolete": True}))["total"] == 4
        assert ok(await search(api, {}))["total"] == 4  # the three servers and the VM

    run(Settings(database_url=e.url), scenario)


# --- Check, fields and the statement ---------------------------------------------------------------------------------


def test_check_fields_and_the_statement_for_plan_checks(estate: Estate, key: TestKey) -> None:
    async def scenario(api: Api) -> None:
        good = {"class": "server", "where": {"field": "attr:t_int", "op": "gt", "value": 1}}
        assert ok(await api("POST", "/search/check", body={"query": good})) == {"valid": True, "errors": []}
        bad = {"class": "server", "where": {"or": [good["where"], {"field": "attr:t_nope", "op": "is_set"}]}}
        check = ok(await api("POST", "/search/check", body={"query": bad}))
        assert check["valid"] is False and "where.or[1].field" in str(check["errors"])

        fields = await api("GET", "/classes/server/filter-fields")
        assert fields.status == 200
        by = {str(as_dict(f)["field"]): as_dict(f) for f in fields.body}  # type: ignore[attr-defined]
        assert {"name", "class", "lifecycle", "organization", "criticality", "eol_status", "attr:t_int"} <= set(by)
        assert by["attr:t_int"]["kind"] == "number" and "between" in by["attr:t_int"]["operators"]  # type: ignore[operator]
        assert {"code": "red", "label": "red"} in by["attr:t_enum"]["values"]  # type: ignore[operator]
        assert "https" in {as_dict(v)["code"] for v in by["attr:t_lookup"]["values"]}  # type: ignore[attr-defined]
        assert by["attr:t_json"]["sortable"] is False and by["attr:t_json"]["operators"] == ["is_set"]
        assert by["lifecycle"]["values"][0] == {"code": "planned", "label": "Planned"}  # type: ignore[index]
        # `address` is an IP address on ip_address and a text on locations: left out on ci, there on ip_address.
        on_ci = {str(as_dict(f)["field"]) for f in (await api("GET", "/classes/ci/filter-fields")).body}  # type: ignore[attr-defined]
        assert "attr:t_int" in on_ci and "attr:address" not in on_ci
        on_ip = {str(as_dict(f)["field"]) for f in (await api("GET", "/classes/ip_address/filter-fields")).body}  # type: ignore[attr-defined]
        assert "attr:address" in on_ip
        assert (await api("GET", "/classes/nope/filter-fields")).status == 404

        text = json.dumps({"class": "server", "where": {"field": "name", "op": "contains", "value": "secret-word"}})
        statement = ok(await api("GET", f"/search/sql?query={text}"))
        assert "secret-word" not in str(statement["sql"]) and "$1 #>" in str(statement["sql"])
        assert (await api("GET", "/search/sql?query={bad")).status == 422

    run(Settings(database_url=estate.url), scenario)

    admin = token(key, "root", "admin")
    reader = token(key, "rita", "risk-manager")

    async def signed_in(api: Api) -> None:
        text = json.dumps({"class": "server"})
        assert (await api("GET", f"/search/sql?query={text}", token=reader)).status == 403
        assert (await api("GET", f"/search/sql?query={text}", token=admin)).status == 200

    run(oidc(estate.url), signed_in, FakeIssuer([key]))


# --- The hostile set (design section 2.8) ----------------------------------------------------------------------------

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
    f"{MARK}_",
    f"/* {MARK} */",
    f"{MARK}; drop table cmdb.ci",
    f"x' || pg_sleep(1) || '{MARK}",
    f"{MARK}$$; select 1; $$",
    f"attr:{MARK}'--",
    f"attr:t_str') or ('{MARK}",
    f"identifier:{MARK}",
    f"{MARK}:{MARK}",
    f"name {MARK}",
    f"{{where}}{MARK}",
    f"c.id {MARK}",
    MARK + "a" * 5000,
]
WRONG_TYPES: list[object] = [1, 2.5, True, None, [], {}, [[MARK]], {"k": MARK}, [MARK] * 3]


def _hostile_queries(e: Estate) -> list[object]:
    queries: list[object] = [[], MARK, 1, None, True]
    for h in [*HOSTILE, *WRONG_TYPES]:
        queries += [
            {"class": "server", "where": {"field": h, "op": "eq", "value": "x"}},
            {"class": "server", "where": {"field": "name", "op": h, "value": "x"}},
            {"class": "server", "where": {"field": "attr:t_str", "op": "eq", "value": h}},
            {"class": "server", "where": {"field": "attr:t_str", "op": "in", "value": [h, "x"]}},
            {"class": "server", "where": {"field": "name", "op": "contains", "value": h}},
            {"class": "server", "where": {"field": "attr:t_int", "op": "between", "value": [h, h]}},
            {"class": "server", "where": {"field": "attr:t_date", "op": "older_than", "value": h}},
            {"class": "server", "where": {"field": "attr:t_ip", "op": "in_subnet", "value": h}},
            {"class": "server", "where": {"field": "organization", "op": "eq", "value": e.root, "subtree": h}},
            {"class": "server", "where": {"field": "name", "op": "is_set", "value": h}},
            {"class": h},
            {"class": "server", "sort": [{"field": h}]},
            {"class": "server", "sort": [{"field": "name", "dir": h}]},
            {"class": "server", "sort": h},
            {"class": "server", "columns": [h]},
            {"class": "server", "columns": h},
            {"class": "server", "v": h},
            {"class": "server", "include_obsolete": h},
            {"class": "server", "where": h},
            {"class": "server", "where": {"and": h}},
            {"class": "server", "where": {"and": [{"or": [{"not": {"field": "name", "op": "eq", "value": h}}]}]}},
            {"class": "server", "where": {"and": [{"or": [{"not": {"field": h, "op": h, "value": h}}]}]}},
        ]
        if isinstance(h, str):
            queries += [
                {h: 1},
                {"class": "server", "where": {h: [{"field": "name", "op": "eq", "value": "x"}]}},
                {"class": "server", "where": {"field": "name", "op": "eq", "value": "x", h: 1}},
                {"class": "server", "sort": [{"field": "name", h: "asc"}]},
            ]
    return queries


def test_hostile_set_gives_an_error_or_a_normal_answer_and_never_reaches_the_sql_text(estate: Estate) -> None:
    """Against the database functions directly (a stored query does not pass the API model), as the owner."""
    e = estate
    before = scalar(e.url, "select count(*) from cmdb.ci")
    answered = refused = 0
    with psycopg.connect(e.url) as conn:
        for query in _hostile_queries(e):
            try:
                with conn.transaction():
                    row = conn.execute(b"select cmdb.search_json(%s, 50, 0)", (Jsonb(query),)).fetchone()
                    text = conn.execute(b"select cmdb.filter_sql(%s)", (Jsonb(query),)).fetchone()
                assert row is not None and text is not None
                assert MARK not in str(text[0]), (query, text[0])
                assert 0 <= as_dict(row[0])["total"] <= 5, query  # type: ignore[operator]
                answered += 1
            except psycopg.Error as exc:
                assert exc.sqlstate == "CMD01", (query, exc.sqlstate, str(exc))
                refused += 1
            check = conn.execute(b"select cmdb.filter_check(%s)", (Jsonb(query),)).fetchone()
            assert check is not None and isinstance(check[0], list)
    assert answered > 50 and refused > 300, (answered, refused)
    assert scalar(e.url, "select count(*) from cmdb.ci") == before


def test_hostile_set_through_the_api_is_422_or_200_never_500(estate: Estate) -> None:
    e = estate

    async def scenario(api: Api) -> None:
        for query in _hostile_queries(e)[:400]:
            reply = await api("POST", "/search/cis", body={"query": query})
            assert reply.status in (200, 422), (query, reply.status, reply.body)
            check = await api("POST", "/search/check", body={"query": query})
            assert check.status in (200, 422), (query, check.status, check.body)

    run(Settings(database_url=e.url), scenario)


def test_the_engine_runs_as_the_caller_and_never_writes(estate: Estate) -> None:
    """No SECURITY DEFINER function (rule 4) and the search function is STABLE: PostgreSQL refuses a write in it."""
    with psycopg.connect(estate.url) as conn:
        rows = conn.execute(
            b"select p.proname, p.prosecdef, p.provolatile "
            b"from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'cmdb' and (p.proname like 'filter%%' or p.proname like 'search%%')"
        ).fetchall()
    found = {name: (definer, volatile) for name, definer, volatile in rows}
    assert {"filter_fields", "filter_check", "filter_where", "filter_sql", "search_json"} <= set(found)
    assert not any(definer for definer, _ in found.values())
    assert found["search_json"][1] == "s"


# --- Cost guards -----------------------------------------------------------------------------------------------------


def _guards() -> list[tuple[object, int, int]]:
    """(query, limit, offset) that the database refuses."""
    test = {"field": "name", "op": "eq", "value": "x"}
    nested: dict[str, object] = test
    for _ in range(6):
        nested = {"not": nested}
    return [
        ({"where": {"and": [test] * 51}}, 50, 0),
        ({"where": nested}, 50, 0),
        ({"where": {"field": "name", "op": "in", "value": ["x"] * 201}}, 50, 0),
        ({"columns": ["name"] * 31}, 50, 0),
        ({"sort": [{"field": "name"}, {"field": "id"}, {"field": "class"}, {"field": "lifecycle"}]}, 50, 0),
        ({"where": {"field": "name", "op": "eq", "value": "x" * 33_000}}, 50, 0),
        ({}, 201, 0),
        ({}, 0, 0),
        ({}, 50, 10_001),
    ]


def test_cost_guards_in_the_database_and_in_the_api(estate: Estate) -> None:
    with psycopg.connect(estate.url) as conn:
        for query, limit, offset in _guards():
            with pytest.raises(psycopg.Error) as caught, conn.transaction():
                conn.execute(b"select cmdb.search_json(%s, %s, %s)", (Jsonb(query), limit, offset))
            assert caught.value.sqlstate == "CMD01", query
        # At the limits, it runs.
        test = {"field": "name", "op": "eq", "value": "x"}
        nested: dict[str, object] = test
        for _ in range(5):
            nested = {"not": nested}
        for query in ({"where": {"and": [test] * 49}}, {"where": nested}, {"columns": ["name", "id"]}):
            conn.execute(b"select cmdb.search_json(%s, 200, 10000)", (Jsonb(query),))

    async def scenario(api: Api) -> None:
        for query, limit, offset in _guards():
            reply = await api("POST", "/search/cis", body={"query": query, "limit": limit, "offset": offset})
            assert reply.status == 422, (query, reply.body)

    run(Settings(database_url=estate.url), scenario)


def test_a_search_over_its_time_limit_is_cancelled_with_a_plain_503(postgres: Postgres) -> None:
    url = _fresh(postgres, "filter_slow")

    async def first(api: Api) -> None:
        await _post(api, "/cis", {"class": "server", "name": "slow-0"})

    run(Settings(database_url=url), first)
    with psycopg.connect(url) as conn:
        conn.execute(b"set session_replication_role = replica")  # test data only: no triggers, no history
        conn.execute(
            b"insert into cmdb.ci (class_id, name, org_id, attrs) "
            b"select c.class_id, 'slow-' || g, c.org_id, jsonb_build_object('n', md5(g::text)) "
            b"from cmdb.ci c, generate_series(1, 60000) g where c.name = 'slow-0'"
        )
    query = {"class": "server", "where": {"field": "name", "op": "contains", "value": "99"},
             "sort": [{"field": "name", "dir": "desc"}]}  # fmt: skip

    async def slow(api: Api) -> None:
        reply = await search(api, query)
        assert reply.status == 503, reply.body
        assert as_dict(reply.body)["detail"] == "this search takes too long; add a class or a condition"
        # The limit belongs to the transaction of the search only.
        assert (await api("GET", "/cis?limit=1")).status == 200

    run(Settings(database_url=url, search_timeout_ms=1), slow)

    async def normal(api: Api) -> None:
        assert ok(await search(api, query))["total"] > 0

    run(Settings(database_url=url), normal)


# --- Tenancy: the leak checks of a POST (the leak suite calls only GET operations) ----------------------------------


def test_a_scoped_caller_never_gets_an_item_a_total_or_a_sort_position_of_another_unit(
    postgres: Postgres, key: TestKey
) -> None:
    url = _fresh(postgres, "filter_rls")
    e = build(url)
    alma = token(key, "alma", "product-owner")
    admin = token(key, "root", "admin")
    reader = token(key, "rita", "risk-manager")
    queries: list[dict[str, object]] = [
        {},
        {"include_obsolete": True},
        {"class": "application"},
        {"where": {"field": "name", "op": "contains", "value": "zeta"}},
        {"where": {"field": "organization", "op": "eq", "value": e.health}},
        {"where": {"field": "organization", "op": "eq", "value": e.group, "subtree": True}},
        {"where": {"field": "organization", "op": "in", "value": [e.health, e.group, e.it], "subtree": True}},
        {"where": {"field": "id", "op": "in", "value": [e.zeta_app, e.zeta_inst]}},
        {"where": {"field": "attr:ha_mode", "op": "eq", "value": "none"}, "columns": ["name", "attr:ha_mode"]},
        {"where": {"or": [{"field": "name", "op": "starts_with", "value": "zeta"},
                          {"not": {"field": "name", "op": "contains", "value": "alpha"}}]}},
        {"sort": [{"field": "organization"}, {"field": "name", "dir": "desc"}],
         "columns": ["name", "organization", "class", "id", "criticality", "eol_status", "updated_at"]},
    ]  # fmt: skip

    async def scenario(api: Api) -> None:
        listed = ok(await api("GET", "/cis?limit=200", token=alma))
        visible = {str(as_dict(i)["name"]) for i in listed["items"]}  # type: ignore[attr-defined]
        assert "it-esx" in visible and not any("zeta" in v for v in visible)
        for query in queries:
            reply = await search(api, {"columns": ["name"], **query}, token=alma, limit=200)
            assert_no_leak(e, f"POST /search/cis {query}", reply)
            page = ok(reply)
            got = {str(as_dict(as_dict(i)["cells"])["name"]) for i in page["items"]}  # type: ignore[attr-defined]
            assert got <= visible and page["total"] == len(got), (query, page)
        everything = ok(await search(api, {"columns": ["name"]}, token=alma, limit=200))
        assert everything["total"] == listed["total"]
        # Sort positions: one item per page gives the same order as the full list, with no gap for hidden items.
        order = [as_dict(as_dict(i)["cells"])["name"] for i in everything["items"]]  # type: ignore[attr-defined]
        for n, name in enumerate(order):
            one = ok(await search(api, {"columns": ["name"]}, token=alma, limit=1, offset=n))
            assert one["total"] == len(order) and as_dict(as_dict(one["items"][0])["cells"])["name"] == name  # type: ignore[index]
        hidden = {"where": {"field": "id", "op": "eq", "value": e.zeta_app}}
        assert ok(await search(api, hidden, token=alma))["total"] == 0
        # The other calls of the engine leak nothing either; the statement is for administrators.
        check = await api("POST", "/search/check", body={"query": queries[5]}, token=alma)
        assert_no_leak(e, "POST /search/check", check)
        assert ok(check)["valid"] is True
        assert_no_leak(e, "filter fields", await api("GET", "/classes/application/filter-fields", token=alma))
        statement = await api("GET", f"/search/sql?query={json.dumps(hidden)}", token=admin)
        assert e.zeta_app not in str(ok(statement)["sql"])
        # The same queries find the items of unit B for an administrator: the filters work, the scope hides them.
        assert ok(await search(api, hidden, token=admin))["total"] == 1
        zeta = ok(await search(api, queries[3], token=admin))
        assert zeta["total"] >= 2
        # A search is a read: a reader runs it; a token with no role is refused.
        assert (await search(api, {}, token=reader)).status == 200
        assert (await api("POST", "/cis", body={"class": "server", "name": "no"}, token=reader)).status == 403
        nobody = token(key, "nobody", "offline_access")
        assert (await search(api, {}, token=nobody)).status == 403

    run(oidc(url), scenario, FakeIssuer([key]))
    # The log of API calls (written after the responses, flushed when the app stops) keeps the refused search and
    # the refused write, and no search that ran.
    with psycopg.connect(url) as conn:
        rows = conn.execute(b"select route, status from audit.api_call where method = 'POST'").fetchall()
    assert ("/search/cis", 200) not in rows and ("/search/check", 200) not in rows
    assert ("/search/cis", 403) in rows and ("/cis", 403) in rows


# --- Plans on the large seed (docs/data-access.md rule 7) ------------------------------------------------------------

PAGE_MS = 5_000  # well under the time limit of a search (10 s)


def _large_queries(finance: str) -> dict[str, dict[str, object]]:
    return {
        "column filter": {"class": "server", "where": {"field": "lifecycle", "op": "eq", "value": "active"}},
        "attribute, GIN": {"class": "host", "where": {"field": "attr:os_family", "op": "eq", "value": "linux"},
                           "columns": ["name", "organization", "attr:os_family", "eol_status"]},
        "attribute range": {"class": "host", "where": {"field": "attr:memory_mb", "op": "ge", "value": 4096},
                            "sort": [{"field": "attr:memory_mb", "dir": "desc"}]},
        "name part": {"where": {"field": "name", "op": "contains", "value": "srv-01"}},
        "groups": {"where": {"or": [{"field": "organization", "op": "eq", "value": finance, "subtree": True},
                                    {"not": {"field": "criticality", "op": "is_set"}}]},
                   "sort": [{"field": "organization"}, {"field": "criticality", "dir": "desc"}]},
        "all, by end of support": {"sort": [{"field": "end_of_support"}], "columns": ["name", "end_of_support"]},
    }  # fmt: skip


def test_pages_on_the_large_seed_as_the_owner_and_as_a_scoped_caller(postgres: Postgres) -> None:
    """Set CAIRN_SEARCH_EXPLAIN to a file name to keep the times and plans."""
    url = _fresh(postgres, "filter_large")
    assert demo.load(url, large=True) >= 5_000
    plans: list[str] = []
    with psycopg.connect(url) as conn:
        orgs = conn.execute(
            b"select array_agg(id)::text, (array_agg(id) filter (where external_id = 'demo-org-finance'))[1]::text "
            b"from party.party where kind = 'organization' and (external_id = 'demo-org-finance' or shared_read)"
        ).fetchone()
        assert orgs is not None
        for who in ("owner", "scoped"):
            with conn.transaction():
                if who == "scoped":
                    conn.execute(b"select set_config('cairn.read_orgs', %s, true)", (orgs[0],))
                    conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
                    conn.execute(b"set local role cairn_scoped")
                for label, query in _large_queries(orgs[1]).items():
                    run_sql = b"select cmdb.search_json(%s, 50, 0)"
                    conn.execute(run_sql, (Jsonb(query),)).fetchone()  # warm
                    start = time.perf_counter()
                    row = conn.execute(run_sql, (Jsonb(query),)).fetchone()
                    elapsed_ms = (time.perf_counter() - start) * 1000
                    assert row is not None and elapsed_ms < PAGE_MS, (who, label, elapsed_ms)
                    total = as_dict(row[0])["total"]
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
    out = os.environ.get("CAIRN_SEARCH_EXPLAIN")
    if out:
        Path(out).write_text("\n".join(plans), encoding="utf-8")


# --- Review of step 1: values that stopped the statement, `not` of a test on a field that is not set, the time limit
# of a signed-in caller, and the routes that read by POST ---------------------------------------------------------


def test_a_huge_duration_a_nul_or_a_broken_character_is_422_never_500(estate: Estate) -> None:
    """`now() - P200000Y` is out of the range of a timestamp; PostgreSQL cannot hold a NUL or a lone surrogate in jsonb.
    Each one stopped the statement (500) before the review."""
    huge = [
        {"field": "created_at", "op": "older_than", "value": "P200000Y"},
        {"field": "last_seen_at", "op": "within_next", "value": "P300000Y"},
        {"field": "end_of_support", "op": "within_next", "value": "P300000Y"},
        {"field": "attr:t_date", "op": "older_than", "value": "PT9999999999H"},
        {"field": "attr:t_ts", "op": "within_next", "value": "P400000D"},
    ]
    with psycopg.connect(estate.url) as conn:
        for where in huge:
            with pytest.raises(psycopg.Error) as caught, conn.transaction():
                conn.execute(b"select cmdb.search_json(%s, 50, 0)", (Jsonb({"class": "server", "where": where}),))
            assert caught.value.sqlstate == "CMD01" and "1,000 years" in str(caught.value), where
        # At the limit, it runs.
        at_limit = {"class": "server", "where": {"field": "created_at", "op": "older_than", "value": "P1000Y"}}
        row = conn.execute(b"select cmdb.search_json(%s, 50, 0)", (Jsonb(at_limit),)).fetchone()
        assert row is not None and as_dict(row[0])["total"] == 0

    async def scenario(api: Api) -> None:
        bad: list[dict[str, object]] = [{"class": "server", "where": w} for w in huge]
        for text in ("a\x00b", "\ud800", "x\udfff"):
            bad += [
                {"class": "server", "where": {"field": "attr:t_str", "op": "eq", "value": text}},
                {"class": "server", "where": {"field": "name", "op": "in", "value": ["ok", text]}},
            ]
        for query in bad:
            reply = await api("POST", "/search/cis", body={"query": query})
            assert reply.status == 422, (query, reply.status)
            check = await api("POST", "/search/check", body={"query": query})
            assert check.status == 422 or as_dict(check.body)["valid"] is False, (query, check.status)
            sql_reply = await api("GET", f"/search/sql?query={json.dumps(query)}")
            assert sql_reply.status == 422, (query, sql_reply.status)

    run(Settings(database_url=estate.url), scenario)


def test_not_of_a_test_on_a_field_that_is_not_set_is_true(estate: Estate) -> None:
    """fe-c has none of the attributes: the bare test is null there, and `not` must turn it into true."""

    async def scenario(api: Api) -> None:
        ten = {"field": "attr:t_int", "op": "eq", "value": 10}
        assert await found(api, ten) == {"fe-a"}
        assert await found(api, {"not": ten}) == {"fe-b", "fe-c"}
        oracle = {"field": "attr:t_text", "op": "contains", "value": "oracle"}
        assert await found(api, {"not": oracle}) == {"fe-b", "fe-c"}
        both = {"or": [ten, {"field": "attr:t_int", "op": "eq", "value": 20}]}
        assert await found(api, {"not": both}) == {"fe-c"}
        assert await found(api, {"not": {"not": ten}}) == {"fe-a"}
        early = {"field": "attr:t_date", "op": "lt", "value": TODAY.isoformat()}
        assert await found(api, {"and": [{"not": early}, {"not": ten}]}) == {"fe-b", "fe-c"}

    run(Settings(database_url=estate.url), scenario)


def test_the_time_limit_holds_for_a_signed_in_scoped_caller_and_ends_with_the_search(
    postgres: Postgres, key: TestKey
) -> None:
    """With sign-in on, the time limit is set in the same set-up statement as the caller's scope (SET_CALLER_TIMED)."""
    url = _fresh(postgres, "filter_slow_rls")
    e = build(url)
    with psycopg.connect(url) as conn:
        conn.execute(b"set session_replication_role = replica")  # test data only: no triggers, no history
        conn.execute(
            b"insert into cmdb.ci (class_id, name, org_id, attrs) "
            b"select c.class_id, 'slow-' || g, %s, jsonb_build_object('n', md5(g::text)) "
            b"from cmdb.ci c, generate_series(1, 60000) g where c.id = %s",
            (e.retail, e.alpha_app),
        )
    alma = token(key, "alma", "product-owner")
    query = {"where": {"field": "name", "op": "contains", "value": "99"}, "sort": [{"field": "name", "dir": "desc"}]}

    async def slow(api: Api) -> None:
        reply = await search(api, query, token=alma)
        assert reply.status == 503, reply.body
        assert as_dict(reply.body)["detail"] == "this search takes too long; add a class or a condition"
        # The limit ends with the transaction of the search: the next requests on the pool run normally.
        for _ in range(3):
            assert (await api("GET", "/cis?limit=200", token=alma)).status == 200

    run(replace(oidc(url), search_timeout_ms=1), slow, FakeIssuer([key]))

    async def normal(api: Api) -> None:
        page = ok(await search(api, query, token=alma))
        assert int(str(page["total"])) > 0
        assert not any(n in json.dumps(page) for n in ("zeta", e.health))

    run(oidc(url), normal, FakeIssuer([key]))


def test_only_the_two_search_posts_read_by_post() -> None:
    """The mark `x-cairn-read-only` opens a POST to every role and keeps it out of the log of API calls: a write that
    carried it would be open to readers and hidden from the log. Only the two searches carry it."""
    from cairn.app import create_app
    from cairn.auth.api import is_read_only

    def routes(items: list[object]) -> Iterator[object]:
        for item in items:
            inner = getattr(item, "original_router", None) or item
            if hasattr(inner, "routes"):
                yield from routes(list(inner.routes))
            else:
                yield item

    app = create_app(Settings(database_url="postgresql://?host=/nonexistent"))
    every = list(routes(list(app.routes)))
    assert len(every) > 100
    marked = {
        (method, str(getattr(route, "operation_id", "")))
        for route in every
        if is_read_only(route)
        for method in getattr(route, "methods", set())
    }
    assert marked == {("POST", "search_cis"), ("POST", "check_query")}
    spec = json.loads((Path(__file__).parent.parent / "openapi.json").read_text(encoding="utf-8"))
    in_spec = {
        (method.upper(), str(operation.get("operationId")), path)
        for path, item in spec["paths"].items()
        for method, operation in item.items()
        if isinstance(operation, dict) and operation.get("x-cairn-read-only") is True
    }
    assert in_spec == {("POST", "search_cis", "/search/cis"), ("POST", "check_query", "/search/check")}
    assert not is_read_only(None) and not is_read_only(object())
