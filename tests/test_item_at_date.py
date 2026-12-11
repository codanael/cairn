"""Phase 6, step 9: an item at a past date (roadmap 6.5, part 1; design section 5; migration 0063; ADR 0057).

- `GET /cis/{ci_id}/state?at=...`: after three changes and a delete, each time gives the right version, relationships
  (with the names of the other items at that time) and identifiers. A time before the item is 404. A time in the
  future, now, and no `at` give the live item. Each line of the history of the item opens the version of that line.
- `at`: ISO 8601 with an offset (or `Z`); a `+` sent unencoded (a space) still works; a time without an offset is UTC;
  a date alone is the end of that day in UTC. Anything else is 422.
- Tenancy: a scoped caller sees an item that moved between units only in the periods when it was theirs (the
  policies of the history tables), never the identifiers written while it belonged to another unit, and never an
  item of another unit through a relationship, even one written while both ends were theirs.
- The large seed: the state of one item reads indexes only (as the owner and as a scoped caller), the set "every
  version valid at T" reads the new GiST index, and the cost of the two indexes on 2,000 item updates is measured
  (set CAIRN_STATE_WRITES and CAIRN_STATE_EXPLAIN to file names to keep the times and plans).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import os
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from psycopg import sql

from cairn import demo, migrate
from cairn.cmdb.api import state_time
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import assert_no_leak, build, token

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "item at a date test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("item-at-date-key-1")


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


def iso(t: datetime) -> str:
    return quote(t.isoformat(), safe="")


def _now(url: str) -> datetime:
    """The clock of the database, which writes the history."""
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select clock_timestamp()").fetchone()
    assert row is not None
    value = row[0]
    assert isinstance(value, datetime)
    time.sleep(0.01)
    return value


async def state(api: Api, ci: str, at: datetime | str | None, token: str | None = None) -> Answer:
    query = "" if at is None else "?at=" + (iso(at) if isinstance(at, datetime) else at)
    return await api("GET", f"/cis/{ci}/state{query}", token=token)


def _rels(body: dict[str, object]) -> set[tuple[str, str, str]]:
    return {
        (str(as_dict(r)["rel_type"]), str(as_dict(r)["direction"]), str(as_dict(as_dict(r)["ci"])["name"]))
        for r in body["relationships"]  # type: ignore[attr-defined]
    }


def _ids(body: dict[str, object]) -> set[tuple[str, str]]:
    return {(str(as_dict(i)["kind"]), str(as_dict(i)["value"])) for i in body["identifiers"]}  # type: ignore[attr-defined]


def _ci(body: dict[str, object]) -> dict[str, object]:
    return as_dict(body["ci"])


# --- One item: three changes and a delete ----------------------------------------------------------------------------


@dataclass
class Story:
    url: str
    x: str
    inst1: str
    inst2: str
    times: dict[str, datetime]


def _story(url: str) -> Story:
    times: dict[str, datetime] = {}

    async def scenario(api: Api) -> Story:
        times["before"] = _now(url)
        body = {"class": "server", "name": "x-one", "lifecycle": "active",
                "identifiers": [{"kind": "serial_number", "value": "SN-AT-0001"}]}  # fmt: skip
        x = str(ok(await api("POST", "/cis", body=body, headers=ACTOR), 201)["id"])
        inst = {"class": "application_instance", "lifecycle": "active", "attrs": {"ha_mode": "none"}}
        inst1 = str(ok(await api("POST", "/cis", body={**inst, "name": "inst-one"}, headers=ACTOR), 201)["id"])
        inst2 = str(ok(await api("POST", "/cis", body={**inst, "name": "inst-two"}, headers=ACTOR), 201)["id"])
        rel1 = str(
            ok(await api("POST", "/relationships", headers=ACTOR,
                         body={"rel_type": "runs_on", "source_id": inst1, "target_id": x}), 201)["id"]
        )  # fmt: skip
        times["v1"] = _now(url)
        # The other item is renamed: at v1 the relationship shows its old name.
        ok(await api("PATCH", f"/cis/{inst1}", body={"name": "inst-one-renamed"}, headers=ACTOR))
        # Change 1: a new name and one more identifier.
        ids = [{"kind": "serial_number", "value": "SN-AT-0001"}, {"kind": "hostname", "value": "x.at.example"}]
        ok(await api("PATCH", f"/cis/{x}", body={"name": "x-two", "identifiers": ids}, headers=ACTOR))
        times["v2"] = _now(url)
        # Change 2: a criticality, and the item now hosts inst-two instead of inst-one.
        ok(await api("PATCH", f"/cis/{x}", body={"criticality": "high"}, headers=ACTOR))
        reply = await api("DELETE", f"/relationships/{rel1}", headers=ACTOR)
        assert reply.status in (200, 204), reply.body
        ok(await api("POST", "/relationships", headers=ACTOR,
                     body={"rel_type": "runs_on", "source_id": inst2, "target_id": x}), 201)  # fmt: skip
        times["v3"] = _now(url)
        # Change 3: a new name, and the serial number is removed.
        body = {"name": "x-three", "identifiers": [{"kind": "hostname", "value": "x.at.example"}]}
        ok(await api("PATCH", f"/cis/{x}", body=body, headers=ACTOR))
        times["v4"] = _now(url)
        reply = await api("DELETE", f"/cis/{x}", headers=ACTOR)
        assert reply.status in (200, 204), reply.body
        times["deleted"] = _now(url)
        return Story(url, x, inst1, inst2, times)

    return run(Settings(database_url=url), scenario)


@pytest.fixture(scope="module")
def story(postgres: Postgres) -> Iterator[Story]:
    yield _story(_fresh(postgres, "item_at_date"))


def test_ac1_each_date_gives_the_right_version_relationships_and_identifiers(story: Story) -> None:
    t = story.times
    serial, host = ("serial_number", "SN-AT-0001"), ("hostname", "x.at.example")
    hosted_by = ("runs_on", "incoming")
    expected: dict[str, tuple[str, str | None, set[tuple[str, str, str]], set[tuple[str, str]]]] = {
        "v1": ("x-one", None, {(*hosted_by, "inst-one")}, {serial}),
        "v2": ("x-two", None, {(*hosted_by, "inst-one-renamed")}, {serial, host}),
        "v3": ("x-two", "high", {(*hosted_by, "inst-two")}, {serial, host}),
        "v4": ("x-three", "high", {(*hosted_by, "inst-two")}, {host}),
        "deleted": ("x-three", "high", set(), {host}),
    }

    async def scenario(api: Api) -> None:
        reply = await state(api, story.x, t["before"])
        assert reply.status == 404, reply.body
        assert "did not exist" in str(as_dict(reply.body)["detail"])
        versions: list[int] = []
        for label, (name, criticality, rels, ids) in expected.items():
            body = ok(await state(api, story.x, t[label]))
            ci = _ci(body)
            assert (ci["name"], ci["criticality"]) == (name, criticality), label
            assert _rels(body) == rels, label
            assert _ids(body) == ids, label
            assert (ci["deleted_at"] is not None) == (label == "deleted"), label
            assert ci["id"] == story.x and ci["class"] == "server" and ci["lifecycle"] == "active"
            assert datetime.fromisoformat(str(body["valid_from"])) <= t[label], label
            assert as_dict(body["change_set"])["actor"] == "ada"
            versions.append(int(str(body["version"])))
        assert versions == sorted(versions) and len(set(versions)) == len(versions), versions
        # The relationship keeps the keys of GET /cis/{ci_id}/relationships.
        rel = as_dict(ok(await state(api, story.x, t["v1"]))["relationships"][0])  # type: ignore[index]
        assert {"id", "rel_type", "direction", "label", "ci", "attrs", "row_version"} <= rel.keys()
        assert rel["label"] and as_dict(rel["ci"])["id"] == story.inst1
        # The other end sees the same relationship from its side, with the name of x then.
        other = ok(await state(api, story.inst1, t["v1"]))
        assert _rels(other) == {("runs_on", "outgoing", "x-one")}
        assert _rels(ok(await state(api, story.inst1, t["v3"]))) == set()

    run(Settings(database_url=story.url), scenario)


def test_now_the_future_and_no_date_give_the_live_item(story: Story) -> None:
    async def scenario(api: Api) -> None:
        for ci in (story.x, story.inst2):
            live = ok(await api("GET", f"/cis/{ci}"))
            live_rels = await api("GET", f"/cis/{ci}/relationships")
            today = datetime.now(UTC).date().isoformat()
            for at in (None, datetime.now(UTC) + timedelta(days=400), today):
                body = ok(await state(api, ci, at))
                then = _ci(body)
                for field in ("id", "class", "name", "lifecycle", "attrs", "row_version", "created_at", "updated_at",
                              "deleted_at", "organization_id", "organization_name", "criticality"):  # fmt: skip
                    assert then[field] == live[field], (ci, at, field)
                assert body["valid_to"] is None
                assert [i["id"] for i in body["identifiers"]] == [i["id"] for i in live["identifiers"]]  # type: ignore[attr-defined,index]
                if live["deleted_at"] is None:
                    assert body["relationships"] == live_rels.body, (ci, at)
                else:
                    assert body["relationships"] == []

    run(Settings(database_url=story.url), scenario)


def test_each_line_of_the_history_opens_its_version(story: Story) -> None:
    async def scenario(api: Api) -> None:
        history = await api("GET", f"/cis/{story.x}/history")
        assert history.status == 200
        lines = [as_dict(v) for v in history.body]  # type: ignore[attr-defined]
        assert len([v for v in lines if v["kind"] == "ci"]) >= 5
        for v in lines:
            # The time as the history gives it, sent back as it is (microseconds and all).
            body = ok(await api("GET", f"/cis/{story.x}/state?at={quote(str(v['at']), safe='')}"))
            if v["kind"] == "ci":
                assert _ci(body)["row_version"] == v["version"], v
            if v["kind"] == "identifier" and v["op"] == "I":
                assert v["entity_id"] in {i["id"] for i in body["identifiers"]}, v  # type: ignore[attr-defined]
            if v["kind"] == "identifier" and v["op"] == "D":
                assert v["entity_id"] not in {i["id"] for i in body["identifiers"]}, v  # type: ignore[attr-defined]
            if v["kind"] == "relationship" and v["op"] == "I":
                assert v["entity_id"] in {r["id"] for r in body["relationships"]}, v  # type: ignore[attr-defined]

    run(Settings(database_url=story.url), scenario)


def test_time_zones_and_the_forms_of_at(story: Story) -> None:
    v2 = story.times["v2"].astimezone(UTC)
    paris = v2.astimezone(timezone(timedelta(hours=2)))

    async def scenario(api: Api) -> None:
        names = set()
        for at in (
            iso(v2),
            iso(paris),
            v2.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            paris.isoformat().replace("+", "%20"),  # a `+` sent unencoded arrives as a space
            quote(v2.replace(tzinfo=None).isoformat()),  # no offset: UTC
        ):
            body = ok(await state(api, story.x, at))
            names.add(str(_ci(body)["name"]))
            assert datetime.fromisoformat(str(body["at"])) == v2, at
        assert names == {"x-two"}
        # A date alone is the end of that day in UTC.
        body = ok(await state(api, story.x, v2.date().isoformat()))
        assert str(body["at"]).startswith(v2.date().isoformat() + "T23:59:59.999999")
        yesterday = (v2 - timedelta(days=1)).date().isoformat()
        assert (await state(api, story.x, yesterday)).status == 404
        for wrong in ("yesterday", "2026-13-01", "2026-02-30", "01/06/2026", "2026-06-01T25:00:00Z", "x" * 41):
            reply = await state(api, story.x, quote(wrong))
            assert reply.status == 422, (wrong, reply.body)
        assert (await state(api, "00000000-0000-0000-0000-000000000000", None)).status == 404

    run(Settings(database_url=story.url), scenario)


def test_state_time_reads_iso_8601() -> None:
    assert state_time(None) is None
    assert state_time("2026-06-01") == datetime(2026, 6, 1, 23, 59, 59, 999999, tzinfo=UTC)
    assert state_time("2026-06-01T08:00:00+02:00") == datetime(2026, 6, 1, 6, 0, tzinfo=UTC)
    assert state_time("2026-06-01T08:00:00 02:00") == datetime(2026, 6, 1, 6, 0, tzinfo=UTC)
    assert state_time("2026-06-01T08:00:00Z") == datetime(2026, 6, 1, 8, 0, tzinfo=UTC)
    assert state_time("2026-06-01T08:00") == datetime(2026, 6, 1, 8, 0, tzinfo=UTC)
    assert state_time("9999-12-31") == datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)


# --- Tenancy: an item that moved between units -----------------------------------------------------------------------


def test_ac2_a_scoped_caller_sees_only_the_periods_when_the_item_was_theirs(postgres: Postgres, key: TestKey) -> None:
    url = _fresh(postgres, "item_at_date_rls")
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
        other = str(conn.execute(b"select gen_random_uuid()").fetchone()[0])  # type: ignore[index]
        app = "(select id from cmdb.ci_class where code = 'application')"
        # 1. Created in unit B (Zeta Health), with an identifier.
        write(f"insert into cmdb.ci (id, class_id, name, lifecycle, org_id) "  # noqa: S608 (constant)
              f"values (%s, {app}, 'zeta-moving', 'active', %s)", moving, e.health)  # fmt: skip
        write("insert into cmdb.ci_identifier (ci_id, kind, value, normalized) values "
              "(%s, 'hostname', 'zeta-host.example', 'zeta-host.example')", moving)  # fmt: skip
        times["in_b"] = now()
        # 2. Moved to unit A (Alpha Retail) with a new name.
        write("update cmdb.ci set org_id = %s, name = 'alpha-moving' where id = %s", e.retail, moving)
        times["moved_to_a"] = now()
        # 3. In unit A: an identifier and a relationship to another item of unit A.
        write("insert into cmdb.ci_identifier (ci_id, kind, value, normalized) values "
              "(%s, 'hostname', 'alpha-host.example', 'alpha-host.example')", moving)  # fmt: skip
        write(f"insert into cmdb.ci (id, class_id, name, lifecycle, org_id) "  # noqa: S608 (constant)
              f"values (%s, {app}, 'alpha-other', 'active', %s)", other, e.retail)  # fmt: skip
        write("insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id) "
              "select id, %s, %s from cmdb.rel_type where code = 'depends_on'", moving, other)  # fmt: skip
        times["linked_in_a"] = now()
        # 4. The other item moves to unit B and takes a name of unit B: the relationship version does not change.
        write("update cmdb.ci set org_id = %s, name = 'zeta-other' where id = %s", e.health, other)
        times["other_in_b"] = now()
        # 5. The item goes back to unit B.
        write("update cmdb.ci set org_id = %s, name = 'zeta-back' where id = %s", e.health, moving)
        times["back_in_b"] = now()

    alma = token(key, "alma", "product-owner")
    admin = token(key, "root", "admin")
    # (time, what the administrator sees: name, identifiers, related names; what Alma sees, or None for 404)
    cases: list[tuple[str, str, str | None, set[str], set[str]]] = [
        ("in_b", "zeta-moving", None, set(), set()),
        ("moved_to_a", "alpha-moving", "alpha-moving", set(), set()),
        ("linked_in_a", "alpha-moving", "alpha-moving", {"alpha-host.example"}, {"alpha-other"}),
        ("other_in_b", "alpha-moving", "alpha-moving", {"alpha-host.example"}, set()),
        ("back_in_b", "zeta-back", None, set(), set()),
    ]

    async def scenario(api: Api) -> None:
        for label, admin_name, alma_name, alma_ids, alma_rels in cases:
            as_admin = ok(await state(api, moving, times[label], admin))
            assert _ci(as_admin)["name"] == admin_name, label
            reply = await state(api, moving, times[label], alma)
            if alma_name is None:
                assert reply.status == 404, (label, reply.body)
            else:
                body = ok(reply)
                assert _ci(body)["name"] == alma_name, label
                assert {v for _, v in _ids(body)} == alma_ids, label
                assert {n for _, _, n in _rels(body)} == alma_rels, label
            assert_no_leak(e, f"state at {label}", reply)
            assert other not in str(reply.body) or label == "linked_in_a", label
        # The administrator sees what Alma does not: the identifier of unit B, and the other item in unit B.
        assert ("hostname", "zeta-host.example") in _ids(ok(await state(api, moving, times["moved_to_a"], admin)))
        assert {n for _, _, n in _rels(ok(await state(api, moving, times["other_in_b"], admin)))} == {"zeta-other"}
        # The items of unit B at any time, and now: 404, as an unknown item.
        for ci in (e.zeta_app, e.zeta_inst, other):
            for at in (None, times["in_b"], times["linked_in_a"]):
                reply = await state(api, ci, at, alma)
                assert_no_leak(e, f"state of {ci}", reply)
                if ci != other or at != times["linked_in_a"]:
                    assert reply.status == 404, (ci, at, reply.body)
        # A shared item of the IT unit: its relationships to items of unit B stay hidden, now and then.
        for at in (None, times["in_b"]):
            reply = await state(api, e.it_esx, at, alma)
            assert_no_leak(e, "state of it-esx", reply)
            assert {n for _, _, n in _rels(ok(reply))} == {"alpha-inst"}

    run(oidc(url), scenario, FakeIssuer([key]))

    # The same function called by SQL as cairn_scoped gives the same: nothing of unit B.
    with psycopg.connect(url) as conn:
        conn.execute(b"select set_config('cairn.read_orgs', %s, true)", ("{" + f"{e.retail},{e.it}" + "}",))
        conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
        conn.execute(b"set local role cairn_scoped")
        for label in ("in_b", "back_in_b"):
            row = conn.execute(b"select cmdb.ci_state_at(%s, %s)", (moving, times[label])).fetchone()
            assert row is not None and row[0] is None, label
        row = conn.execute(b"select cmdb.ci_state_at(%s, %s)", (moving, times["other_in_b"])).fetchone()
        assert row is not None and row[0] is not None
        text = str(row[0]).lower()
        assert "zeta" not in text and other not in text, text


def test_the_function_runs_as_the_caller(story: Story) -> None:
    with psycopg.connect(story.url) as conn:
        row = conn.execute(
            b"select p.prosecdef, p.provolatile from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'cmdb' and p.proname = 'ci_state_at'"
        ).fetchone()
    assert row == (False, "s")


# --- The large seed: plans and the cost of the indexes (docs/data-access.md rule 7) ----------------------------------

STATE_MS = 200
WRITE_MARGIN = 1.30  # the margin of docs/data-access.md: at most 30 % (and 1 second) more for 2,000 items
WRITE_SLACK_S = 1.0
BULK_S = 15.0
INDEXES = ("ci_history_period", "ci_rel_history_period")
UPDATE_2000 = (
    b"update cmdb.ci set attrs = attrs || '{\"cpu_count\": 3}', lifecycle = 'active' "
    b"where id in (select id from cmdb.ci where name like 'demo-big-vm-%' order by name limit 2000)"
)


@pytest.fixture(scope="module")
def large(postgres: Postgres) -> str:
    url = _fresh(postgres, "item_at_date_large")
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(b"analyze")
    return url


def _bulk(url: str, indexes: bool) -> float:
    """Seconds for one statement that updates 2,000 items (each writes a version and closes one); rolled back."""
    with psycopg.connect(url) as conn:
        if not indexes:
            for index in INDEXES:
                conn.execute(f"drop index cmdb.{index}".encode())
        conn.execute(b"select cmdb.begin_change('olga', 'period index cost', gen_random_uuid(), null, 'api')")
        start = time.perf_counter()
        cur = conn.execute(UPDATE_2000)
        took = time.perf_counter() - start
        assert cur.rowcount == 2000
        conn.rollback()
    return took


def test_the_period_indexes_cost_little_on_writes(large: str) -> None:
    report: list[str] = []
    with psycopg.connect(large) as conn:
        for index in INDEXES:
            definition = conn.execute(b"select pg_get_indexdef(%s::regclass)", (f"cmdb.{index}",)).fetchone()
            assert definition is not None and "gist" in str(definition[0]), definition
            conn.execute(f"drop index cmdb.{index}".encode())
            start = time.perf_counter()
            conn.execute(str(definition[0]).encode())
            report.append(f"-- create index {index}: {time.perf_counter() - start:.2f} s")
        conn.rollback()
    _bulk(large, True)  # warm the cache
    # The best of three runs each, so one slow run of the machine does not decide.
    with_indexes = min(_bulk(large, True) for _ in range(3))
    without = min(_bulk(large, False) for _ in range(3))
    report.append(f"-- update of 2,000 items: {with_indexes:.2f} s with the indexes, {without:.2f} s without")
    out = os.environ.get("CAIRN_STATE_WRITES")
    if out:
        Path(out).write_text("\n".join(report), encoding="utf-8")
    print("\n".join(report))
    assert with_indexes < BULK_S, report
    assert with_indexes <= without * WRITE_MARGIN + WRITE_SLACK_S, report


def _function_body(conn: psycopg.Connection[tuple[object, ...]]) -> str:
    row = conn.execute(b"select prosrc from pg_proc where proname = 'ci_state_at'").fetchone()
    assert row is not None
    return str(row[0]).replace("p_ci", "$1").replace("p_at", "$2")


def _state_plans(large: str, plans: list[str]) -> None:
    with psycopg.connect(large, autocommit=True) as conn:
        conn.execute(
            b"insert into cmdb.ci_history "
            b"(ci_id, row_version, valid_from, valid_to, op, change_set_id, snapshot, diff) "
            b"select h.ci_id, -n, h.valid_from - make_interval(days => 10 * n + 10), "
            b"h.valid_from - make_interval(days => 10 * n), 'U', h.change_set_id, "
            b"h.snapshot || jsonb_build_object('name', h.snapshot ->> 'name' || '-old-' || n), '{}' "
            b"from cmdb.ci_history h, generate_series(1, 9) n where h.row_version = 1"
        )
        conn.execute(b"analyze cmdb.ci_history")
        row = conn.execute(
            b"select (select id from cmdb.ci where name = 'demo-big-srv-0001'), "
            b"(select min(valid_from) from cmdb.ci_history h join cmdb.ci c on c.id = h.ci_id "
            b" where c.name = 'demo-big-srv-0001') + interval '1 hour', "
            b"(select array_agg(id)::text from party.party where kind = 'organization' "
            b" and (external_id = 'demo-org-finance' or shared_read))"
        ).fetchone()
        assert row is not None
        ci, old, orgs = row
    with psycopg.connect(large) as conn:
        body = _function_body(conn)
        conn.execute(b"set local search_path = cmdb, public")
        conn.execute(b"set local jit = off")
        conn.execute(f"prepare q(uuid, timestamptz) as {body}".encode())
        for who in ("owner", "scoped"):
            if who == "scoped":
                conn.execute(b"select set_config('cairn.read_orgs', %s, true)", (orgs,))
                conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
                conn.execute(b"set local role cairn_scoped")
            for label, at in (("now", datetime.now(UTC)), ("an old version", old)):
                start = time.perf_counter()
                result = conn.execute(b"select cmdb.ci_state_at(%s, %s)", (ci, at)).fetchone()
                elapsed_ms = (time.perf_counter() - start) * 1000
                assert result is not None and result[0] is not None, (who, label)
                assert elapsed_ms < STATE_MS, (who, label, elapsed_ms)
                explain = sql.SQL("explain (analyze, buffers) execute q({}::uuid, {}::timestamptz)").format(
                    sql.Literal(str(ci)), sql.Literal(at.isoformat())
                )
                plan = "\n".join(str(r[0]) for r in conn.execute(explain).fetchall())
                plans.append(f"-- {label}, as {who} ({elapsed_ms:.1f} ms)\n{plan}\n")
                assert "ci_history_pkey" in plan, plan
                # The relationships through an index on their ends, or through the period index when few versions
                # of relationships are valid at that time (PostgreSQL chooses by the statistics).
                assert re.search(r"(Index Scan using|Bitmap Index Scan on) ci_rel_history_(source|target|period)", plan)
                assert "Seq Scan on ci_history" not in plan and "Seq Scan on ci_rel_history" not in plan, plan
        conn.rollback()
        # Every version valid at a time (the list of step 10) reads the period index.
        # Here about one version in ten is valid at that time, so PostgreSQL may rightly prefer to read the table: the
        # plan is shown with sequential scans turned off.
        with conn.transaction():
            conn.execute(b"set local enable_seqscan = off")
            explain = sql.SQL(
                "explain (analyze) select count(*) from cmdb.ci_history h "
                "where tstzrange(h.valid_from, h.valid_to) @> {}::timestamptz"
            ).format(sql.Literal(old.isoformat()))
            plan = "\n".join(str(r[0]) for r in conn.execute(explain).fetchall())
            plans.append(f"-- every version valid at a time\n{plan}\n")
            assert "ci_history_period" in plan, plan


def test_the_state_of_one_item_reads_indexes_on_the_large_seed(large: str) -> None:
    """Ten versions per item (older ones added by hand, as the history trigger would write them), then the plan of
    the body of cmdb.ci_state_at, as the owner and as a scoped caller."""
    plans: list[str] = []
    try:
        _state_plans(large, plans)
    finally:
        out = os.environ.get("CAIRN_STATE_EXPLAIN")
        if out:
            Path(out).write_text("\n".join(plans), encoding="utf-8")


def test_times_at_the_ends_of_the_calendar_give_an_answer_not_an_error(story: Story) -> None:
    """A time in year 9999 west of UTC is in year 10000 in UTC, and year 1 east of UTC is before year 1: the answer
    gives the time back as it was asked (no 500). Years out of ISO 8601 are 422."""

    async def scenario(api: Api) -> None:
        for at, code in (
            ("9999-12-31T23:59:59-05:00", 200),
            ("9999-12-31", 200),
            (quote("0001-01-01T00:00:00+14:00"), 404),
            ("0001-01-01", 404),
            ("275000-01-01", 422),
            ("infinity", 422),
            ("", 422),
        ):
            reply = await state(api, story.inst2, at)
            assert reply.status == code, (at, reply.body)
            if code == 200:
                assert datetime.fromisoformat(str(as_dict(reply.body)["at"])) == state_time(at), at
                assert _ci(as_dict(reply.body))["name"] == "inst-two", at

    run(Settings(database_url=story.url), scenario)
