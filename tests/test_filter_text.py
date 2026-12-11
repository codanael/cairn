"""Phase 6, step 3: search inside attributes (roadmap 6.1, design section 2.6, migration 0058).

- The key `text` of a query: each word (at most 5) is a part of the name, of a text or number value of the attributes
  (`cmdb.ci_search_text`) or of the value of an identifier. A part of an attribute value, of an IP address and of a
  serial number finds the item. `%`, `_` and `\\` are plain characters. Case is ignored.
- `GET /cis?q=...&everywhere=true`: the same search for the item list ("Name / Everywhere").
- A scoped caller never finds an item of another unit, by its attributes or by its identifiers.
- The hostile set of design section 2.8 for `text`: an error or a normal answer, and never in the SQL text.
- `cmdb.ci_search_text` is honestly IMMUTABLE: it reads no table and gives the same answer under other settings.
- On the large seed: the plans use the two trigram indexes, as the owner and as a scoped caller; creating the indexes
  takes a few seconds; writing 2,000 items with the indexes stays within the margin of docs/data-access.md.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from cairn import demo, migrate
from cairn.cmdb import store
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import assert_no_leak, build, token

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "filter text test"}
MIGRATION = Path(__file__).parents[1] / "src/cairn/migrations/0058_filter_text.sql"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("filter-text-key-1")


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


async def search(api: Api, query: dict[str, object], token: str | None = None, **page: object) -> Answer:
    return await api("POST", "/search/cis", body={"query": query, **page}, token=token)


def _names(page: dict[str, object]) -> list[str]:
    return [str(as_dict(as_dict(i)["cells"])["name"]) for i in page["items"]]  # type: ignore[attr-defined]


async def found(api: Api, text: str, token: str | None = None, **query: object) -> set[str]:
    reply = await search(api, {"text": text, "columns": ["name"], **query}, token, limit=200)
    assert reply.status == 200, (text, reply.body)
    page = as_dict(reply.body)
    names = _names(page)
    assert page["total"] == len(names), page
    return set(names)


async def listed(api: Api, q: str, token: str | None = None, everywhere: bool = True, **more: str) -> set[str]:
    params = {"limit": "200", "q": q, **more} | ({"everywhere": "true"} if everywhere else {})
    reply = await api("GET", "/cis?" + urlencode(params), token=token)
    assert reply.status == 200, (q, reply.body)
    return {str(as_dict(i)["name"]) for i in as_dict(reply.body)["items"]}  # type: ignore[attr-defined]


# --- The demo estate, with a few more facts ---------------------------------------------------------------------------


@dataclass
class Demo:
    url: str
    ci: dict[str, str]


def _demo(url: str) -> Demo:
    assert demo.load(url) > 0
    with psycopg.connect(url) as conn:
        ci = {str(n): str(i) for n, i in conn.execute(b"select name, id from cmdb.ci where deleted_at is null")}

    async def scenario(api: Api) -> None:
        for attr in ({"code": "t_note", "label": "Note", "data_type": "string"},
                     {"code": "t_ip", "label": "Address", "data_type": "ip"},
                     {"code": "t_flag", "label": "Flag", "data_type": "bool"}):  # fmt: skip
            ok(await api("POST", "/metamodel/classes/host/attributes", body=attr, headers=ACTOR), 201)
        changes = {
            "demo-esx-01": {"t_note": "Rack 50%_B Oracle-PROD", "t_ip": "10.42.7.19", "t_flag": True},
            "demo-esx-02": {"t_note": "rack 50xyB back\\slash", "t_ip": "10.42.8.20"},
            "demo-esx-03": {"t_note": "plain"},
        }
        for name, attrs in changes.items():
            current = ok(await api("GET", f"/cis/{ci[name]}"))
            body = {"attrs": {**as_dict(current["attrs"]), **attrs}, "row_version": current["row_version"]}
            ok(await api("PATCH", f"/cis/{ci[name]}", body=body, headers=ACTOR))
        for name, kind, value in [
            ("demo-esx-01", "serial_number", "SN-XQ-77812"),
            ("demo-esx-02", "mac_address", "AA-BB-CC-00-11-22"),
            ("demo-vm-crm-01", "hostname", "Crm-Front.Example"),
        ]:
            reply = await api("POST", f"/cis/{ci[name]}/identifiers", body={"kind": kind, "value": value},
                              headers=ACTOR)  # fmt: skip
            ok(reply, 201)
        # A deleted item is never found.
        body = {"class": "server", "name": "txt-deleted", "attrs": {"t_note": "gone-qwz"}}
        gone = str(ok(await api("POST", "/cis", body=body, headers=ACTOR), 201)["id"])
        ok(await api("POST", f"/cis/{gone}/identifiers", body={"kind": "serial_number", "value": "SN-GONE-QWZ"},
                     headers=ACTOR), 201)  # fmt: skip
        reply = await api("DELETE", f"/cis/{gone}", headers=ACTOR)
        assert reply.status in (200, 204), reply.body

    run(Settings(database_url=url), scenario)
    return Demo(url, ci)


@pytest.fixture(scope="module")
def estate(postgres: Postgres) -> Iterator[Demo]:
    yield _demo(_fresh(postgres, "filter_text"))


# --- AC1: a part of an attribute value, of an IP address and of a serial number finds the item ------------------------


def test_ac1_a_part_of_an_attribute_an_ip_address_or_a_serial_number_finds_the_item(estate: Demo) -> None:
    async def scenario(api: Api) -> None:
        # A part of a text attribute, case ignored.
        assert await found(api, "oracle-prod") == {"demo-esx-01"}
        assert await found(api, "ORACLE") == {"demo-esx-01"}
        # A part of an IP address.
        assert await found(api, "42.7.1") == {"demo-esx-01"}
        assert await found(api, "10.42.") == {"demo-esx-01", "demo-esx-02"}
        # A part of a serial number, of a MAC address and of a host name, as written.
        assert await found(api, "xq-778") == {"demo-esx-01"}
        assert await found(api, "bb-cc-00") == {"demo-esx-02"}
        assert await found(api, "crm-front") == {"demo-vm-crm-01"}
        # A number value and a list value (the stored code).
        assert {"demo-esx-01", "demo-esx-02"} <= await found(api, "524288")
        assert "demo-vm-crm-01" in await found(api, "windows")
        # The name is searched too.
        assert await found(api, "demo-esx-0") == {"demo-esx-01", "demo-esx-02", "demo-esx-03", "demo-esx-04"}
        # Every word must be found, each in the name, an attribute or an identifier.
        assert await found(api, "esx  xq-77812\t10.42.7.19") == {"demo-esx-01"}
        assert await found(api, "oracle no-such-word") == set()
        # A boolean is not text: "true" does not find the item whose t_flag is true.
        assert "demo-esx-01" not in await found(api, "true")
        # With a class, a filter and the other keys.
        assert await found(api, "10.42.", **{"class": "virtual_machine"}) == set()
        where = {"field": "attr:t_note", "op": "contains", "value": "oracle"}
        assert await found(api, "10.42.", **{"class": "server", "where": where}) == {"demo-esx-01"}
        # Short words work (they scan).
        assert await found(api, "xq") == {"demo-esx-01"}
        # A blank text finds every item, as no text.
        everything = ok(await search(api, {}))["total"]
        assert ok(await search(api, {"text": " \t "}))["total"] == everything
        assert ok(await search(api, {"text": None}))["total"] == everything
        # A deleted item is never found, by its attributes or its identifiers.
        assert await found(api, "qwz") == set()
        assert await found(api, "qwz", include_obsolete=True) == set()

    run(Settings(database_url=estate.url), scenario)


def test_like_special_characters_are_plain(estate: Demo) -> None:
    async def scenario(api: Api) -> None:
        assert await found(api, "50%_b") == {"demo-esx-01"}  # as LIKE, it would find "50xyB" too
        assert await found(api, "50%") == {"demo-esx-01"}
        assert await found(api, "%") == {"demo-esx-01"}
        assert await found(api, "back\\slash") == {"demo-esx-02"}
        assert await found(api, "\\") == {"demo-esx-02"}
        assert "demo-esx-02" not in await found(api, "50_")
        assert await found(api, "_") >= {"demo-esx-01"}  # names have no "_": the note of esx-01 has one

    run(Settings(database_url=estate.url), scenario)


def test_the_item_list_searches_everywhere_on_request(estate: Demo) -> None:
    async def scenario(api: Api) -> None:
        assert await listed(api, "oracle-prod") == {"demo-esx-01"}
        assert await listed(api, "xq-778") == {"demo-esx-01"}
        assert await listed(api, "42.7.19") == {"demo-esx-01"}
        assert await listed(api, "50%_b") == {"demo-esx-01"}
        assert await listed(api, "esx xq") == {"demo-esx-01"}
        # Without `everywhere`, `q` is a part of the name only, as before.
        assert await listed(api, "oracle", everywhere=False) == set()
        assert await listed(api, "demo-esx-01", everywhere=False) == {"demo-esx-01"}
        # With the other filters of the list.
        assert await listed(api, "10.42.", **{"class": "virtual_machine"}) == set()
        assert await listed(api, "10.42.", **{"class": "server"}) == {"demo-esx-01", "demo-esx-02"}
        # More than 5 words: 422 with a plain message.
        reply = await api("GET", "/cis?q=a%20b%20c%20d%20e%20f&everywhere=true")
        assert reply.status == 422 and "5 words" in json.dumps(reply.body), reply.body
        # Without q, everywhere changes nothing.
        all_items = ok(await api("GET", "/cis?limit=1"))["total"]
        assert ok(await api("GET", "/cis?limit=1&everywhere=true"))["total"] == all_items

    run(Settings(database_url=estate.url), scenario)


def test_a_wrong_text_is_422_with_a_plain_message(estate: Demo) -> None:
    refused: list[tuple[object, str]] = [
        ("a b c d e f", "5 words"),
        ("x" * 201, "200"),
        (5, "text"),
        (["oracle"], "text"),
        ({"q": "oracle"}, "text"),
        (True, "text"),
    ]
    with psycopg.connect(estate.url) as conn:
        for text, words in refused:
            with pytest.raises(psycopg.Error) as caught, conn.transaction():
                conn.execute(b"select cmdb.search_json(%s)", (Jsonb({"text": text}),))
            assert caught.value.sqlstate == "CMD01", text
            assert "text" in str(caught.value) and words in str(caught.value), str(caught.value)

    async def scenario(api: Api) -> None:
        for text, _ in refused:
            reply = await search(api, {"text": text})
            assert reply.status == 422, (text, reply.body)
            check = await api("POST", "/search/check", body={"query": {"text": text}})
            assert check.status in (200, 422), check.body
        # 5 words, 200 characters: fine.
        assert ok(await search(api, {"text": "a b c d e"}))["total"] >= 0
        assert ok(await search(api, {"text": "x" * 200}))["total"] == 0
        assert ok(await api("POST", "/search/check", body={"query": {"text": "esx 10.42."}}))["valid"] is True

    run(Settings(database_url=estate.url), scenario)


# --- The hostile set (design section 2.8) for `text` -----------------------------------------------------------------

MARK = "zq9mark"
HOSTILE: list[object] = [
    f"{MARK}'",
    f"{MARK}' or '1'='1",
    f"{MARK}'; drop table cmdb.ci; --",
    f"{MARK}$1",
    f"$1 {MARK}",
    f"{MARK}%",
    f"{MARK}_",
    f"{MARK}\\",
    f"{MARK}\\' --",
    f'{MARK}"',
    f"{MARK}/*",
    f"{MARK}*/",
    f"{MARK})) or true or ((",
    f"{MARK}é中\U0001f600",
    f"{MARK} %L %s %1$s",
    f"{MARK}\n--",
    MARK * 30,
    MARK * 3000,
    f"{MARK} " * 6,
]
WRONG_TYPES: list[object] = [1, 2.5, True, [], {}, [MARK], {"k": MARK}]


def _hostile_queries() -> list[object]:
    queries: list[object] = []
    for h in [*HOSTILE, *WRONG_TYPES]:
        queries += [
            {"text": h},
            {"class": "server", "text": h, "where": {"field": "name", "op": "is_set"}},
            {"text": h, "sort": [{"field": "name", "dir": "desc"}], "columns": ["name", "attr:fqdn"]},
        ]
    return queries


def test_hostile_text_gives_an_error_or_a_normal_answer_and_never_reaches_the_sql_text(estate: Demo) -> None:
    with psycopg.connect(estate.url) as conn:
        before = conn.execute(b"select count(*), (select count(*) from cmdb.ci_identifier) from cmdb.ci").fetchone()
    answered = refused = 0
    with psycopg.connect(estate.url) as conn:
        for query in _hostile_queries():
            try:
                with conn.transaction():
                    row = conn.execute(b"select cmdb.search_json(%s, 50, 0)", (Jsonb(query),)).fetchone()
                    text = conn.execute(b"select cmdb.filter_sql(%s)", (Jsonb(query),)).fetchone()
                assert row is not None and text is not None
                assert MARK not in str(text[0]) and "drop table" not in str(text[0]), (query, text[0])
                assert as_dict(row[0])["total"] == 0, query  # no item holds the mark
                answered += 1
            except psycopg.Error as exc:
                assert exc.sqlstate == "CMD01", (query, exc.sqlstate, str(exc))
                assert MARK not in str(exc), str(exc)
                refused += 1
            check = conn.execute(b"select cmdb.filter_check(%s)", (Jsonb(query),)).fetchone()
            assert check is not None and isinstance(check[0], list)
    assert answered > 30 and refused > 20, (answered, refused)
    with psycopg.connect(estate.url) as conn:
        after = conn.execute(b"select count(*), (select count(*) from cmdb.ci_identifier) from cmdb.ci").fetchone()
    assert after == before

    async def scenario(api: Api) -> None:
        for query in _hostile_queries():
            reply = await search(api, query)  # type: ignore[arg-type]
            assert reply.status in (200, 422), (query, reply.status, reply.body)
            assert reply.status == 422 or ok(reply)["total"] == 0, (query, reply.body)
        for h in HOSTILE:
            reply = await api("GET", "/cis?" + urlencode({"q": h, "everywhere": "true"}))
            assert reply.status in (200, 422), (h, reply.status, reply.body)
            assert reply.status == 422 or ok(reply)["total"] == 0, (h, reply.body)

    run(Settings(database_url=estate.url), scenario)


def test_the_new_functions_run_as_the_caller_and_the_search_text_is_honestly_immutable(estate: Demo) -> None:
    """No SECURITY DEFINER function, no `execute` in the migration (rule 4 of ADR 0052). cmdb.ci_search_text reads no
    table and gives the same answer whatever the settings of the session; its index is on live items."""
    text = MIGRATION.read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
    assert "security definer" not in code.lower()
    assert "execute " not in code.lower()
    attrs = {"a": "Ünïcode Ä", "n": 12.50, "i": 7, "b": True, "o": {"x": "nested"}, "l": ["in-list"], "z": None}
    with psycopg.connect(estate.url) as conn:
        row = conn.execute(
            b"select p.provolatile, p.prosecdef, pg_get_functiondef(p.oid) from pg_proc p "
            b"where p.oid = 'cmdb.ci_search_text(text, jsonb)'::regprocedure"
        ).fetchone()
        assert row is not None and row[0] == "i" and row[1] is False
        body = str(row[2]).lower()
        assert " from jsonb_each(" in body and "cmdb." not in body.split("as $function$")[1], body
        for name in ("filter_text_words", "filter_text_like", "filter_top", "filter_where"):
            definer = conn.execute(b"select bool_or(prosecdef) from pg_proc where proname = %s", (name,)).fetchone()
            assert definer == (False,), name
        base = conn.execute(b"select cmdb.ci_search_text('Name-X', %s)", (Jsonb(attrs),)).fetchone()
        assert base is not None
        assert base[0] == "name-x\nünïcode ä\n7\n12.5", base
        settings = [("search_path", "pg_temp"), ("datestyle", "SQL, DMY"), ("extra_float_digits", "-15"),
                    ("lc_numeric", "C"), ("timezone", "Pacific/Chatham"), ("intervalstyle", "iso_8601")]  # fmt: skip
        for setting, value in settings:
            with conn.transaction():
                conn.execute(b"select set_config(%s, %s, true)", (setting, value))
                again = conn.execute(b"select cmdb.ci_search_text('Name-X', %s::jsonb)",
                                     (json.dumps(attrs),)).fetchone()  # fmt: skip
            assert again == base, setting
        index = conn.execute(
            b"select pg_get_indexdef('cmdb.ci_search_text_trgm'::regclass), "
            b"pg_get_indexdef('cmdb.ci_identifier_value_trgm'::regclass)"
        ).fetchone()
        assert index is not None
        assert "gin_trgm_ops" in index[0] and "deleted_at is null" in index[0].lower(), index
        assert "lower(value)" in index[1] and "gin_trgm_ops" in index[1], index


# --- Tenancy: a scoped caller never finds an item of another unit -----------------------------------------------------


def test_a_scoped_caller_never_finds_an_item_of_another_unit(postgres: Postgres, key: TestKey) -> None:
    url = _fresh(postgres, "filter_text_rls")
    e = build(url)
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        for ci, env, host in ((e.zeta_inst, "qqword zeta-secret", "qqhost.zeta.example"),
                              (e.alpha_inst, "qqword alpha", "qqhost.alpha.example")):  # fmt: skip
            conn.execute(b"update cmdb.ci set attrs = attrs || jsonb_build_object('environment', %s::text) "
                         b"where id = %s", (env, ci))  # fmt: skip
            conn.execute(
                b"insert into cmdb.ci_identifier (ci_id, kind, value, normalized) "
                b"values (%s, 'hostname', %s, cmdb.normalize_identifier('fqdn', %s))",
                (ci, host, host),
            )
    alma = token(key, "alma", "product-owner")
    admin = token(key, "root", "admin")
    # (text, what the administrator finds, what Alma finds)
    cases: list[tuple[str, set[str], set[str]]] = [
        ("qqword", {"alpha-inst", "zeta-inst"}, {"alpha-inst"}),
        ("qqhost", {"alpha-inst", "zeta-inst"}, {"alpha-inst"}),
        ("zeta", {"zeta-inst", "zeta-app"}, set()),
        ("zeta-secret", {"zeta-inst"}, set()),
        ("qqhost.zeta", {"zeta-inst"}, set()),
        ("qqword qqhost", {"alpha-inst", "zeta-inst"}, {"alpha-inst"}),
        ("omega", set(), set()),
    ]

    async def scenario(api: Api) -> None:
        visible = await listed(api, "", alma, everywhere=False)
        for text, for_admin, for_alma in cases:
            assert await found(api, text, admin) >= for_admin, text
            reply = await search(api, {"text": text, "columns": ["name", "organization", "attr:environment"],
                                       "sort": [{"field": "attr:environment"}]}, alma, limit=200)  # fmt: skip
            assert_no_leak(e, f"POST /search/cis text {text}", reply)
            got = set(_names(ok(reply)))
            assert got == for_alma and got <= visible, (text, got)
            assert ok(reply)["total"] == len(for_alma)
            reply = await api("GET", "/cis?" + urlencode({"limit": 200, "everywhere": "true", "q": text}), token=alma)
            assert_no_leak(e, f"GET /cis everywhere {text}", reply)
            assert {str(as_dict(i)["name"]) for i in ok(reply)["items"]} == for_alma  # type: ignore[attr-defined]
            check = await api("POST", "/search/check", body={"query": {"text": text}}, token=alma)
            assert_no_leak(e, "POST /search/check", check)
        # The administrator does find the items of unit B, so the test means something.
        assert await listed(api, "zeta-secret", admin) == {"zeta-inst"}

    run(oidc(url), scenario, FakeIssuer([key]))


# --- The large seed: plans, the cost of the indexes (docs/data-access.md rule 7) -------------------------------------

PAGE_MS = 5_000  # well under the time limit of a search (10 s)
CREATE_INDEX_S = 60.0
# The margin of docs/data-access.md: the two indexes may add at most 30 % (and 1 second) to a write of 2,000 items.
WRITE_MARGIN = 1.30
WRITE_SLACK_S = 1.0
BULK_S = 10.0
INDEXES = ("ci_search_text_trgm", "ci_identifier_value_trgm")


@pytest.fixture(scope="module")
def large(postgres: Postgres) -> str:
    url = _fresh(postgres, "filter_text_large")
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(b"analyze")
    return url


def _large_queries(serial: str) -> dict[str, dict[str, object]]:
    return {
        "part of an IP address": {"text": "10.20.2.1"},
        "part of a serial number": {"text": serial[1:]},
        "part of a host name (identifier and name)": {"text": "vm-012"},
        "two words, with a class": {"class": "ip_address", "text": "10.20.1. 1.13"},
        "a word and a filter, sorted": {
            "text": "demo-big-app",
            "where": {"field": "lifecycle", "op": "eq", "value": "active"},
            "sort": [{"field": "organization"}],
        },  # fmt: skip
    }


def test_text_search_on_the_large_seed_uses_the_indexes_as_the_owner_and_as_a_scoped_caller(large: str) -> None:
    """Set CAIRN_SEARCH_EXPLAIN to a file name to keep the times and plans."""
    plans: list[str] = []
    with psycopg.connect(large) as conn:
        row = conn.execute(
            b"select (select array_agg(id)::text from party.party where kind = 'organization' "
            b" and (external_id = 'demo-org-finance' or shared_read)), "
            b"(select min(i.value) from cmdb.ci_identifier i where i.kind = 'serial_number')"
        ).fetchone()
        assert row is not None and row[1] is not None
        orgs, serial = row
        totals: dict[str, int] = {}
        missing: list[str] = []
        for who in ("owner", "scoped"):
            with conn.transaction():
                if who == "scoped":
                    conn.execute(b"select set_config('cairn.read_orgs', %s, true)", (orgs,))
                    conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
                    conn.execute(b"set local role cairn_scoped")
                for label, query in _large_queries(serial).items():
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
                    # As the owner, every word reads the trigram index of the search text. A scoped caller cannot
                    # use it: PostgreSQL applies the policy first and never uses a function that is not LEAKPROOF
                    # (LIKE is not) as an index condition under row level security. The search then reads the items
                    # of the caller's organizations (index ci_org_class) and tests their text: never all items.
                    if who == "owner" and "ci_search_text_trgm" not in plan:
                        missing.append(f"{label}: ci_search_text_trgm")
                    if who == "scoped" and "Seq Scan on ci x" in plan:
                        missing.append(f"{label}: a scan of all items as a scoped caller")
        # The identifiers of the large seed are few (about 4,800): PostgreSQL rightly reads them all in 2 ms. The
        # trigram index serves them when the table is large; shown here with sequential scans turned off.
        conn.rollback()  # the transactions above are savepoints: leave the role of the scoped caller
        with conn.transaction():
            conn.execute(b"set local enable_seqscan = off")
            query = {"text": serial[1:]}
            text = conn.execute(b"select cmdb.filter_sql(%s)", (Jsonb(query),)).fetchone()
            assert text is not None
            conn.execute(f"prepare q(jsonb, int, int) as {text[0]}".encode())
            explain = sql.SQL("explain execute q({}::jsonb, 50, 0)").format(sql.Literal(json.dumps(query)))
            plan = "\n".join(r[0] for r in conn.execute(explain).fetchall())
            conn.execute(b"deallocate q")
            plans.append(f"-- identifiers without sequential scans\n{plan}\n")
            if "ci_identifier_value_trgm" not in plan:
                missing.append("identifiers: ci_identifier_value_trgm")
    out = os.environ.get("CAIRN_SEARCH_EXPLAIN")
    if out:
        Path(out).write_text("\n".join(plans), encoding="utf-8")
    assert not missing, missing
    assert all(t > 0 for t in totals.values()), totals
    assert totals["part of a serial number"] == 1, totals


def _bulk(url: str, indexes: bool, statement: bytes) -> float:
    """Seconds for one statement that writes 2,000 items, with or without the two indexes; rolled back."""
    with psycopg.connect(url) as conn:
        if not indexes:
            for index in INDEXES:
                conn.execute(f"drop index cmdb.{index}".encode())
        conn.execute(b"select cmdb.begin_change('olga', 'text index cost', gen_random_uuid(), null, 'api')")
        start = time.perf_counter()
        cur = conn.execute(statement)
        took = time.perf_counter() - start
        assert cur.rowcount == 2000
        conn.rollback()
    return took


UPDATE_2000 = (
    b'update cmdb.ci set attrs = attrs || \'{"cpu_count": 3, "fqdn": "changed-by-the-cost-test.example"}\', '
    b"lifecycle = 'active' "
    b"where id in (select id from cmdb.ci where name like 'demo-big-vm-%' order by name limit 2000)"
)
INSERT_2000 = (
    b"insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id) "
    b"select k.id, 'cost-vm-' || n, 'active', jsonb_build_object('fqdn', 'cost-vm-' || n || '.example', "
    b"'os_family', 'linux', 'cpu_count', n % 16, 'memory_mb', 4096), "
    b"(select id from party.party where external_id = 'demo-org-finance') "
    b"from cmdb.ci_class k, generate_series(1, 2000) n where k.code = 'virtual_machine'"
)


def test_creating_the_indexes_and_writing_2000_items_stay_cheap(large: str) -> None:
    """The cost of the two trigram indexes on the large seed. Set CAIRN_SEARCH_WRITES to a file name to keep the
    times."""
    report: list[str] = []
    with psycopg.connect(large) as conn:
        definitions = [
            str(conn.execute(b"select pg_get_indexdef(%s::regclass)", (f"cmdb.{i}",)).fetchone()[0])  # type: ignore[index]
            for i in INDEXES
        ]
        for index, definition in zip(INDEXES, definitions, strict=True):
            conn.execute(f"drop index cmdb.{index}".encode())
            start = time.perf_counter()
            conn.execute(definition.encode())
            took = time.perf_counter() - start
            report.append(f"-- create index {index}: {took:.2f} s")
            assert took < CREATE_INDEX_S, report
        size = conn.execute(
            b"select pg_size_pretty(pg_relation_size('cmdb.ci_search_text_trgm')), "
            b"pg_size_pretty(pg_relation_size('cmdb.ci_identifier_value_trgm')), "
            b"(select count(*) from cmdb.ci where deleted_at is null)"
        ).fetchone()
        report.append(f"-- index sizes: {size}")
        conn.rollback()
    for label, statement in (("update", UPDATE_2000), ("insert", INSERT_2000)):
        _bulk(large, True, statement)  # warm the cache
        # The best of three runs each, so one slow run of the machine does not decide.
        with_indexes = min(_bulk(large, True, statement) for _ in range(3))
        without = min(_bulk(large, False, statement) for _ in range(3))
        report.append(f"-- {label} of 2,000 items: {with_indexes:.2f} s with the indexes, {without:.2f} s without")
        assert with_indexes < BULK_S, report
        assert with_indexes <= without * WRITE_MARGIN + WRITE_SLACK_S, report
    out = os.environ.get("CAIRN_SEARCH_WRITES")
    if out:
        Path(out).write_text("\n".join(report), encoding="utf-8")
    print("\n".join(report))


def test_a_scoped_text_search_builds_the_set_of_items_once(large: str) -> None:
    """Under row level security PostgreSQL guesses one row for the items of a word (it may not read the statistics of
    a LIKE). As a semi-join, the plan could then compare each item of the unit with each item of the set: 4,200 x
    4,200 on the large seed. The set must be a hashed subplan, for the engine and for `GET /cis?everywhere=true`."""
    query = {"text": "demo-big", "where": {"field": "lifecycle", "op": "eq", "value": "active"}}
    with psycopg.connect(large) as conn:
        row = conn.execute(
            b"select array_agg(id)::text from party.party where kind = 'organization' "
            b"and (external_id = 'demo-org-finance' or shared_read)"
        ).fetchone()
        assert row is not None
        conn.execute(b"select set_config('cairn.read_orgs', %s, false)", (row[0],))
        conn.execute(b"select set_config('cairn.read_isolated', 'on', false)")
        conn.execute(b"set role cairn_scoped")
        conn.execute(b"set jit = off")
        text = conn.execute(b"select cmdb.filter_sql(%s)", (Jsonb(query),)).fetchone()
        assert text is not None
        conn.execute(f"prepare q(jsonb, int, int) as {text[0]}".encode())
        explain = sql.SQL("explain (analyze) execute q({}::jsonb, 50, 0)").format(sql.Literal(json.dumps(query)))
        engine = "\n".join(r[0] for r in conn.execute(explain).fetchall())
        params: dict[str, object] = {"q": None, "class": None, "limit": 50, "offset": 0, "w1": "demo", "w2": "big"}
        listing = "\n".join(
            r[0] for r in conn.execute(("explain analyze " + store.list_cis_sql(words=2)).encode(), params).fetchall()
        )
        conn.rollback()
    for name, plan in (("engine", engine), ("GET /cis", listing)):
        assert "hashed SubPlan" in plan and "Semi Join" not in plan, (name, plan)
