"""CSV import of CIs and relationships: reading the file, checking every row, and writing all rows or none."""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import psycopg
from fastapi import FastAPI
from starlette.types import Message

import test_cmdb
from cairn.app import create_app
from cairn.cmdb import csv_rows
from cairn.config import Settings
from http_client import Reply, call
from test_cmdb import as_dict, link, make, scalar

database = test_cmdb.database  # the fixture: a fresh database with every migration

ROOT = Path(__file__).resolve().parent.parent
Api = Callable[..., Awaitable[Reply]]


async def send(api: Api, kind: str, csv: str, apply: bool = False, headers: dict[str, str] | None = None) -> Reply:
    """POST a CSV file as a text/csv body (the shared test client only sends JSON)."""
    return await send_bytes(api, kind, csv.encode(), apply, headers)


async def send_bytes(
    api: Api, kind: str, raw: bytes, apply: bool = False, headers: dict[str, str] | None = None
) -> Reply:
    app = _APP[0]
    head = [(b"content-type", b"text/csv"), (b"content-length", str(len(raw)).encode())]
    head += [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    path = f"/imports/{kind}"
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "scheme": "http",
        "query_string": b"apply=true" if apply else b"",
        "headers": head,
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
        "app": app,
    }
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": raw, "more_body": False}

    async def collect(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, collect)
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return Reply(int(start["status"]), json.loads(body) if body else None)


_APP: list[FastAPI] = []


def with_app[T](url: str, scenario: Callable[[Api], Awaitable[T]]) -> T:
    """test_cmdb.with_app, keeping the app so `send` can reach it."""
    app = create_app(Settings(database_url=url))
    _APP[:] = [app]

    async def go() -> T:
        async with app.router.lifespan_context(app):

            async def api(
                method: str,
                path: str,
                body: object | None = None,
                headers: dict[str, str] | None = None,
                query: str = "",
            ) -> Reply:
                return await call(app, method, path, body, headers, query)

            return await scenario(api)

    return asyncio.run(go())


def result(reply: Reply) -> dict[str, object]:
    return as_dict(reply.body)


def rows(reply: Reply) -> list[dict[str, object]]:
    found = result(reply)["rows"]
    assert isinstance(found, list)
    return [as_dict(r) for r in found]


def by_line(reply: Reply) -> dict[object, dict[str, object]]:
    return {r["line"]: r for r in rows(reply)}


# --- Reading the file (no database) -------------------------------------------------------------


def test_reading_accepts_semicolons_a_byte_order_mark_and_quoted_newlines() -> None:
    raw = '﻿Class;Name;fqdn\n\nserver;web01;"a\nb"\nserver;web02;\n'.encode()
    table = csv_rows.read(csv_rows.decode(raw))
    assert table.header == ["class", "name", "fqdn"]
    assert [line for line, _ in table.rows] == [3, 5]  # blank line skipped, quoted newline counted
    found = csv_rows.ci_rows(table)
    assert found[0]["attrs"] == {"fqdn": "a\nb"}
    assert found[1]["attrs"] == {}  # an empty cell changes nothing


def test_reading_refuses_broken_quotes_nul_and_unnamed_columns_and_drops_empty_trailing_ones() -> None:
    with pytest.raises(csv_rows.CsvError, match="line 3: .*quotes"):
        csv_rows.read('class,name,fqdn\nserver,a,ok\nserver,b,"never closed\nserver,c,x\n')
    with pytest.raises(csv_rows.CsvError, match="NUL"):
        csv_rows.decode(b"class,name\nserver,a\x00\n")
    with pytest.raises(csv_rows.CsvError, match="column 2"):
        csv_rows.read("class,,name\nserver,x,a\n")
    table = csv_rows.read("class,name,,\nserver,a,,\nserver,b\n")
    assert table.header == ["class", "name"]
    assert [cells for _, cells in table.rows] == [["server", "a"], ["server", "b"]]


def test_codes_are_read_in_any_case_and_the_separator_decides_the_decimal_comma() -> None:
    found = csv_rows.ci_rows(csv_rows.read("Class;Name;Lifecycle\nServer;Web01;Active\n"))
    assert (found[0]["class"], found[0]["name"], found[0]["lifecycle"]) == ("server", "Web01", "active")
    assert csv_rows.read("a;b\n1;2\n").decimal_comma is True
    assert csv_rows.read("a\tb\n1\t2\n").decimal_comma is True
    assert csv_rows.read("a,b\n1,2\n").decimal_comma is False
    rels = csv_rows.relationship_rows(
        csv_rows.read("source_class,source_name,rel_type,target_class,target_name\nHost,A,Runs_On,Server,B\n")
    )
    assert (rels[0]["source_class"], rels[0]["rel_type"], rels[0]["target_class"]) == ("host", "runs_on", "server")


def test_reading_refuses_what_it_cannot_understand() -> None:
    with pytest.raises(csv_rows.CsvError, match="UTF-8"):
        csv_rows.decode("class,name\nserver,café\n".encode("latin-1"))
    with pytest.raises(csv_rows.CsvError, match="empty"):
        csv_rows.read("\n \n")
    with pytest.raises(csv_rows.CsvError, match="no rows"):
        csv_rows.read("class,name\n")
    with pytest.raises(csv_rows.CsvError, match="more than once"):
        csv_rows.read("class,name,name\nserver,a,b\n")
    with pytest.raises(csv_rows.CsvError, match="needs the columns: name"):
        csv_rows.ci_rows(csv_rows.read("class,fqdn\nserver,a\n"))
    with pytest.raises(csv_rows.CsvError, match="not attribute codes"):
        csv_rows.ci_rows(csv_rows.read("class,name,CPU Count\nserver,a,4\n"))
    with pytest.raises(csv_rows.CsvError, match="needs the columns"):
        csv_rows.relationship_rows(csv_rows.read("source_class,source_name\nhost,a\n"))


def test_a_row_with_more_cells_than_the_header_is_marked() -> None:
    found = csv_rows.ci_rows(csv_rows.read("class,name\nserver,a,extra\nserver,b,\n"))
    assert "error" in found[0]
    assert "error" not in found[1]  # an empty trailing cell is harmless


# --- Configuration items ------------------------------------------------------------------------


def test_check_says_what_would_happen_and_writes_nothing(database: str) -> None:
    async def scenario(api: Api) -> None:
        await make(api, "server", "web02", cpu_count=4)
        csv = (
            "class,name,lifecycle,cpu_count,os_family\nserver,web01,active,8,linux\nserver,WEB02,,4,\nserver,web03,,,\n"
        )
        reply = await send(api, "cis", csv)
        assert reply.status == 200, reply.body
        body = result(reply)
        assert body["applied"] is False
        assert (body["total"], body["created"], body["updated"], body["unchanged"], body["errors"]) == (3, 2, 0, 1, 0)
        assert by_line(reply)[3]["action"] == "unchanged"  # same name, case ignored, same values
        assert scalar(database, "select count(*) from cmdb.ci") == 1

    with_app(database, scenario)


def test_apply_creates_and_updates_with_one_change_set(database: str) -> None:
    async def scenario(api: Api) -> None:
        web02 = await make(api, "server", "web02", cpu_count=4)
        csv = "class,name,lifecycle,cpu_count,os_family\nserver,web01,active,8,linux\nserver,web02,maintenance,6,\n"
        reply = await send(api, "cis", csv, apply=True, headers={"X-Actor": "ann", "X-Change-Ticket": "CHG-1"})
        assert reply.status == 200, reply.body
        assert result(reply)["applied"] is True
        line = by_line(reply)
        created = as_dict((await api("GET", f"/cis/{line[2]['id']}")).body)
        assert created["name"] == "web01" and created["lifecycle"] == "active"
        assert created["attrs"] == {"cpu_count": 8, "os_family": "linux"}
        assert line[3]["id"] == web02 and line[3]["action"] == "update"
        updated = as_dict((await api("GET", f"/cis/{web02}")).body)
        assert updated["lifecycle"] == "maintenance" and as_dict(updated["attrs"])["cpu_count"] == 6
        sets = scalar(
            database,
            "select jsonb_agg(jsonb_build_array(actor, reason, ticket_ref)) from cmdb.change_set"
            " where reason = 'CSV import'",
        )
        assert sets == [["ann", "CSV import", "CHG-1"]]  # one change set for the whole file
        versions = scalar(
            database,
            "select count(*) from cmdb.ci_history h join cmdb.change_set cs on cs.id = h.change_set_id"
            " where cs.reason = 'CSV import'",
        )
        assert versions == 2

    with_app(database, scenario)


def test_every_row_problem_is_reported_by_line_and_nothing_is_written(database: str) -> None:
    async def scenario(api: Api) -> None:
        await make(api, "server", "twin")
        await make(api, "server", "Twin")
        csv = (
            "class,name,lifecycle,cpu_count,os_family,ha_mode,engine\n"
            "server,ok,,,,,\n"  # 2: fine
            "router,r1,,,,,\n"  # 3: unknown class
            "host,h1,,,,,\n"  # 4: abstract class
            "server,,,,,,\n"  # 5: no name
            "server,s1,gone,,,,\n"  # 6: unknown lifecycle
            "server,s2,,four,bsd,,\n"  # 7: wrong values
            "server,s3,,,,,pg\n"  # 8: attribute of another class
            "server,dup,,,,,\n"  # 9: twice in the file
            "server,DUP,,,,,\n"  # 10
            "server,twin,,,,,\n"  # 11: ambiguous
        )
        reply = await send(api, "cis", csv, apply=True)
        assert reply.status == 422, reply.body
        assert result(reply)["applied"] is False
        line = by_line(reply)
        assert line[2]["action"] == "create" and line[2]["messages"] == []
        text = {n: " ".join(str(m) for m in as_list(r["messages"])) for n, r in line.items()}
        assert 'unknown class "router"' in text[3]
        assert "cannot hold items" in text[4]
        assert "name is empty" in text[5]
        assert 'unknown lifecycle "gone"' in text[6]
        assert 'CPU count: "four" is not a whole number' in text[7]
        assert "OS family" in text[7] and "linux" in text[7]
        assert 'has no attribute "engine"' in text[8]
        assert "lines 9, 10" in text[9] and "lines 9, 10" in text[10]
        assert "2 live items" in text[11]
        assert all(line[n]["action"] == "error" for n in range(3, 12))
        assert scalar(database, "select count(*) from cmdb.ci") == 2

    with_app(database, scenario)


def as_list(value: object) -> list[object]:
    assert isinstance(value, list)
    return value


def test_values_are_read_by_type(database: str) -> None:
    async def scenario(api: Api) -> None:
        csv = "class,name,cpu_count,ha_mode\ndatabase_instance,db1,4,active_passive\n"
        wrong = by_line(await send(api, "cis", csv))[2]
        assert wrong["action"] == "error"
        assert 'class "database_instance" has no attribute "cpu_count"' in as_list(wrong["messages"])
        csv = "class,name,port,ha_mode\ndatabase_instance,db1, 5432 ,active_passive\n"
        reply = await send(api, "cis", csv, apply=True)
        assert reply.status == 200, reply.body
        ci = as_dict((await api("GET", f"/cis/{by_line(reply)[2]['id']}")).body)
        assert ci["attrs"] == {"port": 5432, "ha_mode": "active_passive"}
        csv = "class,name,ha_enabled\nvmware_cluster,c1,yes\nvmware_cluster,c2,0\nvmware_cluster,c3,maybe\n"
        line = by_line(await send(api, "cis", csv))
        assert line[2]["action"] == "create" and line[3]["action"] == "create"
        assert line[4]["action"] == "error"

    with_app(database, scenario)


def test_a_file_that_cannot_be_read_is_422_with_a_reason(database: str) -> None:
    async def scenario(api: Api) -> None:
        reply = await send(api, "cis", "name\nweb01\n")
        assert reply.status == 422
        assert "class" in str(as_dict(reply.body)["detail"])
        latin1 = await send_bytes(api, "cis", "class,name\nserver,café\n".encode("latin-1"))
        assert latin1.status == 422 and "UTF-8" in str(as_dict(latin1.body)["detail"])

    with_app(database, scenario)


def test_a_file_over_the_size_limit_is_413(database: str) -> None:
    async def scenario(api: Api) -> None:
        big = b"class,name\n" + b"server," + b"x" * csv_rows.MAX_BYTES + b"\n"
        assert (await send_bytes(api, "cis", big)).status == 413

    with_app(database, scenario)


def test_a_row_with_extra_cells_is_an_error_row(database: str) -> None:
    async def scenario(api: Api) -> None:
        line = by_line(await send(api, "cis", "class,name\nserver,a,surprise\nserver,b\n"))
        assert line[2]["action"] == "error" and "cells" in str(line[2]["messages"])
        assert line[3]["action"] == "create"

    with_app(database, scenario)


def test_every_missing_required_attribute_is_named(database: str) -> None:
    with psycopg.connect(database) as conn:
        conn.execute(b"update cmdb.attr_def set is_required = true where code in ('fqdn', 'cpu_count')")

    async def scenario(api: Api) -> None:
        line = by_line(await send(api, "cis", "class,name,os_family\nserver,a,linux\nserver,b,linux\n"))
        text = " ".join(str(m) for m in as_list(line[2]["messages"]))
        assert "CPU count is required" in text and "FQDN is required" in text
        ok = by_line(await send(api, "cis", "class,name,fqdn,cpu_count\nserver,a,a.example,2\n"))
        assert ok[2]["action"] == "create"

    with_app(database, scenario)


def test_decimal_comma_only_in_files_not_separated_by_commas(database: str) -> None:
    async def scenario(api: Api) -> None:
        # No seeded attribute is a decimal: add one for the test.
        with psycopg.connect(database) as conn:
            conn.execute(
                b"insert into cmdb.attr_def (class_id, code, label, data_type)"
                b" select id, 'load', 'Load', 'decimal' from cmdb.ci_class where code = 'server'"
            )
        semi = by_line(await send(api, "cis", "class;name;load\nserver;a;12,5\n", apply=True))
        ci = as_dict((await api("GET", f"/cis/{semi[2]['id']}")).body)
        assert as_dict(ci["attrs"])["load"] == 12.5
        comma = by_line(await send(api, "cis", 'class,name,load\nserver,b,"1,234"\n'))
        assert comma[2]["action"] == "error"  # 1,234 is a thousands separator here: refused, never 1.234

    with_app(database, scenario)


def test_importing_the_same_file_twice_changes_nothing_the_second_time(database: str) -> None:
    async def scenario(api: Api) -> None:
        csv = "class,name,cpu_count\nserver,web01,4\nserver,web02,8\n"
        assert (await send(api, "cis", csv, apply=True)).status == 200
        versions = scalar(database, "select count(*) from cmdb.ci_history")
        again = await send(api, "cis", csv, apply=True)
        assert result(again)["unchanged"] == 2
        assert scalar(database, "select count(*) from cmdb.ci_history") == versions

    with_app(database, scenario)


@pytest.mark.xdist_group("scale")
def test_5000_cis_are_checked_and_imported_in_under_10_seconds(database: str) -> None:
    async def scenario(api: Api) -> None:
        lines = ["class,name,lifecycle,fqdn,cpu_count,os_family"]
        lines += [f"server,srv{n:05},active,srv{n:05}.example,{n % 64 + 1},linux" for n in range(5000)]
        csv = "\n".join(lines) + "\n"
        start = time.perf_counter()
        reply = await send(api, "cis", csv, apply=True)
        took = time.perf_counter() - start
        assert reply.status == 200, str(reply.body)[:500]
        assert result(reply)["created"] == 5000
        assert took < 10, f"import took {took:.1f} s"
        start = time.perf_counter()
        assert result(await send(api, "cis", csv))["unchanged"] == 5000
        assert time.perf_counter() - start < 10

    with_app(database, scenario)


# --- Relationships ------------------------------------------------------------------------------

REL_HEADER = "source_class,source_name,rel_type,target_class,target_name\n"


def test_relationships_are_created_by_names_and_a_grouping_class_finds_its_members(database: str) -> None:
    async def scenario(api: Api) -> None:
        inst = await make(api, "application_instance", "billing-prod")
        web = await make(api, "virtual_machine", "web01")
        await make(api, "server", "esx01")
        csv = (
            REL_HEADER
            + "application_instance,billing-prod,runs_on,host,WEB01\nvirtual_machine,web01,runs_on,server,esx01\n"
        )
        check = await send(api, "relationships", csv)
        assert result(check)["created"] == 2 and result(check)["applied"] is False
        reply = await send(api, "relationships", csv, apply=True, headers={"X-Actor": "ann"})
        assert reply.status == 200, reply.body
        line = by_line(reply)
        rel = as_dict((await api("GET", f"/relationships/{line[2]['id']}")).body)
        assert (rel["rel_type"], rel["source_id"], rel["target_id"]) == ("runs_on", inst, web)
        assert line[2]["item"] == "billing-prod runs on WEB01"
        again = await send(api, "relationships", csv, apply=True)
        assert result(again)["unchanged"] == 2

    with_app(database, scenario)


def test_relationship_problems_are_reported_by_line_and_nothing_is_written(database: str) -> None:
    async def scenario(api: Api) -> None:
        await make(api, "application_instance", "inst")
        await make(api, "server", "s1")
        await make(api, "server", "s2")
        await make(api, "server", "twin")
        await make(api, "virtual_machine", "twin")
        await make(api, "datacenter", "dc1")
        await make(api, "datacenter", "dc2")
        await make(api, "application", "app")
        csv = REL_HEADER + (
            "server,s1,located_in,datacenter,dc1\n"  # 2: fine
            "server,s1,flies_to,datacenter,dc1\n"  # 3: unknown type
            "server,nope,located_in,datacenter,dc1\n"  # 4: unknown CI
            "host,twin,located_in,datacenter,dc1\n"  # 5: ambiguous
            "router,r,located_in,datacenter,dc1\n"  # 6: unknown class
            "application,app,runs_on,server,s1\n"  # 7: no rule
            "server,s1,connected_to,server,s1\n"  # 8: itself
            "server,s2,located_in,datacenter,dc1\n"  # 9: s2 in two datacenters (max 1)
            "server,s2,located_in,datacenter,dc2\n"  # 10
            "server,s1,connected_to,server,s2\n"  # 11: twice, the symmetric way
            "server,s2,connected_to,server,s1\n"  # 12
        )
        reply = await send(api, "relationships", csv, apply=True)
        assert reply.status == 422, reply.body
        line = by_line(reply)
        text = {n: " ".join(str(m) for m in as_list(r["messages"])) for n, r in line.items()}
        assert line[2]["action"] == "create"
        assert 'unknown relationship type "flies_to"' in text[3]
        assert 'no live server named "nope"' in text[4]
        assert "2 live items" in text[5]
        assert 'unknown class "router"' in text[6]
        assert "no rule allows" in text[7]
        assert "itself" in text[8]
        assert "at most 1" in text[9] and "at most 1" in text[10]
        assert "lines 11, 12" in text[11] and "lines 11, 12" in text[12]
        assert scalar(database, "select count(*) from cmdb.ci_rel") == 0

    with_app(database, scenario)


def test_a_live_symmetric_relationship_is_unchanged_in_either_direction(database: str) -> None:
    async def scenario(api: Api) -> None:
        a = await make(api, "server", "a")
        b = await make(api, "server", "b")
        assert (await link(api, "connected_to", a, b)).status == 201
        reply = await send(api, "relationships", REL_HEADER + "server,b,connected_to,server,a\n", apply=True)
        assert reply.status == 200, reply.body
        assert result(reply)["unchanged"] == 1

    with_app(database, scenario)


def test_the_import_endpoints_are_in_the_committed_openapi() -> None:
    doc = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    for path in ("/imports/cis", "/imports/relationships"):
        post = doc["paths"][path]["post"]
        assert "text/csv" in post["requestBody"]["content"]
        assert "422" in post["responses"] and "413" in post["responses"]
    assert "rows" in doc["components"]["schemas"]["ImportResult"]["properties"]
