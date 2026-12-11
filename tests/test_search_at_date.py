"""Phase 6, step 10: search and export at a past date (roadmap 6.5, part 2; design section 5; migration 0064;
ADR 0057).

- The key `at` of a query: the whole query (class, fields, attributes, link tests, identifiers, text, columns, sort,
  total) is answered from the versions valid at that time. The count of a class as of last month equals the count
  taken then; a link test as of a date uses the relationships of that date.
- Not available at a date, refused with 422 and a plain message: contact tests, `contact:<role>` columns and
  `last_seen_at`. A quality rule checks the CMDB of today: a scope with `at` is refused.
- A time in the future is the CMDB of now: the same answer as without `at`.
- A scoped caller sees, as of a date, only the items that were theirs then: no total, link or text search counts an
  item of another unit.
- The export at a date (CSV) holds the items of that date, carries the date in its name and is in the log of API
  calls.
- Hostile `at` values and hostile queries with `at` are refused or answered, never run as SQL.
- The large seed with ten versions per item: a page as of a date stays under the time limit as the owner and as a
  scoped caller (set CAIRN_SEARCH_AT_TIMES to a file name to keep the times and the plans).

"Last month" is made by moving the history written before a cut 40 days back in time (the history tables are
written only by triggers, with the clock of the database; the owner of the tables may change them in a test).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from cairn import demo
from cairn.cmdb.query import at_time
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_export import Running, fetch, rows_of, serve
from test_filter_engine import _fresh, ok
from test_tenancy_rls import assert_no_leak, build, token

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "search at a date test"}
SHIFT = timedelta(days=40)
SERVERS: dict[str, object] = {"v": 1, "class": "server"}
HOSTS: dict[str, object] = {"rel": "runs_on", "direction": "in"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("search-at-date-key-1")


def _clock(url: str) -> datetime:
    """The clock of the database, which writes the history."""
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select clock_timestamp()").fetchone()
    assert row is not None and isinstance(row[0], datetime)
    time.sleep(0.01)
    return row[0]


def _move_back(url: str, cut: datetime, by: timedelta) -> None:
    """Move every version written before `cut` back by `by`, as if it was written then (both ends of a period that
    lie before the cut; a period that ends after the cut gets longer). Identifier versions move with them."""
    with psycopg.connect(url) as conn:
        for table in ("cmdb.ci_history", "cmdb.ci_rel_history"):
            conn.execute(
                sql.SQL(
                    "update {} set valid_from = case when valid_from < %(cut)s then valid_from - %(by)s "
                    "else valid_from end, valid_to = case when valid_to < %(cut)s then valid_to - %(by)s "
                    "else valid_to end where valid_from < %(cut)s"
                ).format(sql.SQL(table)),
                {"cut": cut, "by": by},
            )
        conn.execute(b"update cmdb.ci_identifier_history set at = at - %s where at < %s", (by, cut))
        # The times inside the versions move too, as the item was written then.
        conn.execute(
            b"update cmdb.ci_history set snapshot = snapshot || jsonb_build_object("
            b"'created_at', (snapshot ->> 'created_at')::timestamptz - %(by)s, "
            b"'updated_at', (snapshot ->> 'updated_at')::timestamptz - %(by)s) "
            b"where (snapshot ->> 'updated_at')::timestamptz < %(cut)s",
            {"cut": cut, "by": by},
        )


async def search(
    api: Api, query: dict[str, object], at: str | None = None, token: str | None = None, limit: int = 200
) -> Answer:
    body = {"query": {**query, "at": at} if at is not None else query, "limit": limit}
    return await api("POST", "/search/cis", body=body, token=token)


def names(reply: Answer) -> list[str]:
    page = ok(reply)
    return [str(as_dict(as_dict(i)["cells"])["name"]) for i in page["items"]]  # type: ignore[attr-defined]


def total(reply: Answer) -> int:
    return int(str(ok(reply)["total"]))


# --- The story: a CMDB last month, and today -------------------------------------------------------------------------


@dataclass
class Story:
    url: str
    then: datetime  # a time in the CMDB of last month (after the moves back)
    day: str  # the day of `then`, as a date alone (the end of that day)
    srv_a: str
    inst: str
    counts_then: dict[str, int] = field(default_factory=dict)
    names_then: dict[str, list[str]] = field(default_factory=dict)
    counts_now: dict[str, int] = field(default_factory=dict)


QUERIES: dict[str, dict[str, object]] = {
    "servers": SERVERS,
    "hosting": {**SERVERS, "where": HOSTS},
    "hosting inst-one": {**SERVERS, "where": {**HOSTS, "where": {"field": "name", "op": "eq", "value": "inst-one"}}},
    "serial": {**SERVERS, "where": {"field": "identifier:serial_number", "op": "eq", "value": "SN-AT-A"}},
    "text": {"text": "srv-a"},
    "critical": {**SERVERS, "where": {"field": "criticality", "op": "eq", "value": "high"}},
    "everything": {"include_obsolete": True},
}


def _story(url: str) -> Story:
    async def scenario(api: Api) -> Story:
        async def ci(body: dict[str, object]) -> str:
            return str(ok(await api("POST", "/cis", body={"lifecycle": "active", **body}, headers=ACTOR), 201)["id"])

        # Last month: three servers, an instance that runs on srv-a.
        srv_a = await ci({"class": "server", "name": "srv-a", "criticality": "high",
                          "identifiers": [{"kind": "serial_number", "value": "SN-AT-A"}]})  # fmt: skip
        srv_b = await ci({"class": "server", "name": "srv-b"})
        srv_c = await ci({"class": "server", "name": "srv-c"})
        inst = await ci({"class": "application_instance", "name": "inst-one", "attrs": {"ha_mode": "none"}})
        link = {"rel_type": "runs_on", "source_id": inst, "target_id": srv_a}
        rel = str(ok(await api("POST", "/relationships", headers=ACTOR, body=link), 201)["id"])
        story = Story(url, datetime.now(UTC), "", srv_a, inst)
        for label, query in QUERIES.items():
            reply = await search(api, query)
            story.counts_then[label] = total(reply)
            story.names_then[label] = names(reply)
        cut = _clock(url)
        # Today: srv-a is renamed and loses its serial number and its criticality, srv-b is deleted, srv-d is new,
        # the instance is renamed and now runs on srv-c.
        ok(await api("PATCH", f"/cis/{srv_a}", headers=ACTOR,
                     body={"name": "srv-a-renamed", "criticality": None, "identifiers": []}))  # fmt: skip
        assert (await api("DELETE", f"/cis/{srv_b}", headers=ACTOR)).status in (200, 204)
        await ci({"class": "server", "name": "srv-d"})
        await ci({"class": "server", "name": "srv-e"})
        ok(await api("PATCH", f"/cis/{inst}", headers=ACTOR, body={"name": "inst-one-renamed"}))
        assert (await api("DELETE", f"/relationships/{rel}", headers=ACTOR)).status in (200, 204)
        ok(await api("POST", "/relationships", headers=ACTOR,
                     body={"rel_type": "runs_on", "source_id": inst, "target_id": srv_c}), 201)  # fmt: skip
        for label, query in QUERIES.items():
            story.counts_now[label] = total(await search(api, query))
        _move_back(url, cut, SHIFT)
        story.then = cut - SHIFT
        story.day = story.then.astimezone(UTC).date().isoformat()
        return story

    return run(Settings(database_url=url), scenario)


@pytest.fixture(scope="module")
def story(postgres: Postgres) -> Iterator[Story]:
    yield _story(_fresh(postgres, "search_at_date"))


def test_ac1_the_count_of_a_class_as_of_last_month_equals_the_count_taken_then(story: Story) -> None:
    assert story.counts_then["servers"] == 3 and story.counts_now["servers"] == 4
    assert story.counts_then != story.counts_now

    async def scenario(api: Api) -> None:
        for at in (story.day, story.then.isoformat()):
            for label, query in QUERIES.items():
                reply = await search(api, query, at)
                assert total(reply) == story.counts_then[label], (at, label, reply.body)
                assert names(reply) == story.names_then[label], (at, label)
        # Yesterday (between last month and today) is still the CMDB of last month.
        yesterday = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
        assert total(await search(api, SERVERS, yesterday)) == story.counts_then["servers"]
        # Before the first item, nothing.
        before = (story.then - timedelta(days=30)).date().isoformat()
        assert total(await search(api, {"include_obsolete": True}, before)) == 0

    run(Settings(database_url=story.url), scenario)


def test_ac2_a_link_test_as_of_a_date_uses_the_relationships_of_that_date(story: Story) -> None:
    async def scenario(api: Api) -> None:
        assert names(await search(api, {**SERVERS, "where": HOSTS}, story.day)) == ["srv-a"]
        assert names(await search(api, {**SERVERS, "where": HOSTS})) == ["srv-c"]
        # The other end is tested as it was then: its name then.
        named = {**SERVERS, "where": {**HOSTS, "where": {"field": "name", "op": "eq", "value": "inst-one"}}}
        assert names(await search(api, named, story.day)) == ["srv-a"]
        assert names(await search(api, named)) == []
        # A count, and its `not`: the servers with no instance then.
        none = {**SERVERS, "where": {**HOSTS, "count": {"op": "eq", "value": 0}}}
        assert names(await search(api, none, story.day)) == ["srv-b", "srv-c"]
        assert names(await search(api, {**SERVERS, "where": {"not": HOSTS}}, story.day)) == ["srv-b", "srv-c"]
        # From the other side, with the column of linked items: the names then.
        columns: dict[str, object] = {"class": "application_instance", "columns": ["name", "rel:runs_on:out"],
                                      "where": {"rel": "runs_on", "direction": "out",
                                                "where": {"field": "name", "op": "eq", "value": "srv-a"}}}  # fmt: skip
        page = ok(await search(api, columns, story.day))
        assert [as_dict(i)["cells"] for i in page["items"]] == [  # type: ignore[attr-defined]
            {"name": "inst-one", "rel:runs_on:out": "srv-a"}
        ]
        live = ok(await search(api, {**columns, "where": None}))
        assert [as_dict(i)["cells"] for i in live["items"]] == [  # type: ignore[attr-defined]
            {"name": "inst-one-renamed", "rel:runs_on:out": "srv-c"}
        ]

    run(Settings(database_url=story.url), scenario)


def test_identifiers_text_columns_and_sort_as_of_a_date(story: Story) -> None:
    async def scenario(api: Api) -> None:
        query = {**SERVERS, "columns": ["name", "identifier:serial_number", "criticality"],
                 "sort": [{"field": "identifier:serial_number", "dir": "asc"},
                          {"field": "name", "dir": "desc"}]}  # fmt: skip
        then = ok(await search(api, query, story.day))
        cells = [as_dict(i)["cells"] for i in then["items"]]  # type: ignore[attr-defined]
        assert cells == [
            {"name": "srv-a", "identifier:serial_number": ["SN-AT-A"], "criticality": "high"},
            {"name": "srv-c", "identifier:serial_number": None, "criticality": None},
            {"name": "srv-b", "identifier:serial_number": None, "criticality": None},
        ]
        assert as_dict(then["items"][0])["id"] == story.srv_a  # type: ignore[index]
        # The identifier and the words of `text` as they were.
        serial = {**SERVERS, "where": {"field": "identifier:serial_number", "op": "is_set"}}
        assert names(await search(api, serial, story.day)) == ["srv-a"]
        assert names(await search(api, serial)) == []
        assert names(await search(api, {"text": "sn-at-a"}, story.day)) == ["srv-a"]
        assert names(await search(api, {"text": "sn-at-a"})) == []
        assert names(await search(api, {"text": "renamed"}, story.day)) == []
        # A relative date counts from the date of the query: the items were updated within a day of it.
        recent = {**SERVERS, "where": {"field": "updated_at", "op": "older_than", "value": "P1D"}}
        assert total(await search(api, recent, story.day)) == 0
        assert total(await search(api, recent)) == 0
        old = {**SERVERS, "where": {"field": "updated_at", "op": "older_than", "value": "P20D"}}
        assert total(await search(api, old, (story.then + timedelta(days=30)).isoformat())) == 3

    run(Settings(database_url=story.url), scenario)


def test_a_time_in_the_future_is_now(story: Story) -> None:
    async def scenario(api: Api) -> None:
        for label, query in QUERIES.items():
            live = ok(await search(api, query))
            for at in (
                "9999-12-31",
                (datetime.now(UTC) + timedelta(days=400)).isoformat(),
                "9999-12-31T23:59:59-05:00",
            ):
                assert ok(await search(api, query, at)) == live, (label, at)

    run(Settings(database_url=story.url), scenario)


NOT_AT_A_DATE: list[dict[str, object]] = [
    {"where": {"contact": "owner"}},
    {"where": {"and": [{"field": "name", "op": "contains", "value": "a"}, {"not": {"contact": "owner"}}]}},
    {**SERVERS, "where": {**HOSTS, "where": {"contact": "owner"}}},
    {"columns": ["name", "contact:owner"]},
    {"where": {"field": "last_seen_at", "op": "is_set"}},
    {"columns": ["name", "last_seen_at"]},
    {"sort": [{"field": "last_seen_at"}]},
]


def test_what_is_not_kept_as_of_a_date_is_refused_in_words(story: Story) -> None:
    async def scenario(api: Api) -> None:
        for query in NOT_AT_A_DATE:
            assert (await search(api, query)).status == 200, query
            reply = await search(api, query, story.day)
            assert reply.status == 422, (query, reply.body)
            assert "not kept as of a date" in json.dumps(reply.body), reply.body
            check = ok(await api("POST", "/search/check", body={"query": {**query, "at": story.day}}))
            assert check["valid"] is False and "not kept as of a date" in str(check["errors"])
            export = await api("POST", "/exports/cis", body={"query": {**query, "at": story.day}})
            assert export.status == 422, query

    run(Settings(database_url=story.url), scenario)


BAD_AT: list[object] = [
    "yesterday", "2026-13-01", "2026-02-30", "01/06/2026", "2026-06-01T25:00:00Z", "2026-06-01T08", "2026-06-01T08:00z",
    "0000-01-01", "275000-01-01", "infinity", "now", "epoch", "", " ", "2026-06-01'; drop table cmdb.ci; --",
    "2026-06-01T08:00:00+02:00 or 1=1", "$1", "x" * 41, 20260601, True, ["2026-06-01"], {"at": "2026-06-01"},
    "2026-06-01\x00", "2026-06-01T08:00:00.1234567Z",
]  # fmt: skip
GOOD_AT = ["2026-06-01", "2026-06-01T08:00", "2026-06-01 08:00:00", "2026-06-01T08:00:00.5Z",
           "2026-06-01T08:00+02", "2026-06-01T08:00:00+0200", "2026-06-01T08:00:00-05:00",
           "0001-01-01", "9999-12-31T23:59:59.999999Z"]  # fmt: skip


def test_hostile_at_values_are_refused_by_the_api_and_by_the_database(story: Story) -> None:
    async def scenario(api: Api) -> None:
        for at in BAD_AT:
            reply = await api("POST", "/search/cis", body={"query": {**SERVERS, "at": at}})
            assert reply.status == 422, (at, reply.body)
        for at in GOOD_AT:
            assert (await search(api, SERVERS, at)).status == 200, at

    run(Settings(database_url=story.url), scenario)
    with psycopg.connect(story.url) as conn:
        for at in BAD_AT:
            if isinstance(at, str) and "\x00" in at:
                continue  # jsonb cannot hold it; the API refuses it first
            row = conn.execute(b"select cmdb.filter_check(%s)", (Jsonb({**SERVERS, "at": at}),)).fetchone()
            assert row is not None and row[0] and str(row[0][0]).startswith("at: "), (at, row)
        for at in GOOD_AT:
            row = conn.execute(
                b"select cmdb.filter_check(%(q)s), cmdb.filter_at(%(q)s)", {"q": Jsonb({**SERVERS, "at": at})}
            ).fetchone()
            assert row is not None and row[0] == [], (at, row)
            assert row[1] == at_time(at), at  # the database and the API read the same time
        row = conn.execute(b"select cmdb.filter_at('{}'), cmdb.filter_at('{\"at\": null}')").fetchone()
        assert row == (None, None)


HOSTILE = [
    "'; drop table cmdb.ci; --",
    "$1",
    "' or 1=1 --",
    "\\'; select pg_sleep(5); --",
    "%' or '%'='",
    "x" * 1000,
]


def test_hostile_queries_with_at_are_safe(story: Story) -> None:
    """Every place of the query, with a date: an error or a normal answer, and the statement holds no input."""
    queries: list[dict[str, object]] = []
    for bad in HOSTILE:
        queries += [
            {"where": {"field": "name", "op": "eq", "value": bad}},
            {"where": {"field": "identifier:serial_number", "op": "contains", "value": bad[:500]}},
            {"where": {**HOSTS, "where": {"field": "name", "op": "starts_with", "value": bad}}},
            {"where": {"rel": bad[:100], "direction": "in"}},
            {"where": {**HOSTS, "count": {"op": "ge", "value": bad}}},
            {"where": {"field": bad[:100], "op": "eq", "value": 1}},
            {"columns": [bad[:100]]},
            {"sort": [{"field": bad[:100]}]},
            {"class": bad[:100]},
            {"text": bad[:200]},
        ]

    async def scenario(api: Api) -> None:
        for query in queries:
            reply = await search(api, query, story.day)
            assert reply.status in (200, 422), (query, reply.status, reply.body)
            if reply.status == 200:
                assert total(reply) <= story.counts_then["everything"]

    run(Settings(database_url=story.url), scenario)
    with psycopg.connect(story.url) as conn:
        for query in queries:
            document = {**query, "at": story.day}
            try:
                row = conn.execute(b"select cmdb.filter_sql(%s, 'page')", (Jsonb(document),)).fetchone()
            except psycopg.errors.RaiseException:
                conn.rollback()
                continue
            except psycopg.Error as exc:
                assert exc.sqlstate == "CMD01", (query, exc)
                conn.rollback()
                continue
            assert row is not None
            text = str(row[0])
            for bad in HOSTILE:
                if bad != "$1":  # the text reads the parameter $1 itself
                    assert bad[:100] not in text, (query, text)
            assert story.day not in text


def test_a_saved_search_keeps_its_date_and_a_quality_rule_refuses_one(story: Story) -> None:
    async def scenario(api: Api) -> None:
        saved = await api("POST", "/saved-queries", headers=ACTOR,
                          body={"name": "Servers last month", "query": {**SERVERS, "at": story.day}})  # fmt: skip
        code = str(ok(saved, 201)["code"])
        page = ok(await api("GET", f"/saved-queries/{code}/items?limit=50"))
        assert page["total"] == story.counts_then["servers"]
        rule = {"code": "servers-at-a-date", "name": "Servers at a date", "scope": {**SERVERS, "at": story.day},
                "test": {"field": "criticality", "op": "is_set", "value": False}}  # fmt: skip
        reply = await api("POST", "/quality-rules", body=rule, headers=ACTOR)
        assert reply.status == 422 and "today" in json.dumps(reply.body), reply.body

    run(Settings(database_url=story.url), scenario)
    with psycopg.connect(story.url) as conn:
        row = conn.execute(
            b'select reporting.rule_problem(%s, \'{"field": "name", "op": "is_set"}\', \'errors\')',
            (Jsonb({**SERVERS, "at": story.day}),),
        ).fetchone()
    assert row is not None and "today" in str(row[0])


def test_the_export_at_a_date_holds_the_items_of_that_date_and_is_logged(story: Story) -> None:
    query = {**SERVERS, "at": story.day, "columns": ["name", "identifier:serial_number", "rel:runs_on:in"]}

    async def scenario(r: Running) -> None:
        file = await fetch(r.app, query)
        assert file.status == 200, file.data
        rows = rows_of(file)
        assert rows[0] == ["name", "identifier:serial_number", "rel:runs_on:in"]
        assert rows[1:] == [["srv-a", "SN-AT-A", "inst-one"], ["srv-b", "", ""], ["srv-c", "", ""]]
        assert f"cairn-server-{story.day}.csv" in file.headers["content-disposition"]
        live = rows_of(await fetch(r.app, {**query, "at": None}))
        assert [row[0] for row in live[1:]] == ["srv-a-renamed", "srv-c", "srv-d", "srv-e"]
        future = await fetch(r.app, {**query, "at": "9999-12-31"})
        assert rows_of(future) == live
        assert f"cairn-server-{datetime.now(UTC).date().isoformat()}.csv" in future.headers["content-disposition"]
        assert (await fetch(r.app, {**query, "columns": ["contact:owner"]})).status == 422

    serve(Settings(database_url=story.url), scenario)
    with psycopg.connect(story.url) as conn:
        calls = conn.execute(
            b"select status from audit.api_call where route = '/exports/cis' and method = 'POST'"
        ).fetchall()
    assert [c[0] for c in calls].count(200) >= 3 and 422 in [c[0] for c in calls]


def test_the_new_functions_run_as_the_caller_and_never_write(story: Story) -> None:
    with psycopg.connect(story.url) as conn:
        rows = conn.execute(
            b"select p.proname, p.prosecdef, p.provolatile "
            b"from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'cmdb' and (p.proname like 'filter%%' or p.proname in ('ci_identifiers_at', "
            b"'search_json', 'search_rows'))"
        ).fetchall()
    found = {r[0]: r for r in rows}
    for name in ("filter_at", "filter_at_ok", "filter_past", "filter_then", "ci_identifiers_at", "filter_sql"):
        assert name in found, name
    assert all(not r[1] for r in rows), rows
    assert all(r[2] in ("s", "i") for r in rows), rows
    # One definition each: the forms without `p_past` are gone.
    names_ = [r[0] for r in rows]
    for name in ("filter_field", "filter_node", "filter_test", "filter_link", "filter_column"):
        assert names_.count(name) == 1, name


# --- Tenancy: a scoped caller as of a date ---------------------------------------------------------------------------


def test_a_scoped_caller_sees_as_of_a_date_only_the_items_that_were_theirs_then(
    postgres: Postgres, key: TestKey
) -> None:
    url = _fresh(postgres, "search_at_date_rls")
    e = build(url)
    times: dict[str, datetime] = {}
    with psycopg.connect(url, autocommit=True) as conn:

        def write(statement: str, *params: object) -> None:
            with conn.transaction():
                conn.execute(b"select cmdb.begin_change('setup', 'moves')")
                conn.execute(statement.encode(), params)
            time.sleep(0.01)

        def now() -> datetime:
            row = conn.execute(b"select clock_timestamp()").fetchone()
            assert row is not None
            time.sleep(0.01)
            return row[0]  # type: ignore[no-any-return]

        moving = str(conn.execute(b"select gen_random_uuid()").fetchone()[0])  # type: ignore[index]
        app = "(select id from cmdb.ci_class where code = 'application')"
        # In unit B with a name, an identifier and a link to an application of unit B.
        write(f"insert into cmdb.ci (id, class_id, name, lifecycle, org_id) "  # noqa: S608 (constant)
              f"values (%s, {app}, 'zeta-moving', 'active', %s)", moving, e.health)  # fmt: skip
        write("insert into cmdb.ci_identifier (ci_id, kind, value, normalized) values "
              "(%s, 'hostname', 'zeta-host.example', 'zeta-host.example')", moving)  # fmt: skip
        write("insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id) "
              "select id, %s, %s from cmdb.rel_type where code = 'depends_on'", moving, e.zeta_app)  # fmt: skip
        times["in_b"] = now()
        # Moved to unit A with a new name.
        write("update cmdb.ci set org_id = %s, name = 'alpha-moving' where id = %s", e.retail, moving)
        times["in_a"] = now()
        # Back to unit B.
        write("update cmdb.ci set org_id = %s, name = 'zeta-back' where id = %s", e.health, moving)
        times["back_in_b"] = now()

    alma = token(key, "alma", "product-owner")
    admin = token(key, "root", "admin")
    apps = {"v": 1, "class": "application", "columns": ["name", "organization", "identifier:hostname",
                                                        "rel:depends_on:out"]}  # fmt: skip
    probes: list[dict[str, object]] = [
        apps,
        {"include_obsolete": True, "columns": ["name", "organization", "rel:runs_on:in", "rel:contains:out",
                                               "rel:depends_on:out", "rel:depends_on:in"]},  # fmt: skip
        {"text": "zeta"},
        {"where": {"field": "identifier:hostname", "op": "contains", "value": "zeta"}},
        {"where": {"field": "organization", "op": "eq", "value": e.health}},
        {"where": {"field": "organization", "op": "eq", "value": e.group, "subtree": True}},
        {"where": {"rel": "depends_on", "direction": "out", "where": {"field": "name", "op": "contains",
                                                                      "value": "zeta"}}},  # fmt: skip
        {"class": "server", "where": {**HOSTS, "count": {"op": "ge", "value": 2}}},
        {"class": "application_instance", "where": {"rel": "runs_on", "direction": "out", "where": {
            "rel": "runs_on", "direction": "in", "where": {"field": "name", "op": "starts_with", "value": "zeta"}}}},
    ]  # fmt: skip

    async def scenario(api: Api) -> None:
        live_alma = set(names(await search(api, {"include_obsolete": True}, token=alma)))
        assert "zeta-back" not in live_alma
        for label, at in times.items():
            iso = at.isoformat()
            seen = names(await search(api, apps, iso, alma))
            assert ("alpha-moving" in seen) == (label == "in_a"), (label, seen)
            assert not any(n.startswith("zeta") for n in seen), (label, seen)
            assert ("zeta-moving" in names(await search(api, apps, iso, admin))) == (label == "in_b")
            for probe in probes:
                reply = await search(api, probe, iso, alma)
                assert_no_leak(e, f"{label}: {probe}", reply)
                assert moving not in json.dumps(reply.body) or label == "in_a", (label, probe)
            # The totals: what Alma counts at a date is what she could read then.
            everything = await search(api, {"include_obsolete": True}, iso, alma)
            assert total(everything) == len(live_alma) + (label == "in_a"), (label, names(everything))
            # it-esx hosts an instance of each unit: Alma counts one, the administrator two.
            two: dict[str, object] = {"class": "server", "where": {**HOSTS, "count": {"op": "ge", "value": 2}}}
            assert names(await search(api, two, iso, alma)) == []
            assert names(await search(api, two, iso, admin)) == ["it-esx"]
            assert total(await search(api, {"text": "zeta"}, iso, alma)) == 0
        # While it was in unit A, the identifier written in unit B and the link to unit B stay hidden.
        page = ok(await search(api, {**apps, "where": {"field": "id", "op": "eq", "value": moving}},
                               times["in_a"].isoformat(), alma))  # fmt: skip
        cells = as_dict(page["items"][0])["cells"]  # type: ignore[index]
        assert as_dict(cells)["identifier:hostname"] is None and as_dict(cells)["rel:depends_on:out"] is None
        admin_page = ok(await search(api, {**apps, "where": {"field": "id", "op": "eq", "value": moving}},
                                     times["in_a"].isoformat(), admin))  # fmt: skip
        admin_cells = as_dict(as_dict(admin_page["items"][0])["cells"])  # type: ignore[index]
        assert admin_cells["identifier:hostname"] == ["zeta-host.example"]
        assert admin_cells["rel:depends_on:out"] == "zeta-app"

    run(oidc(url), scenario, FakeIssuer([key]))


# --- The large seed: a page as of a date within the time limit (docs/data-access.md rule 7) -------------------------

PAGE_LIMIT_MS = 10_000  # the time limit of a search (Settings.search_timeout_ms)
PAGE_TARGET_MS = 3_000  # what a page as of a date should take on the large seed, with a wide margin for CI machines
RUNS = 3  # the best of 3 runs decides: one slow run of the machine does not


@pytest.fixture(scope="module")
def large(postgres: Postgres) -> Iterator[tuple[str, datetime]]:
    """The large seed with ten versions per item: nine older ones added by hand, as the history trigger would write
    them, ten days each. Returns the database and a time when the oldest version of each item was valid."""
    url = _fresh(postgres, "search_at_date_large")
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(
            b"insert into cmdb.ci_history "
            b"(ci_id, row_version, valid_from, valid_to, op, change_set_id, snapshot, diff) "
            b"select h.ci_id, -n, h.valid_from - make_interval(days => 10 * n + 10), "
            b"h.valid_from - make_interval(days => 10 * n), 'U', h.change_set_id, "
            b"h.snapshot || jsonb_build_object('name', h.snapshot ->> 'name' || '-old-' || n), '{}' "
            b"from cmdb.ci_history h, generate_series(1, 9) n where h.row_version = 1"
        )
        conn.execute(b"analyze")
        row = conn.execute(b"select max(valid_from) + interval '1 hour' from cmdb.ci_history where row_version = -9")
        old = row.fetchone()
    assert old is not None
    yield url, old[0]


LARGE_QUERIES: dict[str, dict[str, object]] = {
    "all items": {},
    "a class and a field": {"class": "server", "where": {"field": "lifecycle", "op": "in",
                                                         "value": ["active", "planned"]}},  # fmt: skip
    "a name": {"class": "virtual_machine", "where": {"field": "name", "op": "contains", "value": "vm-00"}},
    "a link test": {"class": "server", "where": HOSTS},
    "3 levels of link tests": {"class": "application_instance", "where": {
        "rel": "runs_on", "direction": "out", "where": {
            "rel": "runs_on", "direction": "in", "where": {
                "rel": "runs_on", "direction": "out", "where": {"field": "name", "op": "contains", "value": "srv"}}}}},
    "text": {"text": "srv-00"},
    "identifiers and linked items": {"class": "server", "columns": ["name", "identifier:serial_number",
                                                                    "rel:runs_on:in"]},  # fmt: skip
}  # fmt: skip


def test_a_page_as_of_a_date_stays_under_the_time_limit_on_the_large_seed(large: tuple[str, datetime]) -> None:
    url, old = large
    report: list[str] = []
    with psycopg.connect(url, autocommit=True) as conn:
        orgs = conn.execute(
            b"select array_agg(id)::text from party.party where kind = 'organization' "
            b"and (external_id = 'demo-org-finance' or shared_read)"
        ).fetchone()
    assert orgs is not None
    try:
        for who in ("owner", "scoped"):
            for when, at in (("now", None), ("a recent date", datetime.now(UTC).date().isoformat()),
                             ("an old date", old.isoformat())):  # fmt: skip
                for label, query in LARGE_QUERIES.items():
                    document = {**query, **({"at": at} if at else {})}
                    best = float("inf")
                    answer: object = None
                    with psycopg.connect(url) as conn:
                        conn.execute(b"set local jit = off")
                        if who == "scoped":
                            conn.execute(b"select set_config('cairn.read_orgs', %s, true)", (orgs[0],))
                            conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
                            conn.execute(b"set local role cairn_scoped")
                        for _ in range(RUNS):
                            start = time.perf_counter()
                            row = conn.execute(b"select cmdb.search_json(%s, 50, 0)", (Jsonb(document),)).fetchone()
                            best = min(best, (time.perf_counter() - start) * 1000)
                            assert row is not None
                            answer = row[0]
                        if at is not None and label in ("a link test", "all items"):
                            text = conn.execute(b"select cmdb.filter_sql(%s, 'page')", (Jsonb(document),)).fetchone()
                            assert text is not None
                            conn.execute(sql.SQL("prepare q(jsonb, int, int) as {}").format(sql.SQL(str(text[0]))))
                            explain = conn.execute(
                                sql.SQL("explain (analyze, costs off) execute q({}::jsonb, 50, 0)").format(
                                    sql.Literal(json.dumps(document))
                                )
                            ).fetchall()
                            plan = "\n".join(str(r[0]) for r in explain)
                            report.append(f"-- plan: {label}, {when}, as {who}\n{plan}\n")
                            if who == "owner" and label == "all items":
                                assert "ci_history_period" in plan, plan
                            if label == "a link test":
                                assert "Seq Scan on ci_history h1" not in plan, plan
                        conn.rollback()
                    found = as_dict(answer)["total"]
                    report.append(f"-- {label}, {when}, as {who}: {best:.0f} ms ({found} items)")
                    assert best < PAGE_TARGET_MS, report[-1]
                    assert best < PAGE_LIMIT_MS
    finally:
        print("\n".join(line for line in report if not line.startswith("-- plan")))
        out = os.environ.get("CAIRN_SEARCH_AT_TIMES")
        if out:
            Path(out).write_text("\n".join(report), encoding="utf-8")


# --- Review: the other end of a link at a date, and the old forms of the engine --------------------------------------


def test_a_link_whose_other_end_moved_to_another_unit_shows_nothing_of_it_at_a_later_date(
    postgres: Postgres, key: TestKey
) -> None:
    """The relationship alpha-app contains alpha-inst was written while both ends were in unit A, so its version stays
    readable to Alma. After alpha-inst moves to unit B (renamed), a link test, a count and the column of linked items
    as of a later date must not find it through that version: the item at the other end is read through its own
    version at that time (the check of step 9). Before the move, Alma sees the link."""
    url = _fresh(postgres, "search_at_date_other_end")
    e = build(url)
    with psycopg.connect(url, autocommit=True) as conn:
        before = _clock(url)
        with conn.transaction():
            conn.execute(b"select cmdb.begin_change('setup', 'move to unit B')")
            conn.execute(
                b"update cmdb.ci set org_id = %s, name = 'zeta-took-inst' where id = %s", (e.health, e.alpha_inst)
            )
        after = _clock(url)
        # The relationship itself was not written again: its version of unit A is the one valid after the move.
        row = conn.execute(
            b"select count(*) from cmdb.ci_rel_history where rel_id = %s and valid_to = 'infinity' "
            b"and target_org_id = %s",
            (e.alpha_rels[1], e.retail),
        ).fetchone()
        assert row == (1,)

    alma = token(key, "alma", "product-owner")
    admin = token(key, "root", "admin")
    linked: dict[str, object] = {"class": "application", "where": {"rel": "contains", "direction": "out"}}
    counted: dict[str, object] = {
        "class": "application",
        "where": {"rel": "contains", "direction": "out", "count": {"op": "ge", "value": 1}},
    }
    column: dict[str, object] = {
        "class": "application",
        "columns": ["name", "rel:contains:out"],
        "where": {"field": "id", "op": "eq", "value": e.alpha_app},
    }

    async def scenario(api: Api) -> None:
        for query in (linked, counted):
            assert names(await search(api, query, before.isoformat(), alma)) == ["alpha-app"], query
            later = await search(api, query, after.isoformat(), alma)
            assert names(later) == [] and total(later) == 0, (query, later.body)
            assert_no_leak(e, f"other end: {query}", later)
            assert "alpha-app" in names(await search(api, query, after.isoformat(), admin)), query
        cells = [as_dict(i)["cells"] for i in ok(await search(api, column, before.isoformat(), alma))["items"]]  # type: ignore[attr-defined]
        assert cells == [{"name": "alpha-app", "rel:contains:out": "alpha-inst"}]
        later = await search(api, column, after.isoformat(), alma)
        cells = [as_dict(i)["cells"] for i in ok(later)["items"]]  # type: ignore[attr-defined]
        assert cells == [{"name": "alpha-app", "rel:contains:out": None}], later.body
        assert_no_leak(e, "other end: column", later)
        admin_cells = [as_dict(i)["cells"] for i in ok(await search(api, column, after.isoformat(), admin))["items"]]  # type: ignore[attr-defined]
        assert admin_cells == [{"name": "alpha-app", "rel:contains:out": "zeta-took-inst"}]

    run(oidc(url), scenario, FakeIssuer([key]))


def test_the_old_forms_of_the_engine_functions_are_gone_and_the_callers_still_resolve(story: Story) -> None:
    """Every function dropped and created again with `p_past` exists once, runs as the caller, and a call without
    `p_past` (the form older functions such as cmdb.filter_fields use) reads the live tables."""
    with psycopg.connect(story.url) as conn:
        rows = conn.execute(
            b"select p.proname, pg_get_function_identity_arguments(p.oid), p.prosecdef "
            b"from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'cmdb' and p.proname in "
            b"('filter_field', 'filter_test', 'filter_identifier', 'filter_contact', 'filter_link', 'filter_node', "
            b"'filter_column')"
        ).fetchall()
        assert sorted(r[0] for r in rows) == sorted(
            ["filter_field", "filter_test", "filter_identifier", "filter_contact", "filter_link", "filter_node",
             "filter_column"]
        )  # fmt: skip
        assert all(r[1].endswith("p_past boolean") and not r[2] for r in rows), rows
        fields = conn.execute(b"select cmdb.filter_fields('server')").fetchone()
        assert fields is not None and fields[0], fields
        live = conn.execute(b"select f_set from cmdb.filter_field('identifier:serial_number', null, '{}')").fetchone()
        assert live is not None and "cmdb.ci_identifier i" in live[0] and "$1" not in live[0], live


def test_an_export_as_of_year_1_ahead_of_utc_is_a_file_not_an_error(story: Story) -> None:
    """`0001-01-01T00:00+01:00` is a time the database reads (31 December of year 1 BC in UTC); its day in UTC is
    before the first day a Python date holds. The search answers an empty page, and the export an empty file named
    with the first day, not an error 500."""
    at = "0001-01-01T00:00+01:00"

    async def scenario(r: Running) -> None:
        file = await fetch(r.app, {**SERVERS, "at": at, "columns": ["name"]})
        assert file.status == 200, file.data
        assert rows_of(file) == [["name"]]
        assert "cairn-server-0001-01-01.csv" in file.headers["content-disposition"]

    serve(Settings(database_url=story.url), scenario)

    async def searched(api: Api) -> None:
        reply = await search(api, SERVERS, at)
        assert names(reply) == [] and total(reply) == 0

    run(Settings(database_url=story.url), searched)


def test_a_filter_on_the_attributes_of_a_link_reads_them_as_they_were_at_the_date(postgres: Postgres) -> None:
    url = _fresh(postgres, "search_at_date_link_attrs")
    tier = {"code": "t_tier", "label": "Tier", "data_type": "enum", "enum_values": ["gold", "silver"]}

    async def scenario(api: Api) -> dict[str, datetime]:
        ok(await api("POST", "/metamodel/rel-types/depends_on/attributes", body=tier, headers=ACTOR), 201)
        ids = []
        for name in ("app-x", "app-y"):
            body = {"class": "application", "name": name, "lifecycle": "active"}
            ids.append(str(ok(await api("POST", "/cis", body=body, headers=ACTOR), 201)["id"]))
        link = {"rel_type": "depends_on", "source_id": ids[0], "target_id": ids[1], "attrs": {"t_tier": "gold"}}
        rel = str(ok(await api("POST", "/relationships", body=link, headers=ACTOR), 201)["id"])
        times = {"gold": _clock(url)}
        ok(await api("PATCH", f"/relationships/{rel}", body={"attrs": {"t_tier": "silver"}}, headers=ACTOR))
        times["silver"] = _clock(url)
        return times

    times = run(Settings(database_url=url), scenario)

    def tiered(value: str) -> dict[str, object]:
        test = {"field": "attr:t_tier", "op": "eq", "value": value}
        return {"class": "application", "where": {"rel": "depends_on", "direction": "out", "link": test}}

    async def check(api: Api) -> None:
        for when, at in times.items():
            for value in ("gold", "silver"):
                found = names(await search(api, tiered(value), at.isoformat()))
                assert found == (["app-x"] if value == when else []), (when, value, found)
        assert names(await search(api, tiered("gold"))) == []
        assert names(await search(api, tiered("silver"))) == ["app-x"]

    run(Settings(database_url=url), check)
