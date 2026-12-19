"""Phase 9, step 19: the walk of the links stays cheap at 50,000 items (migration 0092).

Each test counts work, not time (docs/testing.md). The seed has one server that 1,500 application instances run on,
each in one of 10 applications: the walk from the server reaches 1,500 items in one level.

- cmdb.impacted_by_set joined the table of flows (542 rows) by a nested loop for each item of a level, and again for
  the providers of each item: with 1,500 items per level that is over 400,000 pairs of classes tested and dropped.
  Now the flow of a (type, class, class) is one lookup: no join drops more than a few rows.
- cmdb.single_points_of_failure called the whole walk once per failed host (with paths and severities it did not
  read). Its answer must stay the same as the walk gives: the path goes from the item to the failed host.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import time
from collections.abc import Iterator
from typing import Any

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    pytest.importorskip("psycopg")

import psycopg

from cairn import migrate

LIMIT_JOIN_FILTER = 20_000
CALLS = 8
LIMIT_ROWS_ONE_ITEM = 2_000
LIMIT_STATEMENTS_REPORT = 1_000

pytestmark = pytest.mark.xdist_group("faster_walk")


@pytest.fixture(scope="module")
def url(postgres: Postgres) -> Iterator[str]:
    name = f"faster_walk_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    db = f"{base}&dbname={name}"
    assert migrate.migrate(db)
    with psycopg.connect(db) as conn:
        conn.execute(b"set local session_replication_role = replica")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs) "
            b"select k.id, k.code || '-' || i, 'active', "
            b"       case when k.code = 'application_instance' then '{\"ha_mode\": \"none\"}'::jsonb "
            b"            else '{}'::jsonb end "
            b"from cmdb.ci_class k cross join lateral generate_series(1, case k.code when 'server' then 1 "
            b"     when 'application_instance' then 1500 when 'virtual_machine' then 3000 else 10 end) i "
            b"where k.code in ('server', 'application_instance', 'application', 'virtual_machine')"
        )
        conn.execute(
            b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id) "
            b"select t.id, w.id, h.id from cmdb.ci w cross join cmdb.ci h "
            b"cross join cmdb.rel_type t where t.code = 'runs_on' and w.name like 'application_instance-%' "
            b"and h.name = 'server-1' "
            b"union all "
            b"select t.id, a.id, w.id from cmdb.ci w join cmdb.ci a "
            b"on a.name = 'application-' || (substr(w.name, 22)::int % 10 + 1) "
            b"cross join cmdb.rel_type t where t.code = 'contains' and w.name like 'application_instance-%'"
        )
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute(b"analyze")
    yield db


def _notes_of_calls(url: str, statement: bytes) -> list[str]:
    """The auto_explain notes of CALLS calls on one connection: one per statement, those inside functions too."""
    notes: list[str] = []
    with psycopg.connect(url) as conn:
        conn.add_notice_handler(lambda d: notes.append(d.message_primary or ""))
        conn.execute(b"load 'auto_explain'")
        for setting in (b"log_min_duration = 0", b"log_nested_statements = on", b"log_format = json",
                        b"log_analyze = on", b"log_timing = off", b"log_level = notice"):  # fmt: skip
            conn.execute(b"set auto_explain." + setting)
        for _ in range(CALLS):
            conn.execute(statement)
    return notes


def _plans_per_call(url: str, statement: bytes, marker: str) -> list[dict[str, Any]]:
    """The plan of each call that contains `marker`, one per call."""
    plans = [json.loads(n[n.index("{") :])["Plan"] for n in _notes_of_calls(url, statement) if marker in n]
    assert len(plans) == CALLS, len(plans)
    return plans


def _sum(node: dict[str, Any], key: str) -> int:
    return int(node.get(key, 0)) + sum(_sum(child, key) for child in node.get("Plans", []))


def _join_filter_rows_per_call(url: str, statement: bytes, marker: str) -> list[int]:
    """Rows that the joins of each call test and drop, on one connection (auto_explain, counted)."""
    return [_sum(p, "Rows Removed by Join Filter") for p in _plans_per_call(url, statement, marker)]


def _rows_of_all_nodes(plan: dict[str, Any]) -> int:
    """Rows that every node of the plan returns, loops counted: the work of the statement."""
    own = int(plan.get("Actual Rows", 0)) * int(plan.get("Actual Loops", 1))
    return own + sum(_rows_of_all_nodes(child) for child in plan.get("Plans", []))


def test_the_walk_does_not_join_the_flows_for_each_item(url: str) -> None:
    rows = _join_filter_rows_per_call(
        url,
        b"select count(*) from cmdb.impacted_by_set(array[(select id from cmdb.ci where name = 'server-1')], 10)",
        "with recursive",
    )
    assert max(rows) < LIMIT_JOIN_FILTER, (
        f"rows dropped by a join, call by call: {rows}; read the flow of a (type, class, class) in the jsonb map "
        "`flow`, do not join the table of flows"
    )


def test_the_walk_finds_the_instances_and_the_applications(url: str) -> None:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select count(*) filter (where depth = 1), count(*) filter (where depth = 2), "
            b"count(*) filter (where cardinality(path) <> depth + 1) "
            b"from cmdb.impacted_by_set(array[(select id from cmdb.ci where name = 'server-1')], 10)"
        ).fetchone()
    assert rows == (1500, 10, 0)


def test_single_points_of_failure_give_the_path_from_the_item_to_the_host(url: str) -> None:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select s.ci_id, s.spof_id, s.outcome, s.path, a.name, h.name "
            b"from cmdb.single_points_of_failure() s join cmdb.ci a on a.id = s.ci_id "
            b"left join cmdb.ci h on h.id = s.spof_id where a.name like 'application-%'"
        ).fetchall()
        paths = conn.execute(
            b"select p.path from cmdb.impacted_by_set(array[(select id from cmdb.ci where name = 'server-1')], 50) p "
            b"join cmdb.ci a on a.id = p.ci_id where a.name = 'application-1'"
        ).fetchall()
    assert len(rows) == 10 and {r[2] for r in rows} == {"stops"} and {r[5] for r in rows} == {"server-1"}
    mine = next(r for r in rows if r[4] == "application-1")
    # The report reads the path of the walk backwards: from the item to the failed host.
    assert paths and list(reversed(paths[0][0])) == mine[3] and mine[3][0] == mine[0] and mine[3][-1] == mine[1]


def test_ha_eval_of_one_item_does_not_read_every_item(url: str) -> None:
    rows = [
        _rows_of_all_nodes(p)
        for p in _plans_per_call(
            url,
            b"select count(*) from cmdb.ha_eval(array[(select id from cmdb.ci where name = 'virtual_machine-7')])",
            "hosts",
        )
    ]
    assert max(rows) < LIMIT_ROWS_ONE_ITEM, (
        f"rows of the plan, call by call: {rows}; the CTEs `hosts` and `places` of ha_eval must stay "
        "`not materialized` (a materialized one scans every item), and `coded` must not be `materialized`"
    )


def test_the_report_finds_the_host_classes_once(url: str) -> None:
    statements = len(_notes_of_calls(url, b"select count(*) from cmdb.single_points_of_failure()")) // CALLS
    assert statements < LIMIT_STATEMENTS_REPORT, (
        f"{statements} statements per call (the ones inside functions too); find the classes under host and "
        "datacenter once (CTE `kc`), do not call cmdb.class_under for each item"
    )


def test_a_path_the_walk_does_not_reach_is_empty(url: str) -> None:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select s.path from cmdb.single_points_of_failure(0) s where s.outcome = 'stops'"
        ).fetchall()
    # Depth 0 reaches nothing: the report still names the item and its host, with the empty path (as before 0092).
    assert all(r[0] == [] for r in rows) and len(rows) >= 1, len(rows)


def test_via_of_parallel_links_is_the_same_on_every_call(url: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"set local session_replication_role = replica")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle) select id, 'vm-twice', 'active' "
            b"from cmdb.ci_class where code = 'virtual_machine'"
        )
        conn.execute(
            b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id) "
            b"select t.id, v.id, h.id from cmdb.ci v cross join cmdb.ci h cross join cmdb.rel_type t "
            b"where v.name = 'vm-twice' and h.name = 'server-1' and t.code in ('runs_on', 'connected_to')"
        )
        expected = conn.execute(
            b"select t.code from cmdb.rel_type t where t.code in ('runs_on', 'connected_to') order by t.id limit 1"
        ).fetchone()
        seen = {
            tuple(
                (
                    conn.execute(
                        b"select p.via from cmdb.impacted_by_set("
                        b"array[(select id from cmdb.ci where name = 'server-1')], 1) p "
                        b"join cmdb.ci v on v.id = p.ci_id where v.name = 'vm-twice'"
                    ).fetchone()
                    or ([],)
                )[0]
            )
            for _ in range(CALLS)
        }
        conn.rollback()
    assert expected is not None and seen == {(expected[0],)}, (
        f"{seen}: choose the link with `order by e.dep, e.prov, e.via` in impact_tree, not at random"
    )


def test_a_scoped_caller_does_not_walk_through_a_hidden_organization(url: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"set local session_replication_role = replica")
        mine = conn.execute(b"select party.default_organization()::text").fetchone()
        assert mine is not None
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id, attrs) "
            b"select id, 'hidden-instance', 'active', gen_random_uuid(), '{\"ha_mode\": \"none\"}' "
            b"from cmdb.ci_class where code = 'application_instance'"
        )
        conn.execute(
            b"insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id) "
            b"select t.id, w.id, h.id from cmdb.ci w cross join cmdb.ci h cross join cmdb.rel_type t "
            b"where t.code = 'runs_on' and w.name = 'hidden-instance' and h.name = 'server-1'"
        )
        walk = (
            b"select count(*), count(*) filter (where c.name = 'hidden-instance') "
            b"from cmdb.impacted_by_set(array[(select id from cmdb.ci where name = 'server-1')], 10) p "
            b"join cmdb.ci c on c.id = p.ci_id"
        )
        owner = conn.execute(walk).fetchone()
        conn.execute(b"select set_config('cairn.read_orgs', %s, true)", ("{" + mine[0] + "}",))
        conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
        conn.execute(b"set local role cairn_scoped")
        scoped = conn.execute(walk).fetchone()
        report = conn.execute(
            b"select count(*) from cmdb.single_points_of_failure() s join cmdb.ci c on c.id = s.ci_id "
            b"where c.name = 'hidden-instance'"
        ).fetchone()
        conn.rollback()
    assert owner == (1511, 1), owner
    assert scoped == (1510, 0) and report == (0,), (scoped, report)
